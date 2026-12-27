"""Batterie-Steuerung, SoC-Berechnung und Loxone-Modi."""
from __future__ import annotations

import config

MODE_AUTOMATIK = 0
MODE_ZWANGS_LADEN = 1
MODE_ENTLADESPERRE = 2
MODE_ZWANGS_ENTLADEN = 3
SOC_DELTA_THRESHOLD = 0.05
IDLE_DRAIN_KEY = "idle_drain_kw"


def clamp_power(value: float, max_power: float) -> float:
    return max(-max_power, min(value, max_power))


def power_threshold_kw(max_power_kw: float) -> float:
    """Mindestleistung (kW) aus relativem Schwellenwert und max. Batterieleistung."""
    return max_power_kw * config.get_threshold_power()


def standby_power_kw(battery_params: dict) -> float:
    """Dauerhafte AC-Standby-Leistung der Hausbatterie (kW)."""
    return max(0.0, float(battery_params.get("standby_power_kw") or 0.0))


def idle_drain_kw(battery_params: dict) -> float:
    """DC self-drain (kW) of the house battery."""
    value = float(battery_params.get(IDLE_DRAIN_KEY) or 0.0)
    if value < 0.0:
        raise ValueError(f"{IDLE_DRAIN_KEY} must be >= 0 (got {value!r}).")
    return value


def idle_drain_floor_soc(battery_params: dict) -> float:
    """SoC (%) down to which the idle drain applies."""
    from .ess_min_soc import DEVICE_MIN_SOC_KEY
    from .powerstation_reserve import VIRTUAL_RESERVE_BASE_MIN_SOC_KEY

    base = battery_params.get(VIRTUAL_RESERVE_BASE_MIN_SOC_KEY)
    floor = float(base) if base is not None else float(battery_params["min_soc"])
    device = battery_params.get(DEVICE_MIN_SOC_KEY)
    return max(floor, float(device)) if device is not None else floor


def sink_bounds_with_idle_drain(
    battery_params: dict, lower_kwh: list[float], *, start_kwh: float, dt_h: float
) -> list[float]:
    """Lower energy bounds (kWh, end of each slot) with the idle drain."""
    drain_kwh = idle_drain_kw(battery_params) * float(dt_h)
    capacity = float(battery_params.get("battery_capacity_kwh") or 0.0)
    lows = [float(v) for v in lower_kwh]
    if drain_kwh <= 0.0 or capacity <= 0.0:
        return lows
    floor_kwh = idle_drain_floor_soc(battery_params) / 100.0 * capacity
    out: list[float] = []
    prev_bound = float(start_kwh)
    path: float | None = float(start_kwh)
    for value in lows:
        if value <= floor_kwh + 1e-9:
            out.append(value)
            path = None
        elif path is None or value > prev_bound + 1e-9:
            out.append(value)
            path = value
        else:
            path -= drain_kwh
            out.append(max(floor_kwh, min(value, path)))
        prev_bound = value
    return out


def idle_drain_soc_pct(soc: float, battery_params: dict, *, dt_h: float) -> float:
    """SoC points the idle drain takes in one slot from ``soc`` (never below its floor)."""
    drain_kw = idle_drain_kw(battery_params)
    capacity = float(battery_params.get("battery_capacity_kwh") or 0.0)
    if drain_kw <= 0.0 or capacity <= 0.0:
        return 0.0
    room = float(soc) - idle_drain_floor_soc(battery_params)
    if room <= 0.0:
        return 0.0
    return min(drain_kw * dt_h / capacity * 100.0, room)


def certain_idle_drain_kwh(
    battery_params: dict,
    start_low_kwh: float | None,
    end_low_kwh: float | None,
    *,
    dt_h: float,
) -> float:
    """Idle drain (kWh) that is certain in a MILP slot; 0 otherwise."""
    drain_kw = idle_drain_kw(battery_params)
    capacity = float(battery_params.get("battery_capacity_kwh") or 0.0)
    if drain_kw <= 0.0 or capacity <= 0.0 or start_low_kwh is None or end_low_kwh is None:
        return 0.0
    floor_kwh = idle_drain_floor_soc(battery_params) / 100.0 * capacity
    if float(end_low_kwh) <= floor_kwh + 1e-9:
        return 0.0
    room = float(start_low_kwh) - floor_kwh
    if room <= 1e-9:
        return 0.0
    return min(drain_kw * float(dt_h), room)


def idle_drain_hold_kwh(battery_params: dict, hold_hours: float, *, held_soc: float) -> float:
    """Energy (kWh) the idle drain takes from a battery held at ``held_soc`` for ``hold_hours``."""
    from .ess_min_soc import DEVICE_MIN_SOC_KEY

    if hold_hours < 0.0:
        raise ValueError(f"hold_hours must be >= 0 (got {hold_hours!r}).")
    drain_kwh = idle_drain_kw(battery_params) * float(hold_hours)
    if DEVICE_MIN_SOC_KEY not in battery_params:
        return drain_kwh
    capacity = float(battery_params["battery_capacity_kwh"])
    room_kwh = max(0.0, float(held_soc) - idle_drain_floor_soc(battery_params)) / 100.0 * capacity
    return min(drain_kwh, room_kwh)


def effective_p_act(matrix_row: dict, battery_params: dict) -> float:
    """Grundlast inkl. Batterie-Standby (AC-Verbrauch)."""
    return float(matrix_row["expected_p_act"]) + standby_power_kw(battery_params)


def steuerbefehl_for_mode(mode: int, target_power_kw: float = 0.0) -> str:
    """Steuerbefehl-Text für Chart und Simulations-Tabelle."""
    if mode == MODE_ZWANGS_LADEN:
        return f"Zwangsladen ({target_power_kw} kW)"
    if mode == MODE_ENTLADESPERRE:
        return "Entladesperre aktiv"
    if mode == MODE_ZWANGS_ENTLADEN:
        return f"Zwangsentladen ({target_power_kw} kW)"
    return "Automatikbetrieb"


def battery_plan_kw_from_control(
    mode: int,
    target_power_kw: float,
    p_pv: float,
    p_con: float,
    total_flex_power: float,
    max_power_kw: float,
    *,
    automatik_discharge_cap_kw: float | None = None,
) -> float:
    """Batterieplan (kW) für run_state aus dem Steuermodus."""
    net_pv_surplus = p_pv - p_con - total_flex_power
    if mode == MODE_ZWANGS_LADEN:
        return round(clamp_power(target_power_kw, max_power_kw), 3)
    if mode == MODE_ZWANGS_ENTLADEN:
        return round(-clamp_power(target_power_kw, max_power_kw), 3)
    if mode == MODE_ENTLADESPERRE:
        if net_pv_surplus > power_threshold_kw(max_power_kw):
            return round(clamp_power(net_pv_surplus, max_power_kw), 3)
        return 0.0
    action = clamp_power(net_pv_surplus, max_power_kw)
    if automatik_discharge_cap_kw is not None:
        action = max(action, -max(0.0, float(automatik_discharge_cap_kw)))
    return round(action, 3)


def automatik_discharge_kw(net_pv_surplus: float, max_power_kw: float) -> float:
    """Entladeleistung (kW, positiv) im Automatikmodus."""
    if net_pv_surplus >= -power_threshold_kw(max_power_kw):
        return 0.0
    return round(min(-net_pv_surplus, max_power_kw), 3)


def apply_soc_change(
    old_soc: float,
    batt_action: float,
    battery_capacity_kwh: float,
    efficiency: float,
    min_soc_limit: float,
    max_soc_limit: float,
    *,
    dt_h: float,
    idle_drain_kw: float = 0.0,
    idle_drain_floor_soc: float | None = None,
) -> tuple[float, float]:
    """(SoC after one slot of ``batt_action``, power that fits); kW, charging positive."""
    if battery_capacity_kwh <= 0.0:
        return old_soc, 0.0
    if batt_action >= 0:
        energy_change = batt_action * efficiency * dt_h
    else:
        energy_change = batt_action / efficiency * dt_h
    soc_change = (energy_change / battery_capacity_kwh) * 100
    new_soc = old_soc + soc_change
    upper = max(max_soc_limit, old_soc)
    lower = min(min_soc_limit, old_soc)
    if new_soc > upper:
        new_soc = upper
        charged_kwh = ((upper - old_soc) / 100) * battery_capacity_kwh
        batt_action = charged_kwh / (efficiency * dt_h)
    elif new_soc < lower:
        new_soc = lower
        discharged_kwh = ((lower - old_soc) / 100) * battery_capacity_kwh
        batt_action = discharged_kwh * efficiency / dt_h
    if idle_drain_kw > 0.0:
        if idle_drain_floor_soc is None:
            raise ValueError("apply_soc_change: idle_drain_kw needs idle_drain_floor_soc.")
        room = new_soc - float(idle_drain_floor_soc)
        if room > 0.0:
            new_soc -= min(idle_drain_kw * dt_h / battery_capacity_kwh * 100.0, room)
    return new_soc, batt_action


def idle_drain_kwargs(battery_params: dict) -> dict[str, float | None]:
    """``apply_soc_change`` keywords of the idle drain of ``battery_params`` (empty without)."""
    drain_kw = idle_drain_kw(battery_params)
    if drain_kw <= 0.0:
        return {}
    return {
        "idle_drain_kw": drain_kw,
        "idle_drain_floor_soc": idle_drain_floor_soc(battery_params),
    }


def vendor_mode_step(
    sim_soc: float,
    net_pv_surplus_kw: float,
    battery_params: dict,
    *,
    dt_h: float,
) -> tuple[float, float]:
    """One slot in vendor mode: ``(soc_next, batt_kw)``, ``batt_kw`` positive while charging."""
    batt_action = clamp_power(net_pv_surplus_kw, battery_params["max_power_kw"])
    return apply_soc_change(
        sim_soc,
        batt_action,
        battery_params["battery_capacity_kwh"],
        battery_params["efficiency"],
        battery_params["min_soc"],
        battery_params["max_soc"],
        dt_h=dt_h,
        **idle_drain_kwargs(battery_params),
    )


def charge_kw_for_hourly_soc(
    current_soc: float,
    planned_soc: float,
    battery_capacity_kwh: float,
    efficiency: float,
    max_power_kw: float,
    min_soc: float,
    max_soc: float,
    *,
    dt_h: float,
) -> float:
    """Ladeleistung (kW) für geplanten SoC nach einem Slot der Länge ``dt_h``."""
    if battery_capacity_kwh <= 0.0:
        return 0.0
    planned = max(min_soc, min(max_soc, planned_soc))
    delta_soc = planned - current_soc
    if delta_soc <= SOC_DELTA_THRESHOLD:
        return 0.0
    energy_kwh = (delta_soc / 100.0) * battery_capacity_kwh
    return round(clamp_power(energy_kwh / (efficiency * dt_h), max_power_kw), 3)


def discharge_kw_for_hourly_soc(
    current_soc: float,
    planned_soc: float,
    battery_capacity_kwh: float,
    efficiency: float,
    max_power_kw: float,
    min_soc: float,
    max_soc: float,
    *,
    dt_h: float,
) -> float:
    """Entladeleistung (kW, positiv) für geplanten SoC nach einem Slot der Länge ``dt_h``."""
    if battery_capacity_kwh <= 0.0:
        return 0.0
    planned = max(min_soc, min(max_soc, planned_soc))
    delta_soc = current_soc - planned
    if delta_soc <= SOC_DELTA_THRESHOLD:
        return 0.0
    energy_kwh = (delta_soc / 100.0) * battery_capacity_kwh
    return round(clamp_power(energy_kwh * efficiency / dt_h, max_power_kw), 3)


def planned_soc_percent_from_energy(
    e_batt_kwh: float,
    battery_capacity_kwh: float,
    min_soc: float,
    max_soc: float,
) -> float:
    """SoC (%) aus MILP-Energiezustand, geclampt auf Batteriegrenzen."""
    if battery_capacity_kwh <= 0.0:
        return round(float(min_soc), 1)
    return round(
        max(min_soc, min(max_soc, (e_batt_kwh / battery_capacity_kwh) * 100.0)),
        1,
    )


def _milp_full_control_setpoint(
    *,
    opt_charge: float,
    opt_discharge: float,
    opt_grid_buy: float,
    opt_grid_sell: float,
    net_pv_surplus: float,
    current_soc: float,
    planned_soc: float,
    battery_capacity: float,
    efficiency: float,
    max_power: float,
    min_soc: float,
    max_soc: float,
    dt_h: float,
    threshold: float,
    drain_soc_pct: float = 0.0,
) -> tuple[int, float, float]:
    soc_floor = min(min_soc, current_soc)
    soc_ceiling = max(max_soc, current_soc) + drain_soc_pct
    if opt_charge > threshold and opt_grid_buy > threshold:
        target_soc = round(max(current_soc, planned_soc), 1)
        target_power = charge_kw_for_hourly_soc(
            current_soc,
            round(max(current_soc, planned_soc + drain_soc_pct), 1),
            battery_capacity,
            efficiency,
            max_power,
            soc_floor,
            soc_ceiling,
            dt_h=dt_h,
        )
        return MODE_ZWANGS_LADEN, target_power, target_soc

    if opt_discharge > threshold:
        candidate_soc = round(min(current_soc, planned_soc), 1)
        candidate_power = discharge_kw_for_hourly_soc(
            current_soc,
            round(min(current_soc, planned_soc + drain_soc_pct), 1),
            battery_capacity,
            efficiency,
            max_power,
            soc_floor,
            soc_ceiling,
            dt_h=dt_h,
        )
        automatik_power = automatik_discharge_kw(net_pv_surplus, max_power)
        if candidate_power > automatik_power + threshold and opt_grid_sell > threshold:
            return MODE_ZWANGS_ENTLADEN, candidate_power, candidate_soc

    if (
        net_pv_surplus < -threshold
        and opt_discharge < threshold
        and current_soc > (min_soc + 2.0)
    ):
        return MODE_ENTLADESPERRE, 0.0, round(current_soc, 1)

    return MODE_AUTOMATIK, 0.0, 99.0


def derive_control_from_milp_plan(
    milp_plan: dict[str, float],
    matrix_row: dict,
    total_flex_power: float,
    current_soc: float,
    planned_soc: float,
    battery_params: dict,
    *,
    dt_h: float,
) -> tuple[int, float, float]:
    """Leitet Loxone-Modus/Leistung aus MILP-Planwerten einer Stunde ab."""
    from house_config.battery_control import (
        BATTERY_CONTROL_FULL,
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )
    from .slot_duration import validate_dt_h

    dt_h = validate_dt_h(dt_h)
    min_soc = battery_params["min_soc"]
    max_soc = battery_params["max_soc"]
    max_power = battery_params["max_power_kw"]
    battery_capacity = battery_params["battery_capacity_kwh"]
    efficiency = battery_params["efficiency"]
    control = control_from_battery_params(battery_params)

    if battery_capacity <= 0.0 or control == BATTERY_CONTROL_READ_ONLY:
        return MODE_AUTOMATIK, 0.0, round(float(current_soc), 1)

    from house_config.inverter import AC_GRID_TIED

    ac_connection = str(
        battery_params.get("ac_connection") or AC_GRID_TIED
    ).strip().lower()
    ess_plan = _ess_plan_for_battery(milp_plan, battery_params)

    net_pv_surplus = (
        matrix_row["expected_p_pv"]
        - effective_p_act(matrix_row, battery_params)
        - total_flex_power
    )
    threshold = power_threshold_kw(max_power)
    mode, target_power, target_soc = MODE_AUTOMATIK, 0.0, 99.0
    if control == BATTERY_CONTROL_FULL:
        mode, target_power, target_soc = _milp_full_control_setpoint(
            opt_charge=float(ess_plan.get("p_charge") or 0.0),
            opt_discharge=float(ess_plan.get("p_discharge") or 0.0),
            opt_grid_buy=float(milp_plan.get("p_grid_buy") or 0.0),
            opt_grid_sell=float(milp_plan.get("p_grid_sell") or 0.0),
            net_pv_surplus=net_pv_surplus,
            current_soc=current_soc,
            planned_soc=planned_soc,
            battery_capacity=battery_capacity,
            efficiency=efficiency,
            max_power=max_power,
            min_soc=min_soc,
            max_soc=max_soc,
            dt_h=dt_h,
            threshold=threshold,
            drain_soc_pct=idle_drain_soc_pct(current_soc, battery_params, dt_h=dt_h),
        )
    elif (
        net_pv_surplus < -threshold
        and float(ess_plan.get("p_discharge") or 0.0) < threshold
        and current_soc > (min_soc + 2.0)
    ):
        mode, target_power, target_soc = (
            MODE_ENTLADESPERRE,
            0.0,
            round(current_soc, 1),
        )

    if mode == MODE_ZWANGS_LADEN:
        target_power = _charge_within_import_cap(
            target_power, milp_plan, ess_plan, -net_pv_surplus
        )
    return _apply_control_overrides(
        control, ac_connection, (mode, target_power, target_soc), current_soc
    )


def _planned_import_kw(milp_plan: dict) -> float | None:
    limit = milp_plan.get("import_cap_limit_kw")
    if limit is None:
        return None
    return float(limit) + max(0.0, float(milp_plan.get("import_cap_slack_kw") or 0.0))


def _charge_within_import_cap(
    target_power: float, milp_plan: dict, ess_plan: dict, deficit_kw: float
) -> float:
    allowed = _planned_import_kw(milp_plan)
    if allowed is None:
        return target_power
    headroom = allowed - deficit_kw
    planned = max(0.0, float(ess_plan.get("p_charge") or 0.0))
    return round(min(target_power, max(planned, headroom)), 3)


def import_cap_discharge_cap_kw(
    milp_plan: dict,
    matrix_row: dict,
    total_flex_power: float,
    battery_params: dict,
) -> float | None:
    """Discharge limit (kW) for Automatik in a slot with an import limit."""
    allowed = _planned_import_kw(milp_plan)
    if allowed is None:
        return None
    ess_plan = _ess_plan_for_battery(milp_plan, battery_params)
    planned = max(0.0, float(ess_plan.get("p_discharge") or 0.0))
    deficit = (
        effective_p_act(matrix_row, battery_params)
        + total_flex_power
        - float(matrix_row["expected_p_pv"])
    )
    return round(max(planned, deficit - allowed), 3)


def _apply_control_overrides(
    control: str,
    ac_connection: str,
    setpoint: tuple[int, float, float],
    current_soc: float,
) -> tuple[int, float, float]:
    from house_config.battery_control import BATTERY_CONTROL_LIMITS_ONLY
    from house_config.inverter import allows_automatik

    mode, target_power, target_soc = setpoint
    if control == BATTERY_CONTROL_LIMITS_ONLY and mode in (
        MODE_ZWANGS_LADEN,
        MODE_ZWANGS_ENTLADEN,
    ):
        mode, target_power, target_soc = (
            MODE_AUTOMATIK,
            0.0,
            round(float(current_soc), 1),
        )

    if not allows_automatik(ac_connection) and mode == MODE_AUTOMATIK:
        mode, target_power, target_soc = (
            MODE_ENTLADESPERRE,
            0.0,
            round(float(current_soc), 1),
        )

    return mode, target_power, target_soc


def _ess_plan_for_battery(
    milp_plan: dict[str, float], battery_params: dict
) -> dict[str, float]:
    if isinstance(milp_plan.get("ess"), dict):
        ess_id = str(battery_params.get("id") or "").strip()
        if ess_id and ess_id in milp_plan["ess"]:
            return {**milp_plan, **milp_plan["ess"][ess_id]}
    return milp_plan


def _derive_control_from_milp(
    model,
    matrix: list,
    milp_plan: dict[str, float],
    consumer_powers: dict[str, float],
    total_flex_power: float,
    current_soc: float,
    battery_params: dict,
    hour_index: int = 0,
) -> tuple[int, float, float]:
    min_soc = battery_params["min_soc"]
    max_soc = battery_params["max_soc"]
    battery_capacity = battery_params["battery_capacity_kwh"]
    e_val = model.e_batt[hour_index].varValue
    planned_soc = planned_soc_percent_from_energy(
        float(e_val) if e_val is not None else 0.0,
        battery_capacity,
        min(min_soc, current_soc),
        max(max_soc, current_soc),
    )
    return derive_control_from_milp_plan(
        milp_plan,
        matrix[hour_index],
        total_flex_power,
        current_soc,
        planned_soc,
        battery_params,
        dt_h=float(model.dt_h),
    )
