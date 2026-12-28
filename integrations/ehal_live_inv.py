"""AC power limit writes per inverter."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ehal import EhalWriteError
from integrations.ehal_live_ref import live

logger = logging.getLogger("integrations.ehal_live")


def _planning_inverters() -> list[dict]:
    raw = getattr(live.config, "_planning_inverters", None)
    if raw is None and hasattr(live.config, "get"):
        try:
            raw = live.config.get("_planning_inverters", None)
        except TypeError:
            raw = None
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _planning_pv_systems() -> list[dict]:
    raw = getattr(live.config, "_planning_pv_systems", None)
    if raw is None and hasattr(live.config, "get"):
        try:
            raw = live.config.get("_planning_pv_systems", None)
        except TypeError:
            raw = None
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _mapped_inv_limit_ids() -> set[str]:
    from ehal.inverter_fields import binding_address, inv_field

    mapped: set[str] = set()
    for inv in _planning_inverters():
        inv_id = str(inv.get("id") or "").strip()
        if not inv_id:
            continue
        bindings = inv.get("ehal_bindings")
        bind_map = bindings if isinstance(bindings, dict) else {}
        if inv_field(inv_id, "set_inv_ac_power_limit") not in bind_map:
            continue
        addr = binding_address(bind_map, inv_id, "set_inv_ac_power_limit")
        if live.is_openems_backend() and live._openems_channel_parts(addr) is None:
            continue
        mapped.add(inv_id)
    return mapped


def _battery_params_for_inv_limits() -> list[dict]:
    get_list = getattr(live.config, "get_battery_params_list", None)
    if callable(get_list):
        return [b for b in (get_list() or []) if isinstance(b, dict)]
    bat = live.config.get_battery_params()
    return [bat] if isinstance(bat, dict) else []


def _inv_limit_fields_w(
    *,
    plant_curtail_kw: float,
    matrix_row: dict[str, Any] | None,
    milp_plan: dict[str, Any] | None,
) -> dict[str, float]:
    from ehal.inverter_fields import inv_field
    from optimizer.inv_ac_power_limit import (
        allocate_inv_ac_limits_kw,
        eligible_inv_limit_ids,
        inv_ac_limit_setpoint_w,
        max_discharge_kw_by_inverter,
        planned_charge_kw_by_inverter,
        planned_discharge_kw_by_inverter,
        pv_kwp_by_inverter,
    )

    inverters = _planning_inverters()
    if not inverters:
        return {}
    writable = eligible_inv_limit_ids(inverters, mapped_ids=_mapped_inv_limit_ids())
    if not writable:
        return {}
    pv_systems = _planning_pv_systems()
    batteries = _battery_params_for_inv_limits()
    limits_kw = allocate_inv_ac_limits_kw(
        inverters=inverters,
        writable_ids=writable,
        plant_curtail_kw=float(plant_curtail_kw or 0.0),
        matrix_row=matrix_row if isinstance(matrix_row, dict) else {},
        pv_systems=pv_systems,
        pv_kwp_by_inverter=pv_kwp_by_inverter(pv_systems),
        force_discharge_kw_by_inverter=max_discharge_kw_by_inverter(batteries),
        planned_discharge_by_inverter=planned_discharge_kw_by_inverter(
            milp_plan, battery_params=batteries
        ),
        planned_charge_by_inverter=planned_charge_kw_by_inverter(
            milp_plan, battery_params=batteries
        ),
    )
    return {
        inv_field(inv_id, "set_inv_ac_power_limit"): inv_ac_limit_setpoint_w(limit_kw)
        for inv_id, limit_kw in limits_kw.items()
    }


def released_inv_limit(inverter_id: str) -> float:
    """Published value that lifts the AC limit of an inverter (Loxone kW, else W)."""
    from ehal.field_registry import require_loxone_write
    from optimizer.inv_ac_power_limit import (
        inv_ac_limit_setpoint_w,
        inverter_unconstrained_kw,
        max_discharge_kw_by_inverter,
        pv_kwp_by_inverter,
    )

    rating_kw = None
    for inv in _planning_inverters():
        if str(inv.get("id") or "").strip() == inverter_id:
            rating_kw = inverter_unconstrained_kw(
                inv,
                pv_kwp=pv_kwp_by_inverter(_planning_pv_systems()).get(inverter_id, 0.0),
                force_discharge_kw=max_discharge_kw_by_inverter(_battery_params_for_inv_limits()).get(
                    inverter_id, 0.0
                ),
            )
    limit_w = inv_ac_limit_setpoint_w(rating_kw)
    if live.is_ehal_push_backend():
        return limit_w
    live.require_loxone_backend()
    return float(require_loxone_write("set_inv_ac_power_limit", limit_w))


_curtailed_limits_kw: dict[str, float] = {}


def curtailed_limits_kw() -> dict[str, float]:
    """Last written AC limit [kW] of each inverter held below its rating."""
    return dict(_curtailed_limits_kw)


def _note_curtailed(fields_w: dict[str, float], released_w: dict[str, float]) -> None:
    from ehal.inverter_fields import parse_inv_entity_scoped

    global _curtailed_limits_kw
    _curtailed_limits_kw = {
        scoped[0]: watts / 1000.0
        for field, watts in fields_w.items()
        if watts < released_w[field] - 1.0 and (scoped := parse_inv_entity_scoped(field))
    }


def write_inv_ac_limits_from_plan(
    *,
    plant_curtail_kw: float = 0.0,
    matrix_row: dict[str, Any] | None = None,
    milp_plan: dict[str, Any] | None = None,
) -> tuple[EhalWriteError | None, list[dict[str, Any]]]:
    """Write the AC limit of each inverter; returns (error or None, trace rows)."""
    fields_w = _inv_limit_fields_w(
        plant_curtail_kw=plant_curtail_kw,
        matrix_row=matrix_row,
        milp_plan=milp_plan,
    )
    if not fields_w:
        _note_curtailed({}, {})
        return None, []
    released_w = _inv_limit_fields_w(plant_curtail_kw=0.0, matrix_row=matrix_row, milp_plan=milp_plan)

    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if live.is_ehal_network_backend():
        adapter = live.get_network_adapter()
        writer = getattr(adapter, "write_mapped_fields", None)
        if not callable(writer):
            logger.warning(
                "EHAL: adapter has no write_mapped_fields — skip inverter AC limits"
            )
            return None, []
        error = writer(fields_w)
        if error is not None:
            live.persist_write_error(error)
        else:
            _note_curtailed(fields_w, released_w)
        return error, live.build_ehal_write_records(
            fields_w,
            written_at=ts,
            error=error,
            skipped=live._last_skipped(adapter),
            unconfigured=live._last_unconfigured(adapter),
        )

    live.require_loxone_backend()
    from integrations.loxone_comm_trace import serialize_write_records
    from integrations.loxone_writes import write_inv_ac_power_limits

    records = write_inv_ac_power_limits(fields_w)
    _note_curtailed(fields_w, released_w)
    return None, serialize_write_records(records)
