"""Measured PV per PV system for the current slot of the planning matrix."""
from __future__ import annotations

import logging
from typing import Any

import config
from optimizer.milp_inverter import is_grid_tied, raw_pv_kw_by_inverter

logger = logging.getLogger(__name__)

EXPORT_LIMIT_MARGIN_KW = 0.25
AC_LIMIT_MARGIN_KW = 0.25
AC_LIMIT_MARGIN_SHARE = 0.05
BATTERY_IDLE_KW = 0.1

_last_export_cap_kw: float | None = None


def note_export_cap(cap_kw: float | None) -> None:
    """Remember the export limit [kW] sent in this cycle; None = no limit."""
    global _last_export_cap_kw
    _last_export_cap_kw = cap_kw


def apply_measured_pv_by_system(row: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """Set ``expected_p_pv_by_system`` [kW DC] of ``row`` in place from the measured plant PV."""
    from house_config.inverter import inverter_efficiency
    from integrations.pv_attribution import grid_tied_inverters_with_pv

    forecast = row.get("expected_p_pv_by_system")
    if not isinstance(forecast, dict):
        return
    pv_systems = config.get_planning_pv_systems()
    inverters = config.get_planning_inverters()
    eligible = {str(inv["id"]).strip(): inv for inv in grid_tied_inverters_with_pv(inverters, pv_systems)}
    if not eligible:
        return
    row.setdefault("expected_p_pv_by_system_raw", dict(forecast))
    forecast_dc = raw_pv_kw_by_inverter(row, inverters=inverters, pv_systems=pv_systems)
    plant_ac_kw = float(snapshot["pv_kw"])
    pv_ac_kw = _measured_ac_kw_by_inverter(plant_ac_kw, eligible, pv_systems)
    highest_ac_kw = pv_ac_kw or dict.fromkeys(eligible, plant_ac_kw)
    if pv_ac_kw is None:
        pv_ac_kw = _split_by_forecast(plant_ac_kw, eligible, pv_systems, forecast_dc)
    measured_dc = {i: max(0.0, kw) / inverter_efficiency(eligible[i]) for i, kw in pv_ac_kw.items()}
    curtailed = _curtailed_inverter_ids(row, snapshot, highest_ac_kw)
    by_system = dict(forecast)
    for inv_id, dc_kw in measured_dc.items():
        if inv_id in curtailed:
            dc_kw = max(dc_kw, forecast_dc[inv_id])
        by_system.update(_split_over_systems(dc_kw, inv_id, pv_systems, forecast))
    row["expected_p_pv_by_system"] = by_system


def _measured_ac_kw_by_inverter(
    plant_ac_kw: float, eligible: dict[str, dict], pv_systems: list[dict]
) -> dict[str, float] | None:
    from integrations import ehal_live
    from integrations.pv_attribution import attribute_plant_pv_to_inverters_w

    if len(eligible) == 1:
        return dict.fromkeys(eligible, plant_ac_kw)
    scoped = ehal_live.collect_scoped_pv_live_w()
    if scoped:
        try:
            return attribute_plant_pv_to_inverters_w(
                plant_ac_kw, scoped_live=scoped, inverters=list(eligible.values()), pv_systems=pv_systems
            )
        except ValueError as exc:
            logger.warning("PV-Messung je Wechselrichter unvollständig, Aufteilung nach Prognose: %s", exc)
    return None


def _split_by_forecast(
    plant_ac_kw: float, eligible: dict[str, dict], pv_systems: list[dict], forecast_dc: dict[str, float]
) -> dict[str, float]:
    from house_config.inverter import inverter_efficiency

    weights = {inv_id: forecast_dc[inv_id] * inverter_efficiency(inv) for inv_id, inv in eligible.items()}
    return _shares(plant_ac_kw, weights, _kwp_by_inverter(eligible, pv_systems))


def _kwp_by_inverter(eligible: dict[str, dict], pv_systems: list[dict]) -> dict[str, float]:
    from optimizer.inv_ac_power_limit import pv_kwp_by_inverter

    kwp = pv_kwp_by_inverter(pv_systems)
    return {inv_id: kwp.get(inv_id, 0.0) for inv_id in eligible}


def _split_over_systems(
    dc_kw: float, inv_id: str, pv_systems: list[dict], forecast: dict[str, Any]
) -> dict[str, float]:
    systems = [pv for pv in pv_systems if str(pv.get("inverter_id") or "").strip() == inv_id]
    ids = [str(pv["id"]).strip() for pv in systems]
    weights = {pv_id: max(0.0, float(forecast.get(pv_id) or 0.0)) for pv_id in ids}
    kwp = {pv_id: float(pv.get("pv_kwp") or 0.0) for pv_id, pv in zip(ids, systems, strict=True)}
    return _shares(dc_kw, weights, kwp)


def _shares(total: float, *weightings: dict[str, float]) -> dict[str, float]:
    for weights in weightings:
        weight_sum = sum(weights.values())
        if weight_sum > 0.0:
            return {key: total * weight / weight_sum for key, weight in weights.items()}
    keys = list(weightings[0])
    return dict.fromkeys(keys, total / len(keys))


def _curtailed_inverter_ids(
    row: dict[str, Any], snapshot: dict[str, Any], pv_ac_kw: dict[str, float]
) -> set[str]:
    from integrations.ehal_live_inv import curtailed_limits_kw

    if _export_limit_reached(row, snapshot):
        return set(pv_ac_kw)
    limits = {inv_id: kw for inv_id, kw in curtailed_limits_kw().items() if inv_id in pv_ac_kw}
    if not limits:
        return set()
    battery_kw = _battery_ac_kw_by_inverter(float(snapshot["battery_kw"]))
    return {
        inv_id
        for inv_id, limit_kw in limits.items()
        if pv_ac_kw[inv_id] + battery_kw.get(inv_id, 0.0) >= limit_kw - max(AC_LIMIT_MARGIN_KW, AC_LIMIT_MARGIN_SHARE * limit_kw)
    }


def _battery_ac_kw_by_inverter(battery_kw: float) -> dict[str, float]:
    from house_config.powerstation import is_virtual_powerstation

    on_the_house_bus = {str(inv["id"]).strip() for inv in config.get_planning_inverters() if is_grid_tied(inv)}
    owners = on_the_house_bus & {
        str(battery.get("inverter_id") or "").strip()
        for battery in config.get_battery_params_list()
        if not is_virtual_powerstation(battery)
    }
    return dict.fromkeys(owners, battery_kw if len(owners) == 1 else max(0.0, battery_kw))


def _export_limit_reached(row: dict[str, Any], snapshot: dict[str, Any]) -> bool:
    from optimizer.live_export_limit import resolve_live_export_context

    now = resolve_live_export_context(matrix_row=row)["effective_export_cap_kw"]
    caps = [cap for cap in (now, _last_export_cap_kw) if cap is not None]
    if not caps:
        return False
    export_kw = -float(snapshot["grid_kw"])
    return export_kw >= min(caps) - EXPORT_LIMIT_MARGIN_KW and float(snapshot["battery_kw"]) <= BATTERY_IDLE_KW
