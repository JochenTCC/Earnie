"""Floor of the virtual powerstation reserve per slot."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

from .battery import idle_drain_hold_kwh, idle_drain_kw

logger = logging.getLogger(__name__)

RESERVE_KWH_KEY = "_virtual_reserve_kwh"
FLOOR_SOC_KEY = "_virtual_reserve_floor_soc"
BASE_MIN_SOC_KEY = "_virtual_reserve_base_min_soc"
BASIS_PRICE_KEY = "_virtual_reserve_basis_price"
BASIS_AT_KEY = "_virtual_reserve_basis_at"

SOC_READING_RESOLUTION_PCT = 1.0
BAND_MIN_READING_STEPS = 2
BAND_HOLD_SLOTS = 8

_EPS = 1e-9


@dataclass(frozen=True)
class ReserveFloorPlan:
    """Per-slot floor of the primary house battery (energies in kWh)."""

    base_kwh: float
    reserve_floor_kwh: float
    reserve_kwh: float
    pays: list[bool]
    fill_price: list[float | None]
    fill_at: list[datetime | None]
    floor_kwh: list[float]

    @property
    def held_now(self) -> bool:
        """The reserve has to be in the battery at the end of slot 0."""
        return bool(self.floor_kwh) and self.floor_kwh[0] > self.base_kwh + _EPS

    def first_paying_slot(self) -> int | None:
        for t, pays in enumerate(self.pays):
            if pays:
                return t
        return None


def slot_start(matrix: list[dict[str, Any]], index: int) -> datetime:
    """Exact tz-aware start of matrix slot ``index``; ``ValueError`` without one."""
    slot = matrix[index].get("slot_datetime")
    if not isinstance(slot, datetime) or slot.tzinfo is None:
        raise ValueError(
            "Virtuelle Reserve: Matrix-Slot "
            f"{index} hat keinen Zeitpunkt mit Zeitzone (slot_datetime={slot!r}); "
            "Füllzeitpunkt der Reserve nicht bestimmbar."
        )
    return slot


def _parse_basis_at(raw: object) -> datetime:
    value = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError(f"Virtuelle Reserve: Füllzeitpunkt ohne Zeitzone ({raw!r}).")
    return value


def _validated_efficiency(bat: dict, dt_h: float) -> float:
    if dt_h <= 0.0:
        raise ValueError(f"reserve_price_floor: dt_h must be > 0, got {dt_h}")
    if "efficiency" not in bat:
        raise ValueError("Virtuelle Reserve: Batterieparameter ohne efficiency.")
    eff = float(bat["efficiency"])
    if not 0.0 < eff <= 1.0:
        raise ValueError(f"Virtuelle Reserve: efficiency {eff!r} außerhalb (0, 1].")
    return eff


def _fill_cost(
    bat: dict,
    price: float,
    hold_h: float,
    *,
    eff: float,
    eta_rt: float,
    drain: bool,
    reserve_kwh: float,
    floor_soc: float,
) -> float:
    hold = 0.0
    if drain and price > 0.0:
        hold = (
            price / eff
            * idle_drain_hold_kwh(bat, max(0.0, hold_h), held_soc=floor_soc)
            / reserve_kwh
        )
    return price / eta_rt + hold


def _cheapest_fill(
    cost: Callable[[float, float], float],
    prices: list[float],
    t: int,
    *,
    dt_h: float,
    basis_price: object,
) -> tuple[float | None, float | None, int | None]:
    best_cost: float | None = None
    best_price: float | None = None
    best_slot: int | None = None
    if basis_price is not None:
        best_cost = cost(float(basis_price), t * dt_h)
        best_price = float(basis_price)
    for s in range(t):
        c = cost(prices[s], (t - s) * dt_h)
        if best_cost is None or c < best_cost - _EPS:
            best_cost, best_price, best_slot = c, prices[s], s
    return best_cost, best_price, best_slot


def _fill_time(
    matrix: list[dict[str, Any]],
    ok: bool,
    best_slot: int | None,
    basis_at: datetime | None,
) -> datetime | None:
    if not ok:
        return None
    if best_slot is None:
        return basis_at
    return slot_start(matrix, best_slot)


def reserve_price_floor(
    bat: dict,
    matrix: list[dict[str, Any]],
    *,
    horizon: int,
    dt_h: float,
) -> ReserveFloorPlan | None:
    """Floor per slot for the primary battery ``bat``; ``None`` without a virtual reserve."""
    reserve_kwh = float(bat.get(RESERVE_KWH_KEY) or 0.0)
    if reserve_kwh <= _EPS or FLOOR_SOC_KEY not in bat:
        return None
    eff = _validated_efficiency(bat, dt_h)
    eta_rt = eff * eff
    capacity = float(bat["battery_capacity_kwh"])
    base_kwh = float(bat[BASE_MIN_SOC_KEY]) / 100.0 * capacity
    reserve_floor_kwh = float(bat[FLOOR_SOC_KEY]) / 100.0 * capacity
    horizon = min(int(horizon), len(matrix))
    prices = [float(matrix[t]["k_act"]) for t in range(horizon)]
    drain = idle_drain_kw(bat) > 0.0
    floor_soc = float(bat[FLOOR_SOC_KEY])
    cost = partial(
        _fill_cost,
        bat,
        eff=eff,
        eta_rt=eta_rt,
        drain=drain,
        reserve_kwh=reserve_kwh,
        floor_soc=floor_soc,
    )

    basis_price = bat.get(BASIS_PRICE_KEY)
    basis_at: datetime | None = None
    if basis_price is not None and horizon > 0:
        basis_at = _parse_basis_at(bat[BASIS_AT_KEY])

    pays: list[bool] = []
    fill_price: list[float | None] = []
    fill_at: list[datetime | None] = []
    for t in range(horizon):
        best_cost, best_price, best_slot = _cheapest_fill(
            cost, prices, t, dt_h=dt_h, basis_price=basis_price
        )
        ok = best_cost is not None and prices[t] > best_cost + _EPS
        pays.append(ok)
        fill_price.append(best_price if ok else None)
        fill_at.append(_fill_time(matrix, ok, best_slot, basis_at))

    floor_kwh = [
        reserve_floor_kwh if (pays[k] or (k + 1 < horizon and pays[k + 1])) else base_kwh
        for k in range(horizon)
    ]
    return ReserveFloorPlan(
        base_kwh=base_kwh,
        reserve_floor_kwh=reserve_floor_kwh,
        reserve_kwh=reserve_kwh,
        pays=pays,
        fill_price=fill_price,
        fill_at=fill_at,
        floor_kwh=floor_kwh,
    )


def reserve_floor_band_soc_pct(bat: dict, *, dt_h: float) -> float:
    """Width of the refill band in SoC points."""
    if dt_h <= 0.0:
        raise ValueError(f"reserve_floor_band_soc_pct: dt_h must be > 0, got {dt_h}")
    capacity = float(bat["battery_capacity_kwh"])
    if capacity <= 0.0:
        raise ValueError(f"Virtuelle Reserve: battery_capacity_kwh {capacity!r} <= 0.")
    minimum = BAND_MIN_READING_STEPS * SOC_READING_RESOLUTION_PCT
    held_soc = float(bat[FLOOR_SOC_KEY])
    drain_pct = (
        idle_drain_hold_kwh(bat, BAND_HOLD_SLOTS * dt_h, held_soc=held_soc) / capacity * 100.0
    )
    return max(minimum, drain_pct)


def banded_floor_kwh(
    plan: ReserveFloorPlan,
    bat: dict,
    *,
    e_init: float,
    dt_h: float,
) -> list[float]:
    """Floor (kWh) per slot with the tolerance."""
    floors = list(plan.floor_kwh)
    if not plan.held_now:
        return floors
    capacity = float(bat["battery_capacity_kwh"])
    step_kwh = SOC_READING_RESOLUTION_PCT / 100.0 * capacity
    band_kwh = reserve_floor_band_soc_pct(bat, dt_h=dt_h) / 100.0 * capacity
    floor = plan.reserve_floor_kwh
    bottom = max(plan.base_kwh, floor - band_kwh)
    start = float(e_init)
    if start > floor + step_kwh + _EPS:
        return floors
    from .ess_min_soc import device_holds_floor

    drain_kwh = idle_drain_kw(bat) * dt_h
    refill = start < bottom - _EPS
    hold_from = start
    if not refill and start > floor and device_holds_floor(bat, plan.floor_kwh[0]):
        hold_from = floor
    for k, value in enumerate(floors):
        if value <= plan.base_kwh + _EPS:
            break
        held = floor - drain_kwh * k if refill else hold_from - drain_kwh * (k + 1)
        floors[k] = max(plan.base_kwh, held)
    if refill:
        logger.info(
            "Virtuelle Reserve: Start %.3f kWh unter dem Band (%.3f kWh) – ein Nachladeblock "
            "bis zur Untergrenze %.3f kWh.",
            start,
            bottom,
            floor,
        )
    else:
        logger.info(
            "Virtuelle Reserve: Start %.3f kWh im Toleranzband [%.3f, %.3f] kWh um die "
            "Untergrenze %.3f kWh – halten, weder nachladen noch entladen.",
            start,
            bottom,
            floor + step_kwh,
            floor,
        )
    return floors


def reachable_floor_kwh(
    floors: list[float],
    plan: ReserveFloorPlan,
    bat: dict,
    *,
    e_init: float,
    dt_h: float,
) -> list[float]:
    """Floor (kWh) per slot that the battery can reach from ``e_init``."""
    eff = float(bat["efficiency"])
    max_charge = float(bat.get("max_charge_power_kw", bat.get("max_power_kw") or 0.0) or 0.0)
    step = (max_charge * eff - idle_drain_kw(bat)) * dt_h
    out: list[float] = []
    short_slots = 0
    for k, floor in enumerate(floors):
        if floor <= plan.base_kwh + _EPS:
            out.append(floor)
            continue
        reach = float(e_init) + (k + 1) * step
        if floor > reach + _EPS:
            short_slots += 1
            out.append(max(plan.base_kwh, reach))
        else:
            out.append(floor)
    if short_slots:
        logger.warning(
            "Virtuelle Reserve: Untergrenze %.3f kWh in %d Slot(s) vom Start (%.3f kWh) "
            "nicht erreichbar – auf das Erreichbare gesenkt, Aufbau so schnell wie möglich.",
            plan.reserve_floor_kwh,
            short_slots,
            float(e_init),
        )
    return out


def effective_floor_kwh(
    bat: dict,
    matrix: list[dict[str, Any]],
    *,
    horizon: int,
    e_init: float,
    dt_h: float,
) -> tuple[ReserveFloorPlan, list[float]] | None:
    """``(plan, floor in kWh per slot)``; None without a reserve."""
    plan = reserve_price_floor(bat, matrix, horizon=horizon, dt_h=dt_h)
    if plan is None:
        return None
    banded = banded_floor_kwh(plan, bat, e_init=e_init, dt_h=dt_h)
    return plan, reachable_floor_kwh(banded, plan, bat, e_init=e_init, dt_h=dt_h)
