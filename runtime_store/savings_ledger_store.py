"""Savings ledger files and pairing of log entries to ledger slots (internal doc ``savings-ledger``)."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from data.planning_window import (
    next_sunrise_after,
    previous_sunrise_before,
)
from optimizer.schedule import quarter_hour_slot_start
from optimizer.slot_duration import fixed_offset_local
from runtime_store.history_chart_rows import (
    _import_price_cent_from_entry,
)
from runtime_store.jsonl_append import append_jsonl_line
from runtime_store.log_slot_time import log_entry_instant
from runtime_store.persist_paths_base import (
    savings_ledger_file,
    savings_ledger_slots_file,
    savings_ledger_state_file,
)
from runtime_store import savings_ledger as sl
from runtime_store.savings_ledger import (
    CHAIN_FIRST_RUN,
    CHAIN_SAVINGS_V_CHANGED,
    CHAIN_STATE_UNREADABLE,
    SAVINGS_V,
    DayBounds,
    LedgerInput,
    LedgerState,
    with_plant_soc,
)
from runtime_store.savings_ledger_flex import FlexDayInputs, consumer_windows
from runtime_store.slot_ist_powers import index_closed_intervals_by_start
from settings.json_io import write_bytes_atomic

logger = logging.getLogger(__name__)

_SLOT_BACKFILL_HINT = "rebuild it with: python -m scripts.build_savings_ledger --since <chain date> --slots-only"


@dataclass(frozen=True)
class LoadedState:
    """State from disk, or ``None`` with the reason a new chain has to start."""

    state: LedgerState | None
    restart_reason: str | None


def load_state(path: str | None = None, *, now: datetime | None = None) -> LoadedState:
    """Ledger state, or the reason for a new chain; moves a broken file aside, ``OSError`` is raised."""
    path = path or savings_ledger_state_file()
    if not os.path.isfile(path):
        return LoadedState(None, CHAIN_FIRST_RUN)
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict):
            raise ValueError("state root must be an object")
        if int(raw.get("savings_v", -1)) != SAVINGS_V:
            logger.info(
                "savings ledger: state has savings_v %r, current is %d — new chain.",
                raw.get("savings_v"),
                SAVINGS_V,
            )
            return LoadedState(None, CHAIN_SAVINGS_V_CHANGED)
        return LoadedState(LedgerState.from_dict(raw), None)
    except (ValueError, KeyError, TypeError) as exc:
        stamp =(now or datetime.now()).strftime("%Y%m%d-%H%M%S")
        broken = f"{path}.broken-{stamp}"
        logger.warning(
            "savings ledger: state unreadable (%s) — moved to %s, new chain starts. "
            "Rebuild the saving from the logs: python -m scripts.build_savings_ledger --since YYYY-MM-DD --rebuild",
            exc,
            broken,
        )
        os.replace(path, broken)
        return LoadedState(None, CHAIN_STATE_UNREADABLE)


def peek_state(path: str | None = None) -> LoadedState:
    """Like :func:`load_state`, but changes no file; an unreadable file (also ``OSError``) is only reported."""
    path = path or savings_ledger_state_file()
    if not os.path.isfile(path):
        return LoadedState(None, CHAIN_FIRST_RUN)
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict):
            raise ValueError("state root must be an object")
        if int(raw.get("savings_v", -1)) != SAVINGS_V:
            return LoadedState(None, CHAIN_SAVINGS_V_CHANGED)
        return LoadedState(LedgerState.from_dict(raw), None)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("savings ledger: state unreadable (%s).", exc)
        return LoadedState(None, CHAIN_STATE_UNREADABLE)


def current_shadow_soc(path: str | None = None) -> float | None:
    """SoC of the shadow chain [%], or ``None`` without a readable chain or shadow battery."""
    state = peek_state(path).state
    return state.shadow_soc if state is not None else None


def save_state(state: LedgerState, path: str | None = None) -> None:
    """Write the state atomically (temp file, fsync, rename)."""
    path = path or savings_ledger_state_file()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(state.to_dict(), ensure_ascii=False, indent=1) + "\n"
    write_bytes_atomic(path, text.encode("utf-8"))


def append_row(row: dict[str, Any], path: str | None = None) -> None:
    """Append one closed-day row to the ledger file."""
    path = path or savings_ledger_file()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    append_jsonl_line(path, json.dumps(row, ensure_ascii=False, sort_keys=False))


def last_line_has_day(path: str, day_start: str, chain_start: str) -> bool:
    """True when the last line of the JSONL file ``path`` records that day and chain; a torn line is False."""
    if not os.path.isfile(path):
        return False
    last = ""
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = line
    if not last:
        return False
    try:
        record = json.loads(last)
    except json.JSONDecodeError as exc:
        logger.warning("savings ledger: last line of %s is not JSON (%s).", path, exc)
        return False
    return (
        isinstance(record, dict)
        and record.get("day_start") == day_start
        and record.get("chain_start") == chain_start
    )


def read_rows(path: str | None = None) -> list[dict[str, Any]]:
    """All ledger rows; a malformed line raises ``ValueError`` with its line number."""
    path = path or savings_ledger_file()
    if not os.path.isfile(path):
        return []
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"savings ledger: line {number} of {path} is not JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"savings ledger: line {number} of {path} is not an object")
            rows.append(row)
    return rows


class SlotFileError(ValueError):
    """The slot file is missing, broken or does not match the ledger."""


def append_day_slots(record: dict[str, Any], path: str | None = None) -> None:
    """Append the slot record of one closed SA-day to the slot file."""
    path = path or savings_ledger_slots_file()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    append_jsonl_line(path, json.dumps(record, ensure_ascii=False))


def _check_record_shape(record: Any) -> None:
    if not isinstance(record, dict):
        raise ValueError("not an object")
    if not isinstance(record.get("day_start"), str):
        raise ValueError("day_start missing")
    slots = record.get("slots")
    if not isinstance(slots, list):
        raise ValueError("slots must be a list")
    for slot in slots:
        if not isinstance(slot, dict) or not isinstance(slot.get("slot_start"), str):
            raise ValueError("slot without slot_start")
        if not isinstance(slot.get("counted"), bool):
            raise ValueError(f"slot {slot['slot_start']}: counted must be true or false")
        values = (slot.get("cost_with_eur"), slot.get("cost_without_eur"), slot.get("house_kwh"))
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in values):
            raise ValueError(f"slot {slot['slot_start']}: cost or house energy is not a number")
        if not slot["counted"] and any(values):
            raise ValueError(f"slot {slot['slot_start']}: a skipped slot must be zero")


def read_day_slots(path: str | None = None) -> dict[str, dict[str, Any]]:
    """Slot records by ``day_start``; a missing file or a broken line raises ``SlotFileError``."""
    path = path or savings_ledger_slots_file()
    if not os.path.isfile(path):
        raise SlotFileError(f"savings ledger: slot file {path} is missing; {_SLOT_BACKFILL_HINT}")
    records: dict[str, dict[str, Any]] = {}
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                _check_record_shape(record)
            except ValueError as exc:
                raise SlotFileError(
                    f"savings ledger: line {number} of {path} is broken ({exc}); {_SLOT_BACKFILL_HINT}"
                ) from exc
            if record["day_start"] in records:
                raise SlotFileError(
                    f"savings ledger: line {number} of {path} repeats day {record['day_start']}; "
                    f"{_SLOT_BACKFILL_HINT}"
                )
            records[record["day_start"]] = record
    return records


def check_rows_against_slots(
    rows: list[dict[str, Any]],
    records: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Slots of every ledger row by ``day_start``; raises ``SlotFileError`` on any mismatch."""
    slots: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        record = records.get(row["day_start"])
        if record is None:
            raise SlotFileError(f"savings ledger: no slots for day {row['day_start']}; {_SLOT_BACKFILL_HINT}")
        try:
            sl.check_day_slots(row, record)
        except ValueError as exc:
            raise SlotFileError(f"savings ledger: {exc}; {_SLOT_BACKFILL_HINT}") from exc
        slots[row["day_start"]] = record["slots"]
    return slots


def closed_day_slots(
    rows: list[dict[str, Any]],
    path: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Slots of the rows by ``day_start`` (no rows: ``{}``); bad or mismatching slot file: ``SlotFileError``."""
    if not rows:
        return {}
    return check_rows_against_slots(rows, read_day_slots(path))


def sunrise_day_bounds(latitude: float, longitude: float, timezone_name: str) -> DayBounds:
    """Function of a moment returning (last sunrise at or before it, next sunrise after it)."""

    def bounds(moment: datetime) -> tuple[datetime, datetime]:
        return (
            previous_sunrise_before(moment, latitude, longitude, timezone_name),
            next_sunrise_after(moment, latitude, longitude, timezone_name),
        )

    return bounds


def _planned_flex_kw(entry: dict[str, Any]) -> dict[str, float]:
    planned: dict[str, float] = {}
    for cid, item in (entry.get("delivery_compliance") or {}).items():
        if isinstance(item, dict) and item.get("planned_kw") is not None:
            planned[str(cid)] = float(item["planned_kw"])
    return planned


def _filter_native_windows(entry: dict[str, Any]) -> dict[str, dict[str, float]]:
    windows: dict[str, dict[str, float]] = {}
    for cid, ctx in (entry.get("filter_contexts") or {}).items():
        if not isinstance(ctx, dict):
            continue
        start = ctx.get("native_start_hour")
        duration = ctx.get("native_duration_hours")
        if start is None or duration is None or float(duration) <= 0.0:
            continue
        windows[str(cid)] = {"native_start_hour": float(start), "native_duration_hours": float(duration)}
    return windows


def _plugged_in_by_consumer(entry: dict[str, Any]) -> dict[str, bool]:
    states: dict[str, bool] = {}
    for cid, ctx in (entry.get("charging_contexts") or {}).items():
        if isinstance(ctx, dict) and isinstance(ctx.get("plugged_in"), bool):
            states[str(cid)] = ctx["plugged_in"]
    return states


def _shadow_limits(entry: dict[str, Any]) -> dict[str, float] | None:
    limits = entry.get("shadow_battery_limits")
    if limits is None:
        return None
    if not isinstance(limits, dict):
        raise ValueError(f"savings ledger: shadow_battery_limits is no dict: {limits!r}")
    return {str(k): float(v) for k, v in limits.items()}


def pending_slot_from_entry(
    slot_start: datetime,
    slot_entry: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Prices and slot-0 plan a log entry gives its own slot, or ``None`` without ``k_push_act``."""
    if slot_start.tzinfo is None:
        raise ValueError("savings ledger: slot_start must be timezone-aware")
    if slot_entry is None or slot_entry.get("k_push_act") is None:
        return None
    naive = slot_start.replace(tzinfo=None)
    return {
        "slot_start": slot_start.isoformat(),
        "k_act_cent": _import_price_cent_from_entry(slot_entry, slot_start=naive),
        "k_push_cent": float(slot_entry["k_push_act"]),
        "planned_flex_kw": _planned_flex_kw(slot_entry),
        "filter_native": _filter_native_windows(slot_entry),
        "plugged_in": _plugged_in_by_consumer(slot_entry),
        "shadow_limits": _shadow_limits(slot_entry),
    }


def ledger_input_from_pending(
    slot_start: datetime,
    closed: dict[str, Any] | None,
    pending: dict[str, Any] | None,
    *,
    batteries: list[dict],
) -> LedgerInput:
    """``LedgerInput`` of a closed slot; prices and plan only when ``pending`` belongs to that slot."""
    closed = with_plant_soc(closed, batteries)
    if pending is None or pending.get("slot_start") != slot_start.isoformat():
        return LedgerInput(slot_start, closed, None, None)
    return LedgerInput(
        slot_start=slot_start,
        closed=closed,
        k_act_cent=float(pending["k_act_cent"]),
        k_push_cent=float(pending["k_push_cent"]),
        planned_flex_kw=dict(pending.get("planned_flex_kw") or {}),
        filter_native=dict(pending.get("filter_native") or {}),
        plugged_in=dict(pending.get("plugged_in") or {}),
        shadow_limits=pending.get("shadow_limits"),
    )


def ledger_input(
    slot_start: datetime,
    closed: dict[str, Any] | None,
    slot_entry: dict[str, Any] | None,
    *,
    batteries: list[dict],
) -> LedgerInput:
    """``LedgerInput`` from a slot's ``closed_interval`` and its own log entry; no usable entry: no prices."""
    return ledger_input_from_pending(
        slot_start, closed, pending_slot_from_entry(slot_start, slot_entry), batteries=batteries
    )


def host_planning_moment(moment: datetime, timezone_name: str) -> datetime:
    """Fixed-offset planning-local time of ``moment``; a naive time is read as host-local."""
    # Patch point: ``capacity_peak_store.host_aware``.
    from runtime_store import capacity_peak_store

    if moment.tzinfo is None:
        moment = capacity_peak_store.host_aware(moment)
    return fixed_offset_local(moment, ZoneInfo(timezone_name))


def log_entry_time(entry: dict[str, Any]) -> datetime | None:
    """The entry's instant (aware UTC), or ``None`` without a clear time."""
    return log_entry_instant(entry)


def _entries_by_host_slot(
    entries: list[dict[str, Any]], timezone_name: str
) -> dict[datetime, dict[str, Any]]:
    by_slot: dict[datetime, tuple[datetime, dict[str, Any]]] = {}
    for entry in entries:
        raw = log_entry_time(entry)
        if raw is None:
            continue
        moment = host_planning_moment(raw, timezone_name)
        slot = quarter_hour_slot_start(moment)
        existing = by_slot.get(slot)
        if existing is None or moment > existing[0]:
            by_slot[slot] = (moment, entry)
    return {slot: entry for slot, (_, entry) in by_slot.items()}


def ledger_inputs_from_entries(
    entries: Iterable[dict[str, Any]],
    timezone_name: str,
    *,
    batteries: list[dict],
) -> list[LedgerInput]:
    """Every closed slot in ``entries`` as ``LedgerInput``, oldest first."""
    entries = list(entries)
    closed_by = index_closed_intervals_by_start(entries)
    by_slot = _entries_by_host_slot(entries, timezone_name)
    inputs: list[LedgerInput] = []
    # keys: naive host clock times or aware instants
    starts = sorted(
        (quarter_hour_slot_start(host_planning_moment(key, timezone_name)), key)
        for key in closed_by
    )
    for slot_start, key in starts:
        inputs.append(
            ledger_input(slot_start, closed_by[key], by_slot.get(slot_start), batteries=batteries)
        )
    return inputs


# --- v2 day replay inputs -----------------------------------------------------


def _model_shape_kw(house_consumer: dict, slot_starts_local: list[datetime]) -> list[float]:
    from data.consumption_profiles import modeled_consumer_kw_for_slots

    consumer = house_consumer
    schedule = consumer.get("schedule")
    if consumer.get("type") == "generic" and isinstance(schedule, dict):
        consumer = {**consumer, "schedule": {**schedule, "runs_per_week": 7}}
    return [float(v) for v in modeled_consumer_kw_for_slots(consumer, slot_starts_local, climate=None)]


def flex_day_inputs(
    state: LedgerState,
    consumers: list[dict],
    house_consumers: list[dict] | None,
    timezone_name: str,
) -> FlexDayInputs:
    """Reference shapes [kW] and windows of the flex consumers for the open day; failure: ``profiles_kw=None``."""
    from runtime_store.savings_ledger_flex import is_ev_consumer

    zone = ZoneInfo(timezone_name)
    local = [
        datetime.fromisoformat(str(slot["slot_start"])).astimezone(zone).replace(tzinfo=None)
        for slot in state.slots
    ]
    profiles: dict[str, list[float]] | None
    if house_consumers is None:
        logger.warning(
            "savings ledger: no active house profile; day %s keeps the logged timing.",
            state.day_start.isoformat(),
        )
        profiles = None
    else:
        by_id = {str(c["id"]): c for c in house_consumers if c.get("id")}
        try:
            profiles = {
                str(c["id"]): _model_shape_kw(by_id[str(c["id"])], local)
                for c in consumers
                if str(c["id"]) in by_id and not is_ev_consumer(c)
            }
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            logger.warning(
                "savings ledger: consumer model failed (%r); day %s keeps the logged timing.",
                exc,
                state.day_start.isoformat(),
            )
            profiles = None
    windows = {
        str(c["id"]): consumer_windows(c, local, logged_native=_logged_native_window(state, str(c["id"])))
        for c in consumers
    }
    return FlexDayInputs(consumers=list(consumers), profiles_kw=profiles, windows=windows)


def _logged_native_window(state: LedgerState, cid: str) -> dict[str, float] | None:
    for slot in state.slots:
        if slot["counted"] and cid in (slot.get("filter_native") or {}):
            return dict(slot["filter_native"][cid])
    return None


def flex_day_provider(timezone_name: str) -> sl.DayFlex:
    """``DayFlex`` from the current configuration: the controlled consumers and the house profile."""

    def provide(state: LedgerState) -> FlexDayInputs:
        import config
        from data.cons_data_house_profile import resolve_runtime_house_profile

        profile = resolve_runtime_house_profile()
        return flex_day_inputs(
            state,
            config.get_flexible_consumers(optimizer_only=True),
            list(profile.get("consumers", [])) if profile is not None else None,
            timezone_name,
        )

    return provide
