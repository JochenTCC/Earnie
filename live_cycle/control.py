"""Solve and control derivation of the cycle (P11, P14a).

Module attributes are looked up at call time (``optimizer.milp_optimizer`` and others):
tests and the EarlyStart runner patch them there.
"""
from __future__ import annotations

import logging

import optimizer
from live_cycle.context import (
    ConsumerSetup,
    ControlDecision,
    CycleInputs,
    PreparedPlan,
    SolveResult,
)
from live_cycle.solve_limits import current_limits
from optimizer.cbc_solver import begin_solve_log, take_solve_log
from optimizer.live_solve import live_solve_limits
from runtime_store import cycle_duration_stats
from runtime_store.cycle_timing import CycleTimer

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")


def solve_cycle(
    timing: CycleTimer,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    current_soc,
) -> SolveResult:
    """P11: MILP solve with its solve log; marks the plan ready for the lead estimate."""
    begin_solve_log()
    with timing.phase("milp_live"), live_solve_limits(current_limits()):
        mode, target_power, target_soc, consumer_powers, consumer_pv_follow, milp_plan, urgent_obs = optimizer.milp_optimizer(
            prepared.optimization_matrix,
            consumers.current_hour,
            current_soc,
            battery_params=prepared.battery_params,
            consumers=consumers.live_consumers,
            consumer_remaining_kwh=prepared.consumer_remaining,
            charging_contexts=prepared.charging_contexts,
            filter_contexts=prepared.filter_contexts,
            sunrise_soc_min_index=inputs.sunrise_soc_min_index,
            consumer_continue_on=optimizer.get_generic_flex_continue_on(
                prepared.charging_contexts, consumers.live_consumers
            ),
            hk_max_export_kw=prepared.export_ctx["hk_max_export_kw"],
            inbound_export_limit_kw=prepared.export_ctx["inbound_export_limit_kw"],
            current_soc_by_id=inputs.soc_by_id or None,
            import_caps=prepared.import_ctx["import_caps"],
            import_cap_observe=prepared.import_ctx["mode"] == "observe",
        )
    solve_log = take_solve_log()
    cycle_duration_stats.note_solves(solve_log)
    cycle_duration_stats.mark_ready()
    return SolveResult(
        mode=mode,
        target_power=target_power,
        target_soc=target_soc,
        consumer_powers=consumer_powers,
        consumer_pv_follow=consumer_pv_follow,
        milp_plan=milp_plan,
        urgent_obs=urgent_obs,
        solve_log=solve_log,
    )


def derive_control(
    solved: SolveResult, prepared: PreparedPlan, thermal_observability: list, current_soc
) -> ControlDecision:
    """P14a: control values from the plan (heat storage, battery plan, device floor, caps)."""
    milp_plan = solved.milp_plan
    optimization_matrix = prepared.optimization_matrix
    battery_params = prepared.battery_params
    plant_curtail_kw = float((milp_plan or {}).get("p_pv_curtail") or 0.0)
    heat_storage_targets, heat_forced_charge = _heat_storage_plan(
        milp_plan, thermal_observability, solved.consumer_powers
    )
    # Export cap travels only on set_grid_export_power_limit; set_ess_mode stays battery-only.
    export_cap = prepared.export_ctx["effective_export_cap_kw"]
    if isinstance(battery_params, list):
        from optimizer.milp_horizon import primary_battery_with_plant_power

        primary_battery = primary_battery_with_plant_power(battery_params)
    else:
        primary_battery = battery_params
    battery_plan_kw = _battery_plan_kw(solved, prepared, primary_battery)
    mode, target_power, target_soc = _apply_device_floor(solved, prepared, current_soc)
    automatik_discharge_cap = _automatik_discharge_cap(
        solved, prepared, primary_battery, current_soc, mode
    )
    return ControlDecision(
        mode=mode,
        target_power=target_power,
        target_soc=target_soc,
        plant_curtail_kw=plant_curtail_kw,
        heat_storage_targets=heat_storage_targets,
        heat_forced_charge=heat_forced_charge,
        room_offsets=dict((milp_plan or {}).get("room_offsets") or {}),
        export_cap=export_cap,
        primary_battery=primary_battery,
        battery_plan_kw=battery_plan_kw,
        automatik_discharge_cap=automatik_discharge_cap,
    )


def _heat_storage_plan(
    milp_plan, thermal_observability: list, consumer_powers: dict
) -> tuple[dict, frozenset]:
    """Store charge targets and forced charges of the plan; attached to the thermal state."""
    # HeatControl P3: store charge target per heat pump; none planned → 0 (no target).
    heat_storage_targets = dict((milp_plan or {}).get("heat_storage_targets") or {})
    # HeatControl P5: heat pumps in a forced charge now (SG-Ready state 4).
    heat_forced_charge = frozenset((milp_plan or {}).get("heat_forced_charge") or ())
    from optimizer.heat_storage_target import attach_targets_to_observability

    attach_targets_to_observability(
        thermal_observability,
        heat_storage_targets,
        consumer_powers,
        dict((milp_plan or {}).get("heat_storage_levels") or {}),
        building_levels=dict((milp_plan or {}).get("building_levels") or {}),
        room_offsets=dict((milp_plan or {}).get("room_offsets") or {}),
    )
    return heat_storage_targets, heat_forced_charge


def _battery_plan_kw(solved: SolveResult, prepared: PreparedPlan, primary_battery: dict):
    """Battery power of slot 0 from the plan's (unconverted) mode; advances the reserves."""
    from optimizer.powerstation_live import (
        advance_physical_reserves,
        advance_virtual_reserves_from_plan,
    )

    optimization_matrix = prepared.optimization_matrix
    battery_plan_kw = optimizer.battery_plan_kw_from_control(
        solved.mode,
        solved.target_power,
        optimization_matrix[0]["expected_p_pv"],
        optimization_matrix[0]["expected_p_act"],
        sum(solved.consumer_powers.values()),
        primary_battery["max_power_kw"],
    )
    # A second run in the same quarter hour books only the time since the first one.
    dt_h = optimizer.hours_to_book()
    advance_virtual_reserves_from_plan(
        battery_plan_kw=float(battery_plan_kw),
        dt_h=dt_h,
        reserves=prepared.active_reserves,
    )
    advance_physical_reserves(prepared.active_reserves, dt_h=dt_h)
    return battery_plan_kw


def _apply_device_floor(solved: SolveResult, prepared: PreparedPlan, current_soc) -> tuple:
    """``(mode, target_power, target_soc)`` to send: a hold at the device floor → Automatik."""
    from optimizer.ess_min_soc import hold_mode_with_device_floor
    from optimizer.slot_duration import DEFAULT_DT_H

    # A hold at the device's own minimum SoC goes out as Automatik: the inverter sleeps there.
    (mode, target_power, target_soc), hold_converted = hold_mode_with_device_floor(
        (solved.mode, solved.target_power, solved.target_soc),
        soc_reading=float(current_soc),
        battery_params=prepared.battery_params,
        matrix=prepared.optimization_matrix,
        dt_h=DEFAULT_DT_H,
    )
    if hold_converted:
        logger.info(
            "Entladesperre am Geräte-Min-SoC → Automatik (set_ess_min_soc hält die Reserve)"
        )
    return mode, target_power, target_soc


def _automatik_discharge_cap(
    solved: SolveResult, prepared: PreparedPlan, primary_battery: dict, current_soc, mode
) -> float | None:
    """Discharge limit of Automatik: virtual reserve floor and the import cap plan."""
    from optimizer.powerstation_reserve import reserve_floor_discharge_cap_kw
    from optimizer.slot_duration import DEFAULT_DT_H

    # Automatik must not drain the virtual reserve within the slot (refill ping-pong).
    automatik_discharge_cap = reserve_floor_discharge_cap_kw(
        prepared.battery_params,
        float(current_soc),
        dt_h=DEFAULT_DT_H,
        matrix=prepared.optimization_matrix,
    )
    if automatik_discharge_cap is not None and mode == 0:
        logger.info(
            "Automatik discharge limit capped at %.2f kW (virtual reserve floor)",
            automatik_discharge_cap,
        )
    # Import cap: Automatik follows the plan's partial discharge instead of the whole deficit.
    import_cap_discharge = optimizer.import_cap_discharge_cap_kw(
        solved.milp_plan or {},
        prepared.optimization_matrix[0],
        sum(solved.consumer_powers.values()),
        primary_battery,
    )
    if import_cap_discharge is not None and mode == 0:
        logger.info(
            "Automatik discharge limit capped at %.2f kW (import cap plan)",
            import_cap_discharge,
        )
        automatik_discharge_cap = (
            import_cap_discharge
            if automatik_discharge_cap is None
            else min(automatik_discharge_cap, import_cap_discharge)
        )
    return automatik_discharge_cap
