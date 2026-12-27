"""Savings ledger: reference timing of the flex consumers per SA-day. Spec: internal doc ``savings-ledger``."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from optimizer.consumer_power import power_limits_kw
from optimizer.filter_context import filter_schedule_enabled, slot_in_native_window
from optimizer.generic_flex_context import consumer_generic_eligible_indices, generic_flex_window
from optimizer.sim_baseline import _is_ev_consumer, build_shaped_flex_kw_per_slot

is_ev_consumer = _is_ev_consumer
from optimizer.slot_duration import DEFAULT_DT_H
from optimizer.thermal_flex_context import (
    consumer_thermal_eligible_indices,
    is_heating_rod_consumer,
    is_thermal_flex_consumer,
    thermal_flex_window,
)

# ``flex_timing`` per consumer (row format).
TIMING_PROFILE = "profile"
TIMING_NATIVE_WINDOW = "native_window"
TIMING_ENABLE_WINDOW = "enable_window"
TIMING_LOGGED = "logged"
TIMING_LOGGED_NO_METER = "logged_no_meter"
TIMING_NO_ENERGY = "no_energy"
TIMING_FUEL = "fuel"
TIMING_PLUG_IN = "plug_in"
TIMING_LOGGED_NO_PLUG_STATE = "logged_no_plug_state"

REASON_NO_SHAPE_NO_WINDOW = "no_shape_no_window"
REASON_EXCEEDS_ELIGIBLE = "exceeds_eligible_slots"
REASON_NOT_CONFIGURED = "not_configured"
REASON_PROFILE_ERROR = "profile_error"
REASON_NO_FUEL_PRICE = "no_fuel_price"

# Values of the row field ``flex_native_window_source``.
NATIVE_SOURCE_LOG = "log"
NATIVE_SOURCE_CONFIG = "config"

_ENERGY_EPSILON_KWH = 1e-3
_SHAPE_EPSILON = 1e-6


@dataclass(frozen=True)
class ConsumerWindows:
    """Windows of one consumer as indices into the day's slot rows (``None``: not configured)."""

    enable_slots: frozenset[int] | None
    native_slots: frozenset[int] | None
    native_source: str | None = None


@dataclass(frozen=True)
class FlexDayInputs:
    """Day replay inputs besides the slot rows; ``profiles_kw`` [kW] per consumer and slot, or ``None``."""

    consumers: list[dict]
    profiles_kw: dict[str, list[float]] | None
    windows: dict[str, ConsumerWindows]


@dataclass(frozen=True)
class FlexRetiming:
    """Reference flex of one SA-day: ``per_slot_kw`` [kW], energies [kWh], fuel cost [EUR] per slot."""

    per_slot_kw: list[dict[str, float]]
    timing: dict[str, str]
    logged_reasons: dict[str, str]
    delivered_kwh: dict[str, float]
    fuel_eur_per_slot: list[float]
    fuel_kwh: float


def consumer_windows(
    consumer: dict,
    slot_starts_local: list[datetime],
    *,
    logged_native: dict[str, float] | None,
) -> ConsumerWindows:
    """Windows of ``consumer`` over the slots; ``slot_starts_local`` are naive local times."""
    for moment in slot_starts_local:
        if moment.tzinfo is not None:
            raise ValueError("savings ledger flex: slot starts must be naive local times")
    enable = _enable_slots(consumer, slot_starts_local)
    native: frozenset[int] | None = None
    source: str | None = None
    if filter_schedule_enabled(consumer):
        native, source = _native_slots(consumer, slot_starts_local, logged_native)
    return ConsumerWindows(
        enable_slots=frozenset(enable) if enable is not None else None,
        native_slots=native,
        native_source=source,
    )


def _enable_slots(consumer: dict, slot_starts_local: list[datetime]) -> set[int] | None:
    pseudo = [{"slot_datetime": moment} for moment in slot_starts_local]
    every = list(range(len(pseudo)))
    enable: set[int] | None = None
    if (is_thermal_flex_consumer(consumer) or is_heating_rod_consumer(consumer)) and thermal_flex_window(
        consumer
    ):
        enable = set(consumer_thermal_eligible_indices(pseudo, consumer, every))
    if generic_flex_window(consumer):
        generic = set(consumer_generic_eligible_indices(pseudo, consumer, every))
        enable = generic if enable is None else enable & generic
    return enable


def _native_slots(
    consumer: dict,
    slot_starts_local: list[datetime],
    logged_native: dict[str, float] | None,
) -> tuple[frozenset[int] | None, str | None]:
    if logged_native is not None:
        start = logged_native["native_start_hour"]
        duration = logged_native["native_duration_hours"]
        source = NATIVE_SOURCE_LOG
    else:
        fallback = (consumer.get("filter_schedule") or {}).get("config_fallback") or {}
        start = fallback.get("native_start_hour")
        duration = fallback.get("native_duration_hours")
        source = NATIVE_SOURCE_CONFIG if start is not None and duration is not None else None
    if start is None or duration is None:
        return None, source
    native = frozenset(
        i
        for i, moment in enumerate(slot_starts_local)
        if slot_in_native_window(moment, float(start), float(duration))
    )
    return native, source


def _logged_kw(rows: list[dict[str, Any]], cid: str, dt_h: float) -> list[float]:
    return [
        float((row.get("flex_delivered_kwh") or {}).get(cid, 0.0)) / dt_h if row["counted"] else 0.0
        for row in rows
    ]


def _reference_shape(
    n: int,
    counted: list[int],
    profile_kw: list[float] | None,
    windows: ConsumerWindows,
) -> tuple[str, list[int], list[float]] | None:
    if windows.enable_slots is not None:
        bound = [i for i in counted if i in windows.enable_slots]
    else:
        bound = list(counted)
    native = windows.native_slots
    if native is not None and any(i in native for i in bound):
        return TIMING_NATIVE_WINDOW, bound, [1.0 if i in native else 0.0 for i in range(n)]
    if profile_kw is not None and sum(max(0.0, profile_kw[i]) for i in bound) > _SHAPE_EPSILON:
        return TIMING_PROFILE, bound, list(profile_kw)
    if windows.enable_slots is not None and bound:
        enabled = set(bound)
        return TIMING_ENABLE_WINDOW, bound, [1.0 if i in enabled else 0.0 for i in range(n)]
    return None


def _ev_plugged_slots(rows: list[dict[str, Any]], counted: list[int], cid: str) -> list[int] | None:
    eligible: list[int] = []
    for i in counted:
        charged = float((rows[i].get("flex_delivered_kwh") or {}).get(cid, 0.0)) > 0.0
        state = (rows[i].get("plugged_in") or {}).get(cid)
        if charged and state is None:
            return None
        if charged or state is True:
            eligible.append(i)
    return eligible


def retime_flex_day(
    slot_rows: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    consumers: list[dict],
    profiles_kw: dict[str, list[float]] | None,
    windows: dict[str, ConsumerWindows],
    *,
    dt_h: float,
) -> FlexRetiming:
    """``FlexRetiming`` of one day: each consumer's delivered energy in its timing without Earnie."""
    if abs(float(dt_h) - float(DEFAULT_DT_H)) > 1e-12:
        raise ValueError(f"savings ledger flex: the shape builder runs on {DEFAULT_DT_H} h slots, got {dt_h}")
    rows = list(slot_rows)
    n = len(rows)
    acc = _RetimeDay(
        rows=rows,
        dt_h=dt_h,
        counted=[i for i, row in enumerate(rows) if row["counted"]],
        per_slot=[{} for _ in range(n)],
        fuel_eur=[0.0] * n,
    )
    configured: set[str] = set()
    for consumer in consumers:
        cid = str(consumer["id"])
        configured.add(cid)
        _retime_consumer(acc, consumer, cid, profiles_kw, windows)

    extra = sorted(
        {cid for i in acc.counted for cid in (rows[i].get("flex_delivered_kwh") or {})} - configured
    )
    for cid in extra:
        acc.delivered[cid] = sum(float(rows[i]["flex_delivered_kwh"].get(cid, 0.0)) for i in acc.counted)
        acc.keep_logged(cid, TIMING_LOGGED, REASON_NOT_CONFIGURED)
    return FlexRetiming(acc.per_slot, acc.timing, acc.reasons, acc.delivered, acc.fuel_eur, acc.fuel_kwh)


@dataclass
class _RetimeDay:
    rows: list[dict[str, Any]]
    dt_h: float
    counted: list[int]
    per_slot: list[dict[str, float]]
    fuel_eur: list[float]
    fuel_kwh: float = 0.0
    timing: dict[str, str] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    delivered: dict[str, float] = field(default_factory=dict)

    def keep_logged(self, cid: str, label: str, reason: str | None = None) -> None:
        for i, kw in enumerate(_logged_kw(self.rows, cid, self.dt_h)):
            self.per_slot[i][cid] = kw
        self.timing[cid] = label
        if reason is not None:
            self.reasons[cid] = reason

    def place(self, cid: str, per_slot_kw: list[dict[str, float]], label: str) -> None:
        for i in range(len(self.rows)):
            self.per_slot[i][cid] = per_slot_kw[i][cid]
        self.timing[cid] = label


def _retime_consumer(
    acc: _RetimeDay,
    consumer: dict,
    cid: str,
    profiles_kw: dict[str, list[float]] | None,
    windows: dict[str, ConsumerWindows],
) -> None:
    rows, counted, n = acc.rows, acc.counted, len(acc.rows)
    if cid not in windows:
        raise ValueError(f"savings ledger flex: no windows for consumer '{cid}'")
    profile = profiles_kw.get(cid) if profiles_kw is not None else None
    if profile is not None and len(profile) != n:
        raise ValueError(
            f"savings ledger flex: profile of '{cid}' has {len(profile)} values for {n} slot rows"
        )
    energy = sum(float(rows[i].get("flex_delivered_kwh", {}).get(cid, 0.0)) for i in counted)
    acc.delivered[cid] = energy
    has_meter = any(cid in (rows[i].get("flex_delivered_kwh") or {}) for i in counted)
    if not has_meter:
        acc.keep_logged(cid, TIMING_LOGGED_NO_METER)
    elif energy <= _ENERGY_EPSILON_KWH:
        acc.keep_logged(cid, TIMING_NO_ENERGY)
    elif _is_ev_consumer(consumer):
        _retime_ev(acc, consumer, cid, energy)
    elif is_heating_rod_consumer(consumer) and not consumer["parent_heat_electric"]:
        _retime_rod_on_fuel(acc, consumer, cid)
    elif profiles_kw is None:
        acc.keep_logged(cid, TIMING_LOGGED, REASON_PROFILE_ERROR)
    else:
        _retime_shaped(acc, consumer, cid, energy, _reference_shape(n, counted, profile, windows[cid]))


def _exceeds_eligible(consumer: dict, energy: float, eligible: list[int], dt_h: float) -> bool:
    _, max_kw = power_limits_kw(consumer)
    return energy > len(eligible) * max_kw * dt_h + _ENERGY_EPSILON_KWH


def _retime_ev(acc: _RetimeDay, consumer: dict, cid: str, energy: float) -> None:
    eligible = _ev_plugged_slots(acc.rows, acc.counted, cid)
    if eligible is None:
        acc.keep_logged(cid, TIMING_LOGGED_NO_PLUG_STATE)
        return
    if _exceeds_eligible(consumer, energy, eligible, acc.dt_h):
        acc.keep_logged(cid, TIMING_LOGGED, REASON_EXCEEDS_ELIGIBLE)
        return
    n = len(acc.rows)
    shape = [1.0 if i == eligible[0] else 0.0 for i in range(n)]
    shaped = build_shaped_flex_kw_per_slot(n, [consumer], {cid: energy}, {cid: shape}, {cid: eligible})
    acc.place(cid, shaped.per_slot, TIMING_PLUG_IN)


def _retime_rod_on_fuel(acc: _RetimeDay, consumer: dict, cid: str) -> None:
    credit = consumer.get("fuel_credit_cent_per_kwh")
    if credit is None:
        acc.keep_logged(cid, TIMING_LOGGED, REASON_NO_FUEL_PRICE)
        return
    efficiency = float(consumer["parent_heat_efficiency"])
    for i, row in enumerate(acc.rows):
        acc.per_slot[i][cid] = 0.0
        rod_kwh = float((row.get("flex_delivered_kwh") or {}).get(cid, 0.0)) if row["counted"] else 0.0
        acc.fuel_eur[i] += rod_kwh * float(credit) / 100.0
        acc.fuel_kwh += rod_kwh / efficiency
    acc.timing[cid] = TIMING_FUEL


def _retime_shaped(
    acc: _RetimeDay,
    consumer: dict,
    cid: str,
    energy: float,
    reference: tuple[str, list[int], list[float]] | None,
) -> None:
    if reference is None:
        acc.keep_logged(cid, TIMING_LOGGED, REASON_NO_SHAPE_NO_WINDOW)
        return
    label, eligible, shape = reference
    if _exceeds_eligible(consumer, energy, eligible, acc.dt_h):
        acc.keep_logged(cid, TIMING_LOGGED, REASON_EXCEEDS_ELIGIBLE)
        return
    n = len(acc.rows)
    shaped = build_shaped_flex_kw_per_slot(n, [consumer], {cid: energy}, {cid: shape}, {cid: eligible})
    if shaped.no_shape_ids:
        raise AssertionError(f"savings ledger flex: '{cid}' reached the builder without a shape")
    acc.place(cid, shaped.per_slot, label)
