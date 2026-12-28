"""Savings ledger: shadow plant slot engine and SA-day close. Spec: internal doc ``savings-ledger``."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Callable

from optimizer.slot_duration import DEFAULT_DT_H, quarter_hour_grid
from runtime_store.savings_ledger_flex import FlexDayInputs, retime_flex_day

from runtime_store.savings_ledger_slot import (  # noqa: F401
    _MEAN_ONLY_CHANNELS,
    _MEAN_OR_COUNTER_CHANNELS,
    _REQUIRED_POWER_KEYS,
    _SOC_EDGES,
    _SOURCE_COUNTER,
    _SOURCE_MEAN,
    SAVINGS_V,
    SAVINGS_V_REPLAY,
    SKIP_BEFORE_CHAIN,
    SKIP_DEAD_TELEMETRY,
    SKIP_ERROR,
    SKIP_FEW_SAMPLES,
    SKIP_MISSING,
    SKIP_NO_CYCLE,
    SKIP_NO_POWER,
    SKIP_NO_PRICE,
    SKIP_NOT_MEAN,
    LedgerSlot,
    _cost_eur,
    _delivered_kw,
    _has_counter_source,
    _shadow_step,
    _sources_allowed,
    advance_slot,
    ledger_house_kw,
    replay_day,
    shadow_battery_params,
    slot_skip_reason,
    with_plant_soc,
)


# --- SA-day close

INCOMPLETE_COVERAGE = 0.8

P_REF_IMPORT_WEIGHTED = "import_weighted"
P_REF_TIME_MEAN = "time_mean"
P_REF_CARRIED = "carried"
P_REF_NO_BATTERY = "no_battery"

CHAIN_FIRST_RUN = "first_run"
CHAIN_STATE_UNREADABLE = "state_unreadable"
CHAIN_SAVINGS_V_CHANGED = "savings_v_changed"
CHAIN_BACKFILL = "backfill"
CHAIN_BATTERY_CHANGED = "battery_changed"

DayBounds = Callable[[datetime], tuple[datetime, datetime]]
DayFlex = Callable[["LedgerState"], FlexDayInputs]


@dataclass(frozen=True)
class LedgerInput:
    """One closed slot as the ledger sees it; prices [ct/kWh], ``planned_flex_kw`` [kW]."""

    slot_start: datetime
    closed: dict[str, Any] | None
    k_act_cent: float | None
    k_push_cent: float | None
    planned_flex_kw: dict[str, float] = field(default_factory=dict)
    filter_native: dict[str, dict[str, float]] = field(default_factory=dict)
    plugged_in: dict[str, bool] = field(default_factory=dict)
    shadow_limits: dict[str, float] | None = None


@dataclass(frozen=True)
class LedgerState:
    """Shadow chain and the open SA-day; JSON round trip via ``to_dict`` / ``from_dict``."""

    savings_v: int
    chain_start: datetime
    chain_start_reason: str
    shadow_soc: float | None
    day_start: datetime
    day_end: datetime
    last_slot_start: datetime | None
    soc_actual_end: float | None
    prev_correction_eur: float | None
    slots: tuple[dict[str, Any], ...]
    days_closed: int = 0
    pending_slot: dict[str, Any] | None = None
    # Chain SoC [%] at the start of the open day; None without battery.
    shadow_soc_day_start: float | None = None

    def to_dict(self) -> dict[str, Any]:
        raw = {
            "savings_v": self.savings_v,
            "chain_start": self.chain_start.isoformat(),
            "chain_start_reason": self.chain_start_reason,
            "shadow_soc": self.shadow_soc,
            "day_start": self.day_start.isoformat(),
            "day_end": self.day_end.isoformat(),
            "last_slot_start": self.last_slot_start.isoformat() if self.last_slot_start else None,
            "soc_actual_end": self.soc_actual_end,
            "prev_correction_eur": self.prev_correction_eur,
            "slots": [dict(s) for s in self.slots],
            "days_closed": self.days_closed,
            "pending_slot": dict(self.pending_slot) if self.pending_slot else None,
        }
        if self.savings_v >= SAVINGS_V_REPLAY:
            raw["shadow_soc_day_start"] = self.shadow_soc_day_start
        return raw

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "LedgerState":
        """State from its dict; a missing or malformed field raises."""
        last = raw["last_slot_start"]
        soc_end = raw["soc_actual_end"]
        prev = raw["prev_correction_eur"]
        slots = raw["slots"]
        if not isinstance(slots, list) or not all(isinstance(s, dict) for s in slots):
            raise ValueError("savings ledger state: slots must be a list of objects")
        pending = raw.get("pending_slot")
        if pending is not None and not isinstance(pending, dict):
            raise ValueError("savings ledger state: pending_slot must be an object")
        savings_v = int(raw["savings_v"])
        soc = raw["shadow_soc"]
        day_start_soc = None
        if savings_v >= SAVINGS_V_REPLAY:
            day_start_soc = raw["shadow_soc_day_start"]
            if (soc is None) != (day_start_soc is None):
                raise ValueError(
                    "savings ledger state: shadow_soc and shadow_soc_day_start disagree on the battery"
                )
        elif soc is None:
            raise ValueError("savings ledger state: shadow_soc missing (a chain without battery needs v2)")
        return cls(
            savings_v=savings_v,
            chain_start=_aware(raw["chain_start"]),
            chain_start_reason=str(raw["chain_start_reason"]),
            shadow_soc=float(soc) if soc is not None else None,
            day_start=_aware(raw["day_start"]),
            day_end=_aware(raw["day_end"]),
            last_slot_start=_aware(last) if last is not None else None,
            soc_actual_end=float(soc_end) if soc_end is not None else None,
            prev_correction_eur=float(prev) if prev is not None else None,
            slots=tuple(dict(s) for s in slots),
            days_closed=int(raw["days_closed"]),
            pending_slot=dict(pending) if pending else None,
            shadow_soc_day_start=float(day_start_soc) if day_start_soc is not None else None,
        )


def _aware(value: Any) -> datetime:
    moment = datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError(f"savings ledger state: timestamp without offset: {value!r}")
    return moment


def start_chain(
    inp: LedgerInput,
    day_bounds: DayBounds,
    *,
    reason: str,
    savings_v: int = SAVINGS_V,
    with_battery: bool = True,
) -> LedgerState | None:
    """New shadow chain at the slot's SoC, ``None`` without SoC; the slot itself is not booked."""
    if inp.slot_start.tzinfo is None:
        raise ValueError("savings ledger: slot_start must be timezone-aware")
    if not with_battery and savings_v < SAVINGS_V_REPLAY:
        raise ValueError(f"savings ledger: a chain without battery needs savings_v >= {SAVINGS_V_REPLAY}")
    soc: float | None = None
    if with_battery:
        raw_soc = (inp.closed or {}).get("soc_start_percent")
        if raw_soc is None:
            return None
        soc = float(raw_soc)
    day_start, day_end = day_bounds(inp.slot_start)
    return LedgerState(
        savings_v=savings_v,
        chain_start=inp.slot_start,
        chain_start_reason=reason,
        shadow_soc=soc,
        day_start=day_start,
        day_end=day_end,
        last_slot_start=None,
        soc_actual_end=None,
        prev_correction_eur=None,
        slots=(),
        shadow_soc_day_start=soc if savings_v >= SAVINGS_V_REPLAY else None,
    )


@dataclass(frozen=True)
class DayClose:
    """A closed SA-day: ledger row, state for the slot record and chain SoC [%]."""

    row: dict[str, Any]
    closing: "LedgerState"
    chain_soc: float | None


def advance(
    state: LedgerState,
    inp: LedgerInput,
    battery_params: dict | None,
    day_bounds: DayBounds,
    *,
    app_version: str,
    dt_h: float = DEFAULT_DT_H,
    day_flex: DayFlex | None = None,
) -> tuple[LedgerState, dict[str, Any] | None]:
    """Book one closed slot: (new state, row of the day this slot closed or ``None``)."""
    state, closed_day = advance_with_slots(
        state, inp, battery_params, day_bounds, app_version=app_version, dt_h=dt_h, day_flex=day_flex
    )
    return state, closed_day.row if closed_day is not None else None


def advance_with_slots(
    state: LedgerState,
    inp: LedgerInput,
    battery_params: dict | None,
    day_bounds: DayBounds,
    *,
    app_version: str,
    dt_h: float = DEFAULT_DT_H,
    day_flex: DayFlex | None = None,
) -> tuple[LedgerState, DayClose | None]:
    """Book one closed slot: (new state, ``DayClose`` or ``None``); old slots are ignored."""
    if inp.slot_start.tzinfo is None:
        raise ValueError("savings ledger: slot_start must be timezone-aware")
    if state.last_slot_start is not None and inp.slot_start <= state.last_slot_start:
        return state, None
    closed_day = None
    if inp.slot_start >= state.day_end:
        closed_day = close_open_day(
            state, battery_params, app_version=app_version, dt_h=dt_h, day_flex=day_flex
        )
        day_start, day_end = day_bounds(inp.slot_start)
        replay = state.savings_v >= SAVINGS_V_REPLAY
        state = replace(
            state,
            day_start=day_start,
            day_end=day_end,
            soc_actual_end=None,
            prev_correction_eur=closed_day.row["soc_correction_eur"],
            slots=(),
            days_closed=state.days_closed + 1,
            shadow_soc=closed_day.chain_soc,
            shadow_soc_day_start=closed_day.chain_soc if replay else None,
        )
    if inp.k_act_cent is None or inp.k_push_cent is None:
        slot = LedgerSlot(
            counted=False,
            skip_reason=SKIP_NO_PRICE,
            cost_with_eur=0.0,
            cost_without_eur=0.0,
            shadow_soc_next=state.shadow_soc,
            import_kwh_with=0.0,
            import_kwh_without=0.0,
            export_kwh_with=0.0,
            export_kwh_without=0.0,
            shadow_battery_kw=0.0,
        )
    else:
        slot = advance_slot(
            inp.closed,
            state.shadow_soc,
            battery_params,
            k_act_cent=inp.k_act_cent,
            k_push_cent=inp.k_push_cent,
            dt_h=dt_h,
            shadow_limits=inp.shadow_limits,
        )
    soc_actual_end = state.soc_actual_end
    closed = inp.closed or {}
    if slot.counted and closed.get("soc_end_percent") is not None:
        soc_actual_end = float(closed["soc_end_percent"])
    state = replace(
        state,
        shadow_soc=slot.shadow_soc_next,
        last_slot_start=inp.slot_start,
        soc_actual_end=soc_actual_end,
        slots=state.slots + (_slot_row(inp, slot, dt_h),),
    )
    return state, closed_day


def record_error_slot(state: LedgerState, slot_start: datetime) -> LedgerState:
    """State with the slot booked as skipped (``error``); unchanged for old slots or another day."""
    if state.last_slot_start is not None and slot_start <= state.last_slot_start:
        return state
    if not (state.day_start <= slot_start < state.day_end):
        return state
    row = {
        "slot_start": slot_start.isoformat(),
        "counted": False,
        "skip_reason": SKIP_ERROR,
        "cost_with_eur": 0.0,
        "cost_without_eur": 0.0,
        "import_kwh_with": 0.0,
        "import_kwh_without": 0.0,
        "export_kwh_with": 0.0,
        "export_kwh_without": 0.0,
        "k_act_cent": None,
        "k_push_cent": None,
        "shadow_soc_end": state.shadow_soc,
        "house_kwh": 0.0,
        "pv_kwh": 0.0,
    }
    return replace(state, last_slot_start=slot_start, slots=state.slots + (row,))


def _slot_row(inp: LedgerInput, slot: LedgerSlot, dt_h: float) -> dict[str, Any]:
    row: dict[str, Any] = {
        "slot_start": inp.slot_start.isoformat(),
        "counted": slot.counted,
        "skip_reason": slot.skip_reason,
        "cost_with_eur": slot.cost_with_eur,
        "cost_without_eur": slot.cost_without_eur,
        "import_kwh_with": slot.import_kwh_with,
        "import_kwh_without": slot.import_kwh_without,
        "export_kwh_with": slot.export_kwh_with,
        "export_kwh_without": slot.export_kwh_without,
        "k_act_cent": inp.k_act_cent,
        "k_push_cent": inp.k_push_cent,
        "shadow_soc_end": slot.shadow_soc_next,
        "house_kwh": 0.0,
        "pv_kwh": 0.0,
    }
    if slot.counted:
        closed = inp.closed or {}
        row["house_kwh"] = ledger_house_kw(closed) * dt_h
        row["pv_kwh"] = float(closed["pv_kw"]) * dt_h
        row["flex_planned_kwh"] = {
            str(cid): float(kw) * dt_h for cid, kw in (inp.planned_flex_kw or {}).items()
        }
        row["flex_delivered_kwh"] = {
            str(cid): float(kw or 0.0) * dt_h for cid, kw in (closed.get("flex_kw") or {}).items()
        }
        if inp.filter_native:
            row["filter_native"] = {str(cid): dict(window) for cid, window in inp.filter_native.items()}
        if inp.plugged_in:
            row["plugged_in"] = {str(cid): bool(state) for cid, state in inp.plugged_in.items()}
        if inp.shadow_limits:
            row["shadow_limits"] = {str(k): float(v) for k, v in inp.shadow_limits.items()}
    return row


def _grid_slot_starts(day_start: datetime, day_end: datetime, dt_h: float) -> list[datetime]:
    step = timedelta(hours=dt_h)
    minutes = int(step.total_seconds() // 60)
    first = day_start.replace(minute=(day_start.minute // minutes) * minutes, second=0, microsecond=0)
    if first < day_start:
        first += step
    return quarter_hour_grid(first, day_end, step=step, include_end=False)


def _slots_in_day(day_start: datetime, day_end: datetime, dt_h: float) -> int:
    return len(_grid_slot_starts(day_start, day_end, dt_h))


def _unbooked_slot_reasons(state: LedgerState, dt_h: float) -> dict[str, int]:
    booked = {datetime.fromisoformat(str(s["slot_start"])) for s in state.slots}
    reasons: dict[str, int] = {}
    for moment in _grid_slot_starts(state.day_start, state.day_end, dt_h):
        if moment in booked:
            continue
        reason = SKIP_BEFORE_CHAIN if moment < state.chain_start else SKIP_NO_CYCLE
        reasons[reason] = reasons.get(reason, 0) + 1
    return reasons


def _sum_flex(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    total: dict[str, float] = {}
    for row in rows:
        for cid, kwh in (row.get(key) or {}).items():
            total[cid] = total.get(cid, 0.0) + float(kwh)
    return {cid: round(kwh, 3) for cid, kwh in sorted(total.items()) if abs(kwh) >= 0.0005}


def _p_ref_of_counted(
    counted: list[dict[str, Any]], import_with: float
) -> tuple[float | None, str | None]:
    if counted and import_with > 0.0:
        p_ref = sum(s["import_kwh_with"] * s["k_act_cent"] for s in counted) / import_with
        return p_ref, P_REF_IMPORT_WEIGHTED
    if counted:
        return sum(s["k_act_cent"] for s in counted) / len(counted), P_REF_TIME_MEAN
    return None, None


def _soc_correction(
    state: LedgerState,
    battery_params: dict | None,
    p_ref: float | None,
    basis: str | None,
    prev: float,
) -> tuple[float | None, float, float, str | None]:
    if battery_params is None:
        if state.savings_v < SAVINGS_V_REPLAY:
            raise ValueError(f"savings ledger: a day without battery needs savings_v >= {SAVINGS_V_REPLAY}")
        return None, 0.0, 0.0, P_REF_NO_BATTERY
    if p_ref is None or state.soc_actual_end is None:
        return p_ref, prev, prev, P_REF_CARRIED
    energy_kwh = (
        (state.soc_actual_end - state.shadow_soc)
        / 100.0
        * float(battery_params["battery_capacity_kwh"])
        * float(battery_params["efficiency"])
    )
    return p_ref, energy_kwh * p_ref / 100.0, prev, basis


def _skipped_slot_reasons(state: LedgerState, dt_h: float) -> dict[str, int]:
    skipped = _unbooked_slot_reasons(state, dt_h)
    for s in state.slots:
        if not s["counted"]:
            skipped[s["skip_reason"]] = skipped.get(s["skip_reason"], 0) + 1
    return skipped


def close_day(
    state: LedgerState,
    battery_params: dict | None,
    *,
    app_version: str,
    dt_h: float = DEFAULT_DT_H,
) -> dict[str, Any]:
    """Ledger row of the open day of ``state``; money [EUR], energy [kWh]."""
    counted = [s for s in state.slots if s["counted"]]
    slots_total = _slots_in_day(state.day_start, state.day_end, dt_h)
    cost_with = sum(s["cost_with_eur"] for s in counted)
    cost_without = sum(s["cost_without_eur"] for s in counted)
    import_with = sum(s["import_kwh_with"] for s in counted)
    prev = state.prev_correction_eur if state.prev_correction_eur is not None else 0.0
    p_ref, basis = _p_ref_of_counted(counted, import_with)
    p_ref, correction, prev, basis = _soc_correction(state, battery_params, p_ref, basis, prev)
    saving = cost_without - cost_with
    coverage = len(counted) / slots_total if slots_total else 0.0
    skipped = _skipped_slot_reasons(state, dt_h)
    row: dict[str, Any] = {
        "savings_v": state.savings_v,
        "chain_start": state.chain_start.isoformat(),
        "day_start": state.day_start.isoformat(),
        "day_end": state.day_end.isoformat(),
        "slots_total": slots_total,
        "slots_present": len(counted),
        "slots_skipped": dict(sorted(skipped.items())),
        "errors": skipped.get(SKIP_ERROR, 0),
        "coverage": round(coverage, 3),
        "incomplete": coverage < INCOMPLETE_COVERAGE,
        "cost_with_eur": round(cost_with, 4),
        "cost_without_eur": round(cost_without, 4),
        "saving_eur": round(saving, 4),
        "soc_actual_end_pct": state.soc_actual_end,
        "soc_shadow_end_pct": round(state.shadow_soc, 2) if state.shadow_soc is not None else None,
        "p_ref_cent": round(p_ref, 3) if p_ref is not None else None,
        "p_ref_basis": basis,
        "soc_correction_eur": round(correction, 4),
        "soc_correction_prev_eur": round(prev, 4),
        "saving_adjusted_eur": round(saving + correction - prev, 4),
        "import_kwh_with": round(import_with, 3),
        "import_kwh_without": round(sum(s["import_kwh_without"] for s in counted), 3),
        "export_kwh_with": round(sum(s["export_kwh_with"] for s in counted), 3),
        "export_kwh_without": round(sum(s["export_kwh_without"] for s in counted), 3),
        "flex_planned_kwh": _sum_flex(counted, "flex_planned_kwh"),
        "flex_delivered_kwh": _sum_flex(counted, "flex_delivered_kwh"),
        "app_version": app_version,
    }
    if state.days_closed == 0:
        row["chain_start_reason"] = state.chain_start_reason
    return row


# --- Day replay


def _flex_retimed_kwh(per_slot_kw: list[dict[str, float]], dt_h: float) -> dict[str, float]:
    total: dict[str, float] = {}
    for slot in per_slot_kw:
        for cid, kw in slot.items():
            total[cid] = total.get(cid, 0.0) + kw * dt_h
    return {cid: round(kwh, 3) for cid, kwh in sorted(total.items()) if abs(kwh) >= 0.0005}


def close_open_day(
    state: LedgerState,
    battery_params: dict | None,
    *,
    app_version: str,
    dt_h: float = DEFAULT_DT_H,
    day_flex: DayFlex | None = None,
) -> DayClose:
    """``DayClose`` (row, closing state, chain SoC [%]) of the open day of ``state``."""
    if state.savings_v < SAVINGS_V_REPLAY:
        row = close_day(state, battery_params, app_version=app_version, dt_h=dt_h)
        return DayClose(row, state, state.shadow_soc)
    if day_flex is None:
        raise ValueError("savings ledger: closing a v2 day needs the day's flex inputs (day_flex)")
    if (battery_params is None) != (state.shadow_soc_day_start is None):
        raise ValueError("savings ledger: battery parameters and the chain's shadow SoC disagree")
    inputs = day_flex(state)
    retiming = retime_flex_day(
        state.slots, inputs.consumers, inputs.profiles_kw, inputs.windows, dt_h=dt_h
    )
    replayed, end_soc = replay_day(
        state.slots,
        state.shadow_soc_day_start,
        battery_params,
        retiming.per_slot_kw,
        dt_h=dt_h,
        fuel_eur_per_slot=retiming.fuel_eur_per_slot,
    )
    logged, _ = replay_day(state.slots, state.shadow_soc_day_start, battery_params, None, dt_h=dt_h)
    closing = replace(state, slots=replayed, shadow_soc=end_soc)
    row = close_day(closing, battery_params, app_version=app_version, dt_h=dt_h)
    logged_saving = sum(s["cost_without_eur"] - s["cost_with_eur"] for s in logged if s["counted"])
    row["flex_retimed_kwh"] = _flex_retimed_kwh(retiming.per_slot_kw, dt_h)
    row["flex_timing"] = dict(sorted(retiming.timing.items()))
    row["flex_logged_reasons"] = dict(sorted(retiming.logged_reasons.items()))
    row["saving_logged_timing_eur"] = round(logged_saving, 4)
    row["fuel_saved_kwh"] = round(retiming.fuel_kwh, 3)
    row["fuel_saved_eur"] = round(sum(retiming.fuel_eur_per_slot), 4)
    row["flex_native_window_source"] = {
        cid: window.native_source
        for cid, window in sorted(inputs.windows.items())
        if window.native_source is not None
    }
    return DayClose(row, closing, end_soc)


# --- Slot series of closed days

_DAY_SLOT_FIELDS = (
    "slot_start",
    "counted",
    "skip_reason",
    "cost_with_eur",
    "cost_without_eur",
    "house_kwh",
)


def day_slots_record(state: LedgerState) -> dict[str, Any]:
    """Slot file record of the open day of ``state``; ``KeyError`` for a slot row lacking a field."""
    return {
        "savings_v": state.savings_v,
        "chain_start": state.chain_start.isoformat(),
        "day_start": state.day_start.isoformat(),
        "day_end": state.day_end.isoformat(),
        "slots": [{key: slot[key] for key in _DAY_SLOT_FIELDS} for slot in state.slots],
    }


def check_day_slots(row: dict[str, Any], record: dict[str, Any]) -> None:
    """Raise ``ValueError`` unless the slots of ``record`` add up to the ledger ``row``."""
    slots = record["slots"]
    counted = sum(1 for slot in slots if slot["counted"])
    if counted != row["slots_present"]:
        raise ValueError(
            f"day {row['day_start']}: {counted} counted slots, the ledger row has {row['slots_present']}"
        )
    for key in ("cost_with_eur", "cost_without_eur"):
        total = round(sum(float(slot[key]) for slot in slots), 4)
        if total != float(row[key]):
            raise ValueError(f"day {row['day_start']}: slots sum {key} {total}, the ledger row has {row[key]}")


def open_day_figures(state: LedgerState, battery_params: dict | None) -> tuple[float, float]:
    """(Saving [EUR], SoC correction [EUR]) of the open SA-day, as if it closed now."""
    row = close_day(state, battery_params, app_version="")
    saving = float(row["saving_eur"])
    return saving, float(row["saving_adjusted_eur"]) - saving


def lifetime_summary(rows: list[dict[str, Any]], chain_start: datetime) -> dict[str, Any]:
    """Totals of one chain at the current ``SAVINGS_V``: days, slots, ``saving_adjusted_eur`` [EUR]."""
    key = chain_start.isoformat()
    chain = [r for r in rows if r.get("chain_start") == key and r.get("savings_v") == SAVINGS_V]
    return {
        "savings_v": SAVINGS_V,
        "chain_start": key,
        "days": len(chain),
        "incomplete_days": sum(1 for r in chain if r.get("incomplete")),
        "slots_present": sum(int(r["slots_present"]) for r in chain),
        "saving_adjusted_eur": round(sum(float(r["saving_adjusted_eur"]) for r in chain), 4),
    }
