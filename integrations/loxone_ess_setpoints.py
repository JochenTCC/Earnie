"""ESS setpoints for the Loxone/EHAL write path (no publishing)."""
from __future__ import annotations

import logging
import math

logger = logging.getLogger("integrations.loxone_writes")


def map_ess_setpoints(
    mode: int,
    target_power_kw: float,
    max_charge_power_kw: float,
    max_discharge_power_kw: float | None = None,
    *,
    automatik_discharge_cap_kw: float | None = None,
) -> tuple[float | None, float, float, int]:
    """(active [kW, + discharge] or None, charge limit [kW], discharge limit [kW], mode_hint 0/1/2)."""
    max_charge = max(0.0, abs(float(max_charge_power_kw)))
    if max_discharge_power_kw is None:
        max_discharge = max_charge
    else:
        max_discharge = max(0.0, abs(float(max_discharge_power_kw)))
    target = max(0.0, abs(float(target_power_kw)))
    if mode == 1:  # MODE_ZWANGS_LADEN
        return -target, max_charge, 0.0, 1
    if mode == 2:  # MODE_ENTLADESPERRE
        return None, max_charge, 0.0, 1
    if mode == 3:  # MODE_ZWANGS_ENTLADEN
        return target, 0.0, max_discharge, 2
    if automatik_discharge_cap_kw is not None:
        max_discharge = min(max_discharge, max(0.0, float(automatik_discharge_cap_kw)))
    return None, max_charge, max_discharge, 0


# [%-points]; TARGET_SOC_POWER_SHARE: share of the slot's SoC change
TARGET_SOC_REPORT_STEP_PCT = 1.0
TARGET_SOC_POWER_SHARE = 0.25


def ess_target_soc_buffer_percent(
    mode: int,
    target_power_kw: float,
    battery_capacity_kwh: float,
    *,
    dt_h: float,
) -> float:
    """SoC buffer [%-points] for forced charge/discharge, else 0; capacity ≤ 0 raises."""
    if mode not in (1, 3):  # MODE_ZWANGS_LADEN, MODE_ZWANGS_ENTLADEN
        return 0.0
    power = abs(float(target_power_kw))
    if power <= 0.0:
        return 0.0
    capacity = float(battery_capacity_kwh)
    if capacity <= 0.0:
        raise ValueError(
            f"set_ess_target_soc: battery capacity {capacity} kWh, buffer needs a capacity > 0"
        )
    slot_soc_change_pct = power * float(dt_h) / capacity * 100.0
    return TARGET_SOC_REPORT_STEP_PCT + TARGET_SOC_POWER_SHARE * slot_soc_change_pct


def ess_target_soc_percent(
    target_soc: float,
    *,
    mode: int,
    target_power_kw: float,
    battery_params: dict,
) -> float:
    """Target SoC [%, 0–100, one decimal] to send for ``set_ess_target_soc``; NaN raises."""
    from optimizer.slot_duration import DEFAULT_DT_H

    value = float(target_soc)
    if math.isnan(value):
        raise ValueError("set_ess_target_soc: target SoC is NaN")
    if mode in (1, 3) and abs(float(target_power_kw)) > 0.0:
        buffer = ess_target_soc_buffer_percent(
            mode,
            target_power_kw,
            float(battery_params["battery_capacity_kwh"]),
            dt_h=DEFAULT_DT_H,
        )
        if mode == 3:
            value = min(value, max(float(battery_params["min_soc"]), value - buffer))
        else:
            value = max(value, min(float(battery_params["max_soc"]), value + buffer))
    return round(min(100.0, max(0.0, value)), 1)


_OMIT_EXPORT_CAP = object()


def _battery_max_powers_kw(battery_params: dict) -> tuple[float, float]:
    shared = battery_params.get("max_power_kw")

    def _pick(key: str) -> float:
        value = battery_params.get(key)
        if value is None:
            value = shared
        if value is None:
            raise ValueError(
                f"ESS C1: battery {battery_params.get('id') or '?'!s} has no {key} "
                "and no max_power_kw — refusing to publish a power limit"
            )
        return float(value)

    return _pick("max_charge_power_kw"), _pick("max_discharge_power_kw")


def _ess_battery_params(battery_params: dict | None, source) -> dict:
    if battery_params is not None:
        return battery_params
    logger.info("ESS C1: Grenzen aus der Hauskonfiguration (keine Live-Limits übergeben)")
    return source.get_battery_params()


def ess_c1_kind_values(
    mode: int,
    target_power_kw: float,
    target_soc: float,
    battery_params: dict,
    *,
    automatik_discharge_cap_kw: float | None = None,
) -> tuple[tuple[str, float | None], ...]:
    """(kind, value) ESS setpoints [kW, + discharge; SoC %]; None = not forced; empty when read-only."""
    from house_config.battery_control import (
        BATTERY_CONTROL_LIMITS_ONLY,
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )

    control = control_from_battery_params(battery_params)
    if control == BATTERY_CONTROL_READ_ONLY:
        return ()

    max_charge, max_discharge = _battery_max_powers_kw(battery_params)
    if control == BATTERY_CONTROL_LIMITS_ONLY and mode in (1, 3):
        mode = 0
        target_power_kw = 0.0
    active_kw, charge_kw, discharge_kw, control_cmd = map_ess_setpoints(
        mode,
        target_power_kw,
        max_charge,
        max_discharge,
        automatik_discharge_cap_kw=automatik_discharge_cap_kw,
    )
    if control == BATTERY_CONTROL_LIMITS_ONLY:
        active_kw = None
    target_soc_pct = ess_target_soc_percent(
        target_soc,
        mode=mode,
        target_power_kw=target_power_kw,
        battery_params=battery_params,
    )
    return (
        ("set_ess_active_power", active_kw),
        ("set_ess_charge_power_limit", charge_kw),
        ("set_ess_discharge_power_limit", discharge_kw),
        ("set_ess_mode", float(control_cmd)),
        ("set_ess_target_soc", target_soc_pct),
    )


def _export_cap_marker_and_value(
    export_cap_kw: float | None | object,
) -> tuple[str, float] | None:
    from house_config.ehal_bindings import resolve_plant_binding
    from optimizer.export_power_limit import export_limit_setpoint_kw
    from optimizer.live_export_limit import (
        live_unconstrained_export_kw,
        load_house_doc,
    )

    export_marker = resolve_plant_binding(
        load_house_doc(), "set_grid_export_power_limit"
    )
    if not export_marker:
        return None
    cap = None if export_cap_kw is None else float(export_cap_kw)  # type: ignore[arg-type]
    value = float(
        export_limit_setpoint_kw(cap, unconstrained_kw=live_unconstrained_export_kw())
    )
    return str(export_marker), value


def _ess_c1_exchange_field(
    kind: str,
    cfg_name: str,
    io_to_field: dict[str, str],
    *,
    has_batteries: bool,
) -> str:
    from ehal.ess_fields import ess_field
    from integrations.ehal_debug_mapping import resolve_loxone_write_field
    from integrations.loxone_adapter import primary_ess_id_for_plant_read

    name = str(cfg_name or "").strip()
    if not name:
        return ""
    if has_batteries:
        bid = primary_ess_id_for_plant_read()
        return ess_field(bid, kind) if bid else ""
    field = str(io_to_field.get(name) or "").strip()
    if field:
        return field
    return str(resolve_loxone_write_field(name, io_to_field) or "").strip()
