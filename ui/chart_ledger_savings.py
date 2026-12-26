"""Chart 2 ledger savings. Spec: internal doc ``savings-ledger``, internal doc ``chart2-account-view``."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Sequence

import config
from runtime_store import savings_ledger as sl
from runtime_store import savings_ledger_store as store
from ui.chart_account_view import (
    SLOT_COUNTED,
    SLOT_NO_DATA,
    SLOT_PENDING,
    SLOT_PLAN,
    SLOT_SKIPPED,
)

logger = logging.getLogger(__name__)

HINT_NOT_RUNNING = (
    "Ersparnis bisher: Das Ersparnis-Buch läuft noch nicht. "
    "Die Linie erscheint, sobald die ersten Slots gebucht sind."
)
HINT_NO_DATA = "Ersparnis bisher: Das Ersparnis-Buch hat für diesen Zeitraum keine Daten."
HINT_UNREADABLE = "Ersparnis bisher: Das Ersparnis-Buch ist nicht lesbar, Details stehen im Log."
HINT_SLOTS_UNREADABLE = (
    "Ersparnis bisher: Die Slots der abgeschlossenen Tage sind nicht lesbar, sie sind orange "
    "markiert. Details und den Reparaturbefehl nennt das Log."
)



def _no_ledger(slot_count: int, history_slot_count: int, hint: str) -> dict[str, Any]:
    history = min(history_slot_count, slot_count)
    return {
        "slot_with_eur": [0.0] * slot_count,
        "slot_without_eur": [0.0] * slot_count,
        "slot_states": [SLOT_NO_DATA] * history + [SLOT_PLAN] * (slot_count - history),
        "slot_shadow_soc": [None] * slot_count,
        "open_day_start": None,
        "open_day_end": None,
        "saving_euro": None,
        "soc_correction_euro": None,
        "closed_days": [],
        "hint": hint,
    }


def _utc_key(stamp: datetime) -> datetime:
    if stamp.tzinfo is None:
        raise ValueError(f"savings ledger: slot start without timezone: {stamp!r}")
    return stamp.astimezone(timezone.utc)


def _slot_series(
    slot_starts: Sequence[datetime],
    history_slot_count: int,
    state: sl.LedgerState,
    closed_slots: dict[str, list[dict[str, Any]]],
) -> tuple[list[float], list[float], list[str]]:
    booked: dict[datetime, dict[str, Any]] = {}
    for day in closed_slots.values():
        for slot in day:
            booked[_utc_key(datetime.fromisoformat(slot["slot_start"]))] = slot
    for slot in state.slots:
        booked[_utc_key(datetime.fromisoformat(slot["slot_start"]))] = slot
    count = len(slot_starts)
    with_eur = [0.0] * count
    without_eur = [0.0] * count
    states = [SLOT_PLAN] * count
    for index in range(min(history_slot_count, count)):
        start = _utc_key(slot_starts[index])
        record = booked.get(start)
        if record is not None:
            if record["counted"]:
                with_eur[index] = float(record["cost_with_eur"])
                without_eur[index] = float(record["cost_without_eur"])
                states[index] = SLOT_COUNTED
            else:
                states[index] = SLOT_SKIPPED
            continue
        in_open_day = state.day_start <= start < state.day_end
        after_booked = state.last_slot_start is None or start > state.last_slot_start
        states[index] = SLOT_PENDING if in_open_day and after_booked else SLOT_NO_DATA
    return with_eur, without_eur, states


def _slot_shadow_soc(
    slot_starts: Sequence[datetime],
    history_slot_count: int,
    state: sl.LedgerState,
) -> list[float | None]:
    by_start = {
        _utc_key(datetime.fromisoformat(slot["slot_start"])): float(slot["shadow_soc_end"])
        for slot in state.slots
        if slot["shadow_soc_end"] is not None
    }
    values: list[float | None] = [None] * len(slot_starts)
    for index in range(min(history_slot_count, len(slot_starts))):
        values[index] = by_start.get(_utc_key(slot_starts[index]))
    return values


def open_day_figures(state: sl.LedgerState, battery_params: dict | None) -> tuple[float, float]:
    """(Saving [€], SoC correction [€]) of the open SA-day, as if it closed now."""
    row = sl.close_day(state, battery_params, app_version="")
    saving = float(row["saving_eur"])
    return saving, float(row["saving_adjusted_eur"]) - saving


def build_ledger_chart_savings(
    slot_starts: Sequence[datetime],
    history_slot_count: int,
    state: sl.LedgerState,
    battery_params: dict | None,
    rows: Sequence[dict[str, Any]],
    *,
    window_start: datetime,
    window_end: datetime,
    closed_slots: dict[str, list[dict[str, Any]]] | None = None,
    hint: str | None = None,
) -> dict[str, Any]:
    """Slot series and day figures [€] of one chart window as JSON dict; open-day values ``None`` if unbooked."""
    saving, soc_correction = (
        open_day_figures(state, battery_params) if state.slots else (None, None)
    )
    with_eur, without_eur, states = _slot_series(
        slot_starts, history_slot_count, state, closed_slots or {}
    )
    closed_days = [
        {
            "day_start": str(item["day_start"]),
            "day_end": str(item["day_end"]),
            "saving_eur": float(item["saving_eur"]),
            "saving_adjusted_eur": float(item["saving_adjusted_eur"]),
            "incomplete": bool(item.get("incomplete")),
        }
        for item in rows
        if datetime.fromisoformat(str(item["day_end"])) > window_start
        and datetime.fromisoformat(str(item["day_start"])) < window_end
    ]
    has_line = any(state_ in (SLOT_COUNTED, SLOT_SKIPPED) for state_ in states)
    if hint is None and not (has_line or closed_days):
        hint = HINT_NO_DATA
    return {
        "slot_with_eur": with_eur,
        "slot_without_eur": without_eur,
        "slot_states": states,
        "slot_shadow_soc": _slot_shadow_soc(slot_starts, history_slot_count, state),
        "open_day_start": state.day_start.isoformat(),
        "open_day_end": state.day_end.isoformat(),
        "saving_euro": saving,
        "soc_correction_euro": soc_correction,
        "closed_days": closed_days,
        "hint": hint,
    }


def load_ledger_chart_savings(
    slot_starts: Sequence[datetime],
    history_slot_count: int,
    *,
    window_start: datetime,
    window_end: datetime,
) -> dict[str, Any]:
    """Ledger figures of a chart window from the runtime files, or a hint why there are none."""
    count = len(slot_starts)
    loaded = store.peek_state()
    if loaded.restart_reason == sl.CHAIN_STATE_UNREADABLE:
        return _no_ledger(count, history_slot_count, HINT_UNREADABLE)
    if loaded.state is None:
        return _no_ledger(count, history_slot_count, HINT_NOT_RUNNING)
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    batteries = house_balance_batteries(config.get_battery_params_list())
    try:
        rows = store.read_rows()
        closed_slots, hint = _closed_slots_in_window(
            rows, window_start=window_start, window_end=window_end
        )
        return build_ledger_chart_savings(
            slot_starts,
            history_slot_count,
            loaded.state,
            sl.shadow_battery_params(batteries) if batteries else None,
            rows,
            window_start=window_start,
            window_end=window_end,
            closed_slots=closed_slots,
            hint=hint,
        )
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("savings ledger: Chart 2 cannot read the ledger (%s).", exc)
        return _no_ledger(count, history_slot_count, HINT_UNREADABLE)


def _closed_slots_in_window(
    rows: Sequence[dict[str, Any]],
    *,
    window_start: datetime,
    window_end: datetime,
) -> tuple[dict[str, list[dict[str, Any]]], str | None]:
    in_window = [
        row
        for row in rows
        if datetime.fromisoformat(str(row["day_end"])) > window_start
        and datetime.fromisoformat(str(row["day_start"])) < window_end
    ]
    try:
        return store.closed_day_slots(in_window), None
    except store.SlotFileError as exc:
        logger.warning("%s", exc)
        return {}, HINT_SLOTS_UNREADABLE
