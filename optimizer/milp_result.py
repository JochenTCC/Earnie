"""MILP-Ergebnis: Plan-Extraktion und Entscheidungs-Logging."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from . import battery as bat
from .consumer_power import uses_pv_follow
from .milp_consumers import (
    _consumer_powers_at,
    _consumer_pv_follow_at_all,
    _planned_consumer_kwh,
)
from .reserve_price_floor import BASE_MIN_SOC_KEY

if TYPE_CHECKING:
    from .milp_horizon import MilpHorizonModel

logger = logging.getLogger(__name__)

# Schedule slot key: the primary battery's lower SoC bound (%) at the end of the slot where the
# virtual reserve raised it above the configured min_soc (not for the device minimum SoC alone).
RESERVE_FLOOR_SOC_KEY = "reserve_floor_soc_percent"
# Schedule slot: SoC (%) per house battery below which it does not discharge in this slot.
DISCHARGE_FLOOR_SOC_KEY = "discharge_floor_soc_by_ess"
# Set (True) in slots whose reserve floor the device minimum SoC does not cover: a hold there is
# sent as Entladesperre (``ess_min_soc.planned_mode_as_sent``).
RESERVE_ABOVE_DEVICE_KEY = "reserve_above_device_min_soc"
# Raised by less than this (SoC %) counts as not raised (float noise of the bound).
_RAISED_FLOOR_MIN_PCT = 0.05


def _var_value_at(variables: list, hour_index: int) -> float:
    value = variables[hour_index].varValue
    return value if value is not None else 0.0


def _extract_milp_plan_at(model: MilpHorizonModel, hour_index: int) -> dict[str, Any]:
    plan: dict[str, Any] = {
        "p_grid_buy": _var_value_at(model.p_grid_buy, hour_index),
        "p_grid_sell": _var_value_at(model.p_grid_sell, hour_index),
        "p_charge": _var_value_at(model.p_charge, hour_index),
        "p_discharge": _var_value_at(model.p_discharge, hour_index),
    }
    curtail_vars = getattr(model, "p_pv_curtail", None)
    if curtail_vars:
        plan["p_pv_curtail"] = _var_value_at(curtail_vars, hour_index)
    cap_slack = getattr(model, "import_cap_slack", None)
    if cap_slack and cap_slack[hour_index] is not None:
        plan["import_cap_slack_kw"] = _var_value_at(cap_slack, hour_index)
        # Limit of the slot: Automatik follows the plan's partial discharge (bat.import_cap_*).
        plan["import_cap_limit_kw"] = float(model.import_cap_limits[hour_index])
    ess_map = _extract_ess_plan_at(model, hour_index)
    if ess_map:
        plan["ess"] = ess_map
    return plan


def _extract_ess_plan_at(model: MilpHorizonModel, hour_index: int) -> dict[str, dict[str, float]]:
    """Per-ESS charge/discharge of the slot (empty without per-ESS variables)."""
    ess_ids = getattr(model, "ess_ids", None) or []
    charge_by = getattr(model, "p_charge_by_ess", None) or {}
    discharge_by = getattr(model, "p_discharge_by_ess", None) or {}
    ess_map: dict[str, dict[str, float]] = {}
    if not (ess_ids and charge_by and discharge_by):
        return ess_map
    for ess_id in ess_ids:
        c_vars = charge_by.get(ess_id)
        d_vars = discharge_by.get(ess_id)
        if not c_vars or not d_vars:
            continue
        ess_map[ess_id] = {
            "p_charge": _var_value_at(c_vars, hour_index),
            "p_discharge": _var_value_at(d_vars, hour_index),
        }
    return ess_map


def _extract_milp_plan(model: MilpHorizonModel) -> dict[str, float]:
    return _extract_milp_plan_at(model, 0)


def _normalize_preset_by_slot(
    preset_powers_t0_or_by_slot: dict[str, float] | dict[int, dict[str, float]] | None,
) -> dict[int, dict[str, float]]:
    """Legacy t0 map {cid: kW} or hour→{cid: kW}."""
    if not preset_powers_t0_or_by_slot:
        return {}
    sample_key = next(iter(preset_powers_t0_or_by_slot))
    sample_val = preset_powers_t0_or_by_slot[sample_key]
    if isinstance(sample_val, dict):
        return {
            int(slot): {str(cid): float(power) for cid, power in powers.items()}
            for slot, powers in preset_powers_t0_or_by_slot.items()
        }
    return {
        0: {
            str(cid): float(power)
            for cid, power in preset_powers_t0_or_by_slot.items()
        }
    }


def _soc_clamp_percent(
    model: MilpHorizonModel, ess_id: str | None, min_soc: float, max_soc: float
) -> tuple[float, float]:
    """SoC range of a plan: the limits, widened for a battery that starts outside them.

    ``ess_id`` ``None`` is the primary battery. Also widened down to the lowest energy bound of
    the plan: a held reserve floor sinks with the idle drain (``sink_bounds_with_idle_drain``).
    """
    ess_ids = model.ess_ids or []
    key = ess_id
    if key is None and ess_ids:
        key = ess_ids[0]
    min_soc = min(min_soc, _lowest_bound_percent(model, key, min_soc))
    relaxed = model.relaxed_soc_bounds_percent
    if not isinstance(relaxed, dict) or not relaxed or key not in relaxed:
        return min_soc, max_soc
    low, high = relaxed[key]
    return min(min_soc, low), max(max_soc, high)


def _lowest_bound_percent(model: MilpHorizonModel, key: str | None, default: float) -> float:
    e_vars = (model.e_batt_by_ess or {}).get(key) if key is not None else None
    params = (model.battery_params_by_id or {}).get(key) if key is not None else None
    capacity = float((params or {}).get("battery_capacity_kwh") or 0.0)
    lows = [v.lowBound for v in e_vars or [] if v.lowBound is not None]
    if not lows or capacity <= 0.0:
        return default
    return min(lows) / capacity * 100.0


def _plan_soc_range(model: MilpHorizonModel, battery_params: dict) -> tuple[float, float, float]:
    """SoC range in % and capacity of the plan's SoC (``model.e_batt``).

    One house battery: its limits, widened for a start outside them. Several: the plant battery
    (``plant_soc_params``) with the energy range of all batteries, each widened the same way.
    """
    from .milp_horizon import plant_soc_params

    params = plant_soc_params(model, battery_params)
    capacity = float(params["battery_capacity_kwh"])
    if params is battery_params:
        min_soc, max_soc = _soc_clamp_percent(
            model, None, float(params["min_soc"]), float(params["max_soc"])
        )
        return min_soc, max_soc, capacity
    if capacity <= 0.0:
        return float(params["min_soc"]), float(params["max_soc"]), capacity
    e_low = 0.0
    e_high = 0.0
    for ess_id in model.ess_ids or []:
        bat_params = (model.battery_params_by_id or {})[ess_id]
        cap = float(bat_params.get("battery_capacity_kwh") or 0.0)
        low, high = _soc_clamp_percent(
            model,
            ess_id,
            float(bat_params.get("min_soc") or 0.0),
            float(bat_params.get("max_soc") or 100.0),
        )
        e_low += cap * low
        e_high += cap * high
    return e_low / capacity, e_high / capacity, capacity


def _planned_soc_by_ess_at(model: MilpHorizonModel, hour_index: int) -> dict[str, float]:
    """End-of-slot SoC (%) per ESS from ``e_batt_by_ess`` (empty when single/legacy)."""
    ess_ids = getattr(model, "ess_ids", None) or []
    e_by = getattr(model, "e_batt_by_ess", None) or {}
    params_by = getattr(model, "battery_params_by_id", None) or {}
    if len(ess_ids) < 2 or not e_by:
        return {}
    out: dict[str, float] = {}
    for ess_id in ess_ids:
        e_vars = e_by.get(ess_id)
        bat_params = params_by.get(ess_id) or {}
        if not e_vars or hour_index >= len(e_vars):
            continue
        e_val = e_vars[hour_index].varValue
        capacity = float(bat_params.get("battery_capacity_kwh") or 0.0)
        min_soc = float(bat_params.get("min_soc") or 0.0)
        max_soc = float(bat_params.get("max_soc") or 100.0)
        min_soc, max_soc = _soc_clamp_percent(model, ess_id, min_soc, max_soc)
        out[str(ess_id)] = bat.planned_soc_percent_from_energy(
            float(e_val) if e_val is not None else 0.0,
            capacity,
            min_soc,
            max_soc,
        )
    return out


def raised_floor_soc_by_slot(model: MilpHorizonModel) -> list[float | None]:
    """Primary battery's raised SoC floor (%) per slot; ``None`` where the reserve raises nothing.

    The floor is the energy bound at the end of the slot (``reserve_floor_kwh``). That bound
    also carries the device minimum SoC, so only the slots the reserve itself raises count
    (``reserve_raised_slots``). The base is the configured min_soc under the reserve.
    """
    horizon = int(model.horizon)
    floors = model.reserve_floor_kwh
    ess_ids = model.ess_ids or []
    if not floors or not ess_ids:
        return [None] * horizon
    raised = model.reserve_raised_slots
    if raised is None:
        raise ValueError("Reserve-Boden: reserve_floor_kwh ohne reserve_raised_slots.")
    params = (model.battery_params_by_id or {})[ess_ids[0]]
    capacity = float(params["battery_capacity_kwh"])
    if capacity <= 0.0:
        raise ValueError(f"Reserve-Boden: Kapazität {capacity!r} der Primärbatterie ≤ 0.")
    base_pct = float(params.get(BASE_MIN_SOC_KEY, params["min_soc"]))
    out: list[float | None] = []
    for t in range(horizon):
        pct = float(floors[t]) / capacity * 100.0
        out.append(round(pct, 1) if raised[t] and pct > base_pct + _RAISED_FLOOR_MIN_PCT else None)
    return out


def discharge_floor_soc_by_slot(model: MilpHorizonModel) -> list[dict[str, float]]:
    """SoC floor (%) of the primary battery per slot; empty where it is the configured min_soc.

    The higher of the plan's own bound (virtual reserve, ``reserve_floor_kwh``) and the minimum
    SoC the device holds (``set_ess_min_soc``). The slot simulation must stop a discharge there,
    as the plan and the plant do; ``raised_floor_soc_by_slot`` only marks the paying slots.
    """
    from .ess_min_soc import DEVICE_MIN_SOC_KEY

    horizon = int(model.horizon)
    ess_ids = model.ess_ids or []
    if not ess_ids:
        return [{} for _ in range(horizon)]
    params = (model.battery_params_by_id or {})[ess_ids[0]]
    capacity = float(params.get("battery_capacity_kwh") or 0.0)
    if capacity <= 0.0:
        return [{} for _ in range(horizon)]
    min_soc = float(params["min_soc"])
    device = float(params.get(DEVICE_MIN_SOC_KEY, min_soc))
    out: list[dict[str, float]] = []
    for t in range(horizon):
        floor = max(min_soc, device)
        if model.reserve_floor_kwh:
            floor = max(floor, float(model.reserve_floor_kwh[t]) / capacity * 100.0)
        out.append({str(ess_ids[0]): floor} if floor > min_soc + 1e-9 else {})
    return out


def extract_horizon_schedule(
    model: MilpHorizonModel,
    battery_params: dict,
    preset_powers_t0_or_by_slot: dict[str, float] | dict[int, dict[str, float]] | None = None,
) -> list[dict[str, Any]]:
    """
    Extrahiert den vollen MILP-Stundenplan (Batterie + Flex) nach einem Solve.

    EV-Preset-Leistungen (außerhalb der MILP-Variablen) werden je Slot gemerged —
    Live meist nur Slot 0; SE open-loop am günstigsten eligible Slot.
    """
    min_soc, max_soc, capacity = _plan_soc_range(model, battery_params)
    presets_by_slot = _normalize_preset_by_slot(preset_powers_t0_or_by_slot)
    raised_floors = raised_floor_soc_by_slot(model)
    discharge_floors = discharge_floor_soc_by_slot(model)
    slots: list[dict[str, Any]] = []
    for t in range(model.horizon):
        milp_plan = _extract_milp_plan_at(model, t)
        consumer_powers, _ = _consumer_powers_at(model, t)
        slot_presets = presets_by_slot.get(t)
        if slot_presets:
            consumer_powers = {**consumer_powers, **slot_presets}
        e_val = model.e_batt[t].varValue
        planned_soc = bat.planned_soc_percent_from_energy(
            float(e_val) if e_val is not None else 0.0,
            capacity,
            min_soc,
            max_soc,
        )
        slot: dict[str, Any] = {
            "milp_plan": milp_plan,
            "consumer_powers": consumer_powers,
            "consumer_pv_follow": _consumer_pv_follow_at_all(model, t),
            "planned_soc_percent": planned_soc,
        }
        by_ess = _planned_soc_by_ess_at(model, t)
        if by_ess:
            slot["planned_soc_by_ess"] = by_ess
        if raised_floors[t] is not None:
            slot[RESERVE_FLOOR_SOC_KEY] = raised_floors[t]
        if discharge_floors[t]:
            slot[DISCHARGE_FLOOR_SOC_KEY] = discharge_floors[t]
        if model.reserve_above_device_slots and model.reserve_above_device_slots[t]:
            slot[RESERVE_ABOVE_DEVICE_KEY] = True
        slots.append(slot)
    return slots


def _log_milp_decision(
    current_hour: int,
    matrix: list[dict[str, Any]],
    current_soc: float,
    milp_plan: dict[str, float],
    model: MilpHorizonModel,
    remaining: dict[str, float],
    consumer_powers: dict[str, float],
    consumer_pv_follow: dict[str, int],
    mode: int,
    target_power: float,
    target_soc: float,
) -> None:
    opt_charge = milp_plan["p_charge"]
    opt_discharge = milp_plan["p_discharge"]
    opt_grid_buy = milp_plan["p_grid_buy"]
    logger.info(
        "MILP-Entscheidung %s:00 | Preis=%.2f ct | SoC=%.1f%% | "
        "Ladung=%.2f kW | Entladung=%.2f kW | Netzbezug=%.2f kW",
        current_hour,
        matrix[0]["k_act"],
        current_soc,
        opt_charge,
        opt_discharge,
        opt_grid_buy,
    )
    for consumer in model.planned_consumers:
        cid = consumer["id"]
        power_now = consumer_powers.get(cid, 0.0)
        planned_kwh = _planned_consumer_kwh(model, consumer)
        pv_flag = consumer_pv_follow.get(cid, 0)
        mode_txt = f" pv_follow={pv_flag}" if uses_pv_follow(consumer) else ""
        logger.debug(
            "MILP %s: jetzt=%s (%.2f kW)%s | Restziel=%.2f kWh | "
            "geplant=%.2f kWh | min_on=%s x 15min",
            consumer["name"],
            "AN" if power_now > 0 else "AUS",
            power_now,
            mode_txt,
            remaining.get(cid, 0.0),
            planned_kwh,
            consumer["min_on_quarterhours"],
        )
    modi_text = {
        bat.MODE_AUTOMATIK: "AUTOMATIK",
        bat.MODE_ZWANGS_LADEN: "ZWANGSLADEN",
        bat.MODE_ENTLADESPERRE: "ENTLADESPERRE",
        bat.MODE_ZWANGS_ENTLADEN: "ZWANGSENTLADEN",
    }
    logger.info(
        "MILP Steuerbefehl: %s (Leistung=%.2f kW, Ziel-SoC=%.1f%%)",
        modi_text[mode],
        target_power,
        target_soc,
    )
