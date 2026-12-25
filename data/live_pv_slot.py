"""Measured PV per PV system for the current slot of the planning matrix.

The plan reads ``expected_p_pv_by_system`` (DC), the control ``expected_p_pv`` (plant AC). Both must carry the
measurement, else the plan optimizes against the forecast while the control follows the real production.

While PV is curtailed the measurement hides the surplus: a plan without it would lift the curtailment, export, and
curtail again one cycle later. The curtailed inverters therefore keep the forecast when it is higher.
"""
from __future__ import annotations

import logging
from typing import Any

import config
from optimizer.milp_inverter import raw_pv_kw_by_inverter

logger = logging.getLogger(__name__)

# The export reaches its limit within this margin (control error of the device, rounding).
EXPORT_LIMIT_MARGIN_KW = 0.25
# Below this the battery counts as idle.
BATTERY_IDLE_KW = 0.1

_last_export_cap_kw: float | None = None


def note_export_cap(cap_kw: float | None) -> None:
    """Remember the export limit sent in this cycle; it still holds when the next cycle measures."""
    global _last_export_cap_kw
    _last_export_cap_kw = cap_kw


def apply_measured_pv_by_system(row: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """Set ``expected_p_pv_by_system`` of ``row`` from the measured plant PV (``snapshot['pv_kw']``, AC)."""
    from integrations.pv_attribution import grid_tied_inverters_with_pv

    forecast = row.get("expected_p_pv_by_system")
    if not isinstance(forecast, dict):
        return
    pv_systems = config.get_planning_pv_systems()
    inverters = config.get_planning_inverters()
    eligible = {str(inv["id"]).strip(): inv for inv in grid_tied_inverters_with_pv(inverters, pv_systems)}
    if not eligible:
        return
    # The snow check compares the measurement with the forecast.
    row.setdefault("expected_p_pv_by_system_raw", dict(forecast))
    forecast_dc = raw_pv_kw_by_inverter(row, inverters=inverters, pv_systems=pv_systems)
    measured_dc = _measured_dc_kw_by_inverter(float(snapshot["pv_kw"]), eligible, pv_systems, forecast_dc)
    curtailed = _curtailed_inverter_ids(row, snapshot, set(eligible))
    by_system = dict(forecast)
    for inv_id, dc_kw in measured_dc.items():
        if inv_id in curtailed:
            dc_kw = max(dc_kw, forecast_dc[inv_id])
        by_system.update(_split_over_systems(dc_kw, inv_id, pv_systems, forecast))
    row["expected_p_pv_by_system"] = by_system


def _measured_dc_kw_by_inverter(
    plant_ac_kw: float,
    eligible: dict[str, dict],
    pv_systems: list[dict],
    forecast_dc: dict[str, float],
) -> dict[str, float]:
    """Plant AC PV as DC per grid-tied inverter; the sum after the efficiency is the measurement again."""
    from house_config.inverter import inverter_efficiency

    efficiency = {inv_id: inverter_efficiency(inv) for inv_id, inv in eligible.items()}
    if len(eligible) == 1:
        ac_kw = dict.fromkeys(eligible, plant_ac_kw)
    else:
        ac_kw = _split_over_inverters(plant_ac_kw, eligible, pv_systems, forecast_dc, efficiency)
    return {inv_id: max(0.0, ac_kw[inv_id]) / efficiency[inv_id] for inv_id in eligible}


def _split_over_inverters(
    plant_ac_kw: float,
    eligible: dict[str, dict],
    pv_systems: list[dict],
    forecast_dc: dict[str, float],
    efficiency: dict[str, float],
) -> dict[str, float]:
    """By the measured power of each inverter; OpenEMS measures the plant sum only: by the forecast."""
    from integrations import ehal_live
    from integrations.pv_attribution import attribute_plant_pv_to_inverters_w

    scoped = ehal_live.collect_scoped_pv_live_w()
    if scoped:
        try:
            return attribute_plant_pv_to_inverters_w(
                plant_ac_kw, scoped_live=scoped, inverters=list(eligible.values()), pv_systems=pv_systems
            )
        except ValueError as exc:
            logger.warning("PV-Messung je Wechselrichter unvollständig, Aufteilung nach Prognose: %s", exc)
    weights = {inv_id: forecast_dc[inv_id] * efficiency[inv_id] for inv_id in eligible}
    return _shares(plant_ac_kw, weights, _kwp_by_inverter(eligible, pv_systems))


def _kwp_by_inverter(eligible: dict[str, dict], pv_systems: list[dict]) -> dict[str, float]:
    from optimizer.inv_ac_power_limit import pv_kwp_by_inverter

    kwp = pv_kwp_by_inverter(pv_systems)
    return {inv_id: kwp.get(inv_id, 0.0) for inv_id in eligible}


def _split_over_systems(
    dc_kw: float, inv_id: str, pv_systems: list[dict], forecast: dict[str, Any]
) -> dict[str, float]:
    """By the forecast; without one (night, snow switch) by the installed power."""
    systems = [pv for pv in pv_systems if str(pv.get("inverter_id") or "").strip() == inv_id]
    ids = [str(pv["id"]).strip() for pv in systems]
    weights = {pv_id: max(0.0, float(forecast.get(pv_id) or 0.0)) for pv_id in ids}
    kwp = {pv_id: float(pv.get("pv_kwp") or 0.0) for pv_id, pv in zip(ids, systems, strict=True)}
    return _shares(dc_kw, weights, kwp)


def _shares(total: float, *weightings: dict[str, float]) -> dict[str, float]:
    """``total`` by the first weighting that has a sum, else evenly."""
    for weights in weightings:
        weight_sum = sum(weights.values())
        if weight_sum > 0.0:
            return {key: total * weight / weight_sum for key, weight in weights.items()}
    keys = list(weightings[0])
    return dict.fromkeys(keys, total / len(keys))


def _curtailed_inverter_ids(row: dict[str, Any], snapshot: dict[str, Any], eligible: set[str]) -> set[str]:
    """Inverters whose production Earnie holds down: all at the export limit, else those with a lowered AC limit."""
    from integrations.ehal_live_inv import curtailed_inverter_ids

    if _export_limit_reached(row, snapshot):
        return eligible
    return eligible & curtailed_inverter_ids()


def _export_limit_reached(row: dict[str, Any], snapshot: dict[str, Any]) -> bool:
    """The export is at its limit and no battery is discharging, so the PV is what is held down.

    A limit that merely exists (a static house limit, dusk at a negative price) says nothing about the PV.
    """
    from optimizer.live_export_limit import resolve_live_export_context

    now = resolve_live_export_context(matrix_row=row)["effective_export_cap_kw"]
    caps = [cap for cap in (now, _last_export_cap_kw) if cap is not None]
    if not caps:
        return False
    export_kw = -float(snapshot["grid_kw"])
    return export_kw >= min(caps) - EXPORT_LIMIT_MARGIN_KW and float(snapshot["battery_kw"]) <= BATTERY_IDLE_KW
