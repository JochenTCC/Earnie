"""Savings ledger daemon hook (Ledger P5, spec internal doc ``savings-ledger`` § 4).

``main.py`` calls ``on_cycle`` once per cycle, after the cycle's log entry is
written. Per call: book the slot whose ``closed_interval`` this cycle finalised
(with the prices the previous cycle stored for it), append a row and the day's
slots when that slot closes an SA-day, remember this cycle's prices for its own
slot, save the state.
O(1): the production log is never re-read.

The shadow chain starts once, at the actual SoC of the first booked slot, and
then only resumes from the state file; it is never re-seeded from the live SoC.
Errors never stop the cycle: they log a warning and book the slot as skipped
(``error``), which the day row counts in ``errors``.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import config
from optimizer.schedule import quarter_hour_slot_start
from runtime_store import savings_ledger as sl
from runtime_store import savings_ledger_store as store
from runtime_store.log_slot_time import parse_utc_instant
from version import __version__

logger = logging.getLogger(__name__)

_state: sl.LedgerState | None = None
_loaded_path: str | None = None
_restart_reason: str | None = None
# Prices of the newest cycle while no chain exists yet (first slot without SoC).
_pending_without_chain: dict[str, Any] | None = None


def _house_batteries() -> list[dict]:
    """House-balance batteries of the live config: the shadow plant's (spec § 3)."""
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    return house_balance_batteries(config.get_battery_params_list())


def reset() -> None:
    """Forget the in-memory state (tests; the next call reads the state file again)."""
    global _state, _loaded_path, _restart_reason, _pending_without_chain
    _state = None
    _loaded_path = None
    _restart_reason = None
    _pending_without_chain = None


def _ensure_loaded() -> None:
    """Read the state file once per path (a changed runtime directory reads it again)."""
    global _state, _loaded_path, _restart_reason, _pending_without_chain
    path = store.savings_ledger_state_file()
    if _loaded_path == path:
        return
    loaded = store.load_state(path)
    _state = loaded.state
    _restart_reason = loaded.restart_reason
    _pending_without_chain = None
    _loaded_path = path


def _closed_slot_start(closed: dict[str, Any], timezone_name: str) -> datetime:
    """The closed slot by its instant (``interval_start_utc``), else the naive host clock."""
    moment = parse_utc_instant(closed.get("interval_start_utc"))
    if moment is None:
        moment = datetime.fromisoformat(str(closed["interval_start"]))
    return quarter_hour_slot_start(store.host_planning_moment(moment, timezone_name))


def on_cycle(
    closed_interval: dict[str, Any] | None,
    run_payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Book this cycle into the ledger; returns the closed-day row, if any. Never raises."""
    try:
        return _on_cycle(closed_interval, run_payload, now=now)
    except Exception as exc:  # noqa: BLE001 — the ledger must never stop a live cycle
        logger.warning("savings ledger: cycle not booked (%s).", exc, exc_info=True)
        _book_error_slot(closed_interval)
        return None


def planning_shadow_soc(closed_interval: dict[str, Any] | None) -> float | None:
    """Shadow SoC at the start of the slot this cycle plans (Ledger P11); ``None`` without a chain.

    ``main.py`` computes the plan before ``on_cycle`` books the slot the cycle just
    closed, so this steps the chain over that slot without saving anything. The plan's
    baseline then starts where the chain stands once the slot is booked. Never raises:
    a failure logs a warning and counts as no chain.
    """
    try:
        return _planning_shadow_soc(closed_interval)
    except Exception as exc:  # noqa: BLE001 — the ledger must never stop a live cycle
        logger.warning("savings ledger: no shadow SoC for the plan (%s).", exc, exc_info=True)
        return None


def _planning_shadow_soc(closed_interval: dict[str, Any] | None) -> float | None:
    batteries = _house_batteries()
    if not batteries:
        return None
    _ensure_loaded()
    if _state is None or _battery_presence_changed(_state, with_battery=True):
        # No chain, or a chain without shadow battery: ``on_cycle`` starts a new one.
        return None
    if not isinstance(closed_interval, dict) or not closed_interval.get("interval_start"):
        return _state.shadow_soc
    timezone_name = config.get_planning_timezone()
    slot_start = _closed_slot_start(closed_interval, timezone_name)
    advanced, _row = sl.advance(
        _state,
        store.ledger_input_from_pending(
            slot_start, closed_interval, _state.pending_slot, batteries=batteries
        ),
        sl.shadow_battery_params(batteries),
        store.sunrise_day_bounds(
            config.get("LATITUDE", cast=float),
            config.get("LONGITUDE", cast=float),
            timezone_name,
        ),
        app_version=__version__,
        day_flex=store.flex_day_provider(timezone_name),
    )
    return advanced.shadow_soc


def _battery_presence_changed(state: sl.LedgerState, *, with_battery: bool) -> bool:
    """True when the chain of ``state`` has a shadow battery and the house no longer one, or vice versa."""
    return with_battery != (state.shadow_soc_day_start is not None)


def _book_error_slot(closed_interval: dict[str, Any] | None) -> None:
    global _state
    if _state is None or not isinstance(closed_interval, dict):
        return
    try:
        slot_start = _closed_slot_start(closed_interval, config.get_planning_timezone())
        _state = sl.record_error_slot(_state, slot_start)
        store.save_state(_state)
    except Exception as exc:  # noqa: BLE001
        logger.warning("savings ledger: error slot not recorded (%s).", exc)


def _write_day_slots(closing: sl.LedgerState) -> None:
    """Append the slots of the day ``closing`` holds open; a failure must not stop the chain.

    ``closing`` is ``DayClose.closing``: the replayed day in v2, so the slots match the row.

    The row is already written: raising here would close the day a second time on the
    next slot. The day stays without slots, the warning names the repair, and readers
    fail loud on the missing day (``savings_ledger_store.closed_day_slots``).
    """
    try:
        record = sl.day_slots_record(closing)
        if store.last_line_has_day(
            store.savings_ledger_slots_file(), record["day_start"], record["chain_start"]
        ):
            return
        store.append_day_slots(record)
    except Exception as exc:  # noqa: BLE001 — see above
        logger.warning(
            "savings ledger: slots of day %s not written (%r); rebuild with: "
            "python -m scripts.build_savings_ledger --since %s --slots-only",
            closing.day_start.isoformat(),
            exc,
            closing.chain_start.date().isoformat(),
        )


def _end_chain_on_battery_change(battery: dict | None) -> None:
    """Drop the chain when the house gained or lost its battery (spec § 4)."""
    global _state, _restart_reason
    if _state is None or not _battery_presence_changed(_state, with_battery=battery is not None):
        return
    # The shadow plant of the chain no longer matches the house (spec § 4): the open day
    # cannot be closed with either plant, so it is dropped and a new chain starts.
    logger.warning(
        "savings ledger: house battery %s; chain from %s ends, the open day %s (%d slots) "
        "is not booked, a new chain starts.",
        "added" if battery is not None else "removed",
        _state.chain_start.isoformat(),
        _state.day_start.isoformat(),
        len(_state.slots),
    )
    _state = None
    _restart_reason = sl.CHAIN_BATTERY_CHANGED


def _start_chain_if_missing(inp: Any, day_bounds: Any, battery: dict | None) -> None:
    """Start the chain at the first booked slot (no-op while a chain exists)."""
    global _state
    if _state is not None:
        return
    _state = sl.start_chain(
        inp,
        day_bounds,
        reason=_restart_reason or sl.CHAIN_FIRST_RUN,
        with_battery=battery is not None,
    )
    if _state is not None:
        logger.info(
            "savings ledger: chain started %s (%s, %s).",
            _state.chain_start.isoformat(),
            _state.chain_start_reason,
            f"shadow SoC {_state.shadow_soc:.1f} %" if battery is not None else "no house battery",
        )


def _write_closed_day(closed_day: Any) -> dict[str, Any]:
    """Append the closed day's row (unless already there) and its slots; returns the row."""
    row = closed_day.row
    # Append before taking the new state: if the write fails, the next
    # slot closes the same day again instead of losing the row.
    # A daemon that stopped between this append and the state save closes the
    # same day again after its restart: the row is then already there.
    if store.last_line_has_day(
        store.savings_ledger_file(), row["day_start"], row["chain_start"]
    ):
        logger.warning(
            "savings ledger: day %s is already in the ledger (stop before the "
            "state was saved); not appended again.",
            row["day_start"],
        )
    else:
        store.append_row(row)
    _write_day_slots(closed_day.closing)
    logger.info(
        "savings ledger: day %s closed, saving %.2f EUR (adjusted %.2f EUR, coverage %.2f).",
        row["day_start"],
        row["saving_eur"],
        row["saving_adjusted_eur"],
        row["coverage"],
    )
    return row


def _book_closed_slot(
    closed_interval: dict[str, Any],
    pending: dict[str, Any] | None,
    *,
    batteries: list[dict],
    battery: dict | None,
    day_bounds: Any,
    timezone_name: str,
) -> dict[str, Any] | None:
    """Book the closed slot into the chain (starting it if needed); the closed-day row, if any."""
    global _state
    slot_start = _closed_slot_start(closed_interval, timezone_name)
    inp = store.ledger_input_from_pending(
        slot_start, closed_interval, pending, batteries=batteries
    )
    _start_chain_if_missing(inp, day_bounds, battery)
    if _state is None:
        return None
    advanced, closed_day = sl.advance_with_slots(
        _state,
        inp,
        battery,
        day_bounds,
        app_version=__version__,
        day_flex=store.flex_day_provider(timezone_name),
    )
    row = _write_closed_day(closed_day) if closed_day is not None else None
    _state = advanced
    return row


def _on_cycle(
    closed_interval: dict[str, Any] | None,
    run_payload: dict[str, Any],
    *,
    now: datetime | None,
) -> dict[str, Any] | None:
    global _state, _pending_without_chain
    batteries = _house_batteries()
    _ensure_loaded()
    timezone_name = config.get_planning_timezone()
    day_bounds = store.sunrise_day_bounds(
        config.get("LATITUDE", cast=float),
        config.get("LONGITUDE", cast=float),
        timezone_name,
    )
    # Without a house battery the shadow plant has none either (v2, spec § 7): grid = load − pv.
    battery = sl.shadow_battery_params(batteries) if batteries else None
    pending = _state.pending_slot if _state is not None else _pending_without_chain
    _end_chain_on_battery_change(battery)
    row = None
    if isinstance(closed_interval, dict) and closed_interval.get("interval_start"):
        row = _book_closed_slot(
            closed_interval,
            pending,
            batteries=batteries,
            battery=battery,
            day_bounds=day_bounds,
            timezone_name=timezone_name,
        )
    # The instant, not ``datetime.now()``: a naive now cannot tell the two passes of the
    # repeated autumn hour apart, so the pending prices would miss the second pass's slot.
    moment = store.host_planning_moment(now or datetime.now(timezone.utc), timezone_name)
    new_pending = store.pending_slot_from_entry(quarter_hour_slot_start(moment), run_payload)
    if _state is None:
        _pending_without_chain = new_pending
        return None
    _state = replace(_state, pending_slot=new_pending)
    store.save_state(_state)
    return row
