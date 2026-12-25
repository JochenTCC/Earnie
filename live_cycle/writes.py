"""Write phase of the cycle (P14b–P14g): powerstation and backend setpoints, measurement.

Module attributes are looked up at call time (``ehal_live.write_*``,
``powerstation_live.write_cycle_powerstation_setpoints`` imported inside the function):
tests and the EarlyStart runner patch them there.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import config
from data.live_pv_slot import note_export_cap
from integrations import ehal_live, ev_assignment_live
from integrations.loxone_comm_trace import serialize_write_records
from live_cycle.context import (
    ConsumerSetup,
    ControlDecision,
    LiveMeasurement,
    PowerstationSetpoints,
    PreparedPlan,
    SetpointWrites,
    SolveResult,
)
from settings.ehal_marker_resolve import marker_set_evcs_max_current
from settings.ev_power import ampere_to_kw, ev_nominal_power_conversion
from settings.flexible_consumers import runtime_consumer_id

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")

_LAST_POWERS_MAX_AGE = timedelta(minutes=30)
"""Two slots: older powers say nothing about what a consumer draws now."""


def write_powerstation_setpoints(prepared: PreparedPlan) -> PowerstationSetpoints:
    """P14b: reserve and standby charge setpoints, written every cycle (also in silent mode)."""
    from optimizer.powerstation_live import (
        cycle_powerstation_charge_kw,
        cycle_standby_source_selects,
        physical_charge_setpoints_kw,
        write_cycle_powerstation_setpoints,
    )
    from optimizer.powerstation_standby import live_source_and_charge

    reserve_charges = physical_charge_setpoints_kw(prepared.active_reserves)
    standby_sources, standby_charges = live_source_and_charge(prepared.standby_plans, slot=0)
    # Hard clamp to effective pack max (HK ∩ live) — never write above resolve.
    max_by_ps = {
        str(p["powerstation_id"]): float(p.get("max_charge_power_kw") or 0.0)
        for p in prepared.standby_packs
        if str(p.get("powerstation_id") or "").strip()
    }
    for ps_id, kw in standby_charges.items():
        cap = max_by_ps.get(str(ps_id))
        if cap is not None:
            standby_charges[ps_id] = min(max(0.0, float(kw)), max(0.0, cap))
    # Refresh all mapped PS set_* Merkers every cycle (idle → charge 0 / mode 0 / grid).
    phys_charge = cycle_powerstation_charge_kw(reserve_charges, standby_charges)
    standby_sources = cycle_standby_source_selects(standby_sources)
    if standby_sources:
        logger.info(
            "standby_backup source_select (0=grid/1=battery): %s", standby_sources
        )
    powerstation_writes = write_cycle_powerstation_setpoints(
        phys_charge, standby_sources
    )
    return PowerstationSetpoints(
        phys_charge=phys_charge, standby_sources=standby_sources, writes=powerstation_writes
    )


def dispatch_setpoints(
    control: ControlDecision,
    solved: SolveResult,
    prepared: PreparedPlan,
    powerstation_writes,
) -> SetpointWrites:
    """P14d: setpoints to the backend — none in silent mode, else network or Loxone."""
    from runtime_store.shadow.hooks import should_invoke_setpoint_writes

    if not should_invoke_setpoint_writes(silent=config.is_loxone_silent_mode()):
        _log_silent_setpoints()
        note_export_cap(None)
        return SetpointWrites(ehal_writes=None, loxone_writes=None)
    note_export_cap(control.export_cap)
    from integrations.ehal_live_release import RELEASE

    cycle_mark = datetime.now(timezone.utc).isoformat()
    with RELEASE.dispatching():
        if ehal_live.is_ehal_network_backend():
            writes = SetpointWrites(
                ehal_writes=_write_network_setpoints(control, solved, prepared),
                loxone_writes=None,
            )
        else:
            writes = SetpointWrites(
                ehal_writes=None,
                loxone_writes=_write_loxone_setpoints(
                    control, solved, prepared, powerstation_writes
                ),
            )
        _release_not_renewed(cycle_mark)
    return writes


def _release_not_renewed(cycle_mark: str) -> None:
    """Loxone / HA: release a battery this cycle no longer controls; OpenEMS withdraws itself."""
    from integrations.ehal_live_release import release_not_renewed
    from runtime_store.shadow.mode import is_shadow_mode

    if ehal_live.is_openems_backend() or is_shadow_mode():
        return
    try:
        release_not_renewed(cycle_mark)
    except Exception:  # noqa: BLE001 — logged; the setpoints of the cycle are out
        logger.exception("Nicht mehr geplante Batterie-Sollwerte konnten nicht freigegeben werden.")


def _log_silent_setpoints() -> None:
    if ehal_live.is_ehal_network_backend():
        logger.info(
            "Silent-Modus: Steuerwerte (EHAL ESS+EVCS) werden nicht gesendet."
        )
    else:
        logger.info(
            "Silent-Modus: Steuerwerte (Huawei-Modbus, flexible Verbraucher) "
            "werden nicht an Loxone gesendet."
        )


def _write_network_setpoints(
    control: ControlDecision, solved: SolveResult, prepared: PreparedPlan
) -> list[dict]:
    """HA / OpenEMS: ESS, EVCS (incl. unassigned wallboxes), inverter AC limits, HA flex."""
    min_soc_cycle = prepared.min_soc_cycle
    optimization_matrix = prepared.optimization_matrix
    milp_plan = solved.milp_plan
    backend = "HA" if ehal_live.is_ha_backend() else "OpenEMS"
    openems = ehal_live.get_openems_adapter() if ehal_live.is_openems_backend() else None
    cycle_mark = openems.mark_cycle_start() if openems is not None else 0
    logger.info("Sende EHAL ESS-Limits an %s...", backend)
    err_ess, ess_records = ehal_live.write_ess_setpoints_from_control(
        control.mode,
        control.target_power,
        export_cap_kw=control.export_cap,
        telemetry=prepared.telemetry,
        automatik_discharge_cap_kw=control.automatik_discharge_cap,
        target_soc=control.target_soc,
        min_soc_pct=min_soc_cycle.write_pct if min_soc_cycle else None,
    )
    if min_soc_cycle is not None:
        from integrations.ehal_live_ess_min_soc import finish_from_ha_records

        finish_from_ha_records(min_soc_cycle, ess_records)
    logger.info("Sende EHAL EVCS-Maxstrom an %s...", backend)
    err_evcs, evcs_records = ehal_live.write_evcs_max_current_from_consumers(
        solved.consumer_powers, prepared.charging_contexts, solved.consumer_pv_follow
    )
    err_unassigned, unassigned_records = ev_assignment_live.write_unassigned_wallboxes()
    err_evcs = err_evcs or err_unassigned
    evcs_records = list(evcs_records) + list(unassigned_records)
    logger.info("Sende EHAL WR-AC-Limits an %s...", backend)
    err_inv, inv_records = ehal_live.write_inv_ac_limits_from_plan(
        plant_curtail_kw=control.plant_curtail_kw,
        matrix_row=optimization_matrix[0] if optimization_matrix else None,
        milp_plan=milp_plan if isinstance(milp_plan, dict) else None,
    )
    if openems is not None:
        openems.withdraw_not_renewed(
            cycle_mark, keep_chargers=ev_assignment_live.testing_charger_ids()
        )
    flex_enable_records: list[dict] = []
    if ehal_live.is_ha_backend():
        # Heat pump / pool / generic enables; the EV current went out above.
        logger.info("Sende EHAL Flex-Freigaben an %s...", backend)
        flex_enable_records = ehal_live.write_flex_enables_for_ha(
            solved.consumer_powers,
            prepared.charging_contexts,
            solved.consumer_pv_follow,
            heat_storage_targets=control.heat_storage_targets,
            heat_forced_charge=control.heat_forced_charge,
            room_offsets=control.room_offsets,
        )
    if err_ess is None and err_evcs is None and err_inv is None:
        ehal_live.clear_write_error()
    return (
        list(ess_records)
        + list(evcs_records)
        + list(inv_records)
        + list(flex_enable_records)
    )


def _write_loxone_setpoints(
    control: ControlDecision,
    solved: SolveResult,
    prepared: PreparedPlan,
    powerstation_writes,
) -> list[dict]:
    """Loxone: Huawei Modbus, min SoC, flex consumers, inverter AC limits, wallboxes."""
    from settings.ess_limits_resolve import apply_effective_ess_limits

    min_soc_cycle = prepared.min_soc_cycle
    optimization_matrix = prepared.optimization_matrix
    milp_plan = solved.milp_plan
    logger.info("📤 Sende gemappte Huawei-Modbus-Werte an Loxone...")
    huawei_writes = ehal_live.write_huawei_modbus_states(
        control.mode,
        control.target_power,
        control.target_soc,
        export_cap_kw=control.export_cap,
        automatik_discharge_cap_kw=control.automatik_discharge_cap,
        # Same live limits the plan used (primary battery, before reserves).
        battery_params=apply_effective_ess_limits(
            config.get_battery_params(), telemetry=prepared.telemetry
        ),
    )
    if min_soc_cycle is not None:
        from integrations.ehal_live_ess_min_soc import publish_loxone

        min_soc_rows = publish_loxone(min_soc_cycle)
    else:
        min_soc_rows = []
    logger.info("📤 Sende flexible Verbraucher-Sollwerte an Loxone...")
    flex_writes = ehal_live.write_flexible_consumer_states(
        solved.consumer_powers,
        prepared.charging_contexts,
        solved.consumer_pv_follow,
        heat_storage_targets=control.heat_storage_targets,
        heat_forced_charge=control.heat_forced_charge,
        room_offsets=control.room_offsets,
    )
    logger.info("📤 Sende WR-AC-Limits an Loxone...")
    _err_inv, inv_rows = ehal_live.write_inv_ac_limits_from_plan(
        plant_curtail_kw=control.plant_curtail_kw,
        matrix_row=optimization_matrix[0] if optimization_matrix else None,
        milp_plan=milp_plan if isinstance(milp_plan, dict) else None,
    )
    _err_unassigned, unassigned_rows = ev_assignment_live.write_unassigned_wallboxes()
    return serialize_write_records(
        list(huawei_writes) + list(flex_writes) + list(powerstation_writes)
    ) + list(inv_rows) + list(unassigned_rows) + list(min_soc_rows)


def measure_live_flex(
    live_power: dict | None,
    consumers: ConsumerSetup,
    solved: SolveResult,
    prepared: PreparedPlan,
) -> LiveMeasurement:
    """P14f: house load and flexible loads as measured (re-reads live power when P5 had none).

    Measures every live consumer, also those absent mode keeps out of the
    optimization: their load belongs in their own cons_data column, not in baseload.
    """
    live_consumers = consumers.measured_consumers
    if live_power is None:
        live_power = ehal_live.read_live_power_kw()
    total_kw = live_power["house"] if live_power else None
    from optimizer.charging_context import matrix_slot_datetime

    if ehal_live.is_ehal_network_backend():
        measured_flex = ehal_live.fetch_network_flex_live_kw(live_consumers)
        flex_kw = {c["id"]: measured_flex.get(c["id"], 0.0) for c in live_consumers}
        flex_chart_kw = dict(flex_kw)
        live_flex_measured: set[str] = set(measured_flex)
        # An EV session is booked from the plan here: the measured power belongs to the quarter
        # hour that just ended, booking it as well would count one quarter hour too many.
        booking_kw = {
            c["id"]: 0.0 if c.get("type") == "ev" else flex_kw[c["id"]] for c in live_consumers
        }
    else:
        live_flex = ehal_live.resolve_flexible_consumers_live_power(
            fallbacks=_powers_before_this_cycle(),
            consumers=live_consumers,
            filter_contexts=prepared.filter_contexts,
            slot_datetime=matrix_slot_datetime(prepared.optimization_matrix, 0),
        )
        flex_kw = live_flex.kw
        flex_chart_kw = live_flex.chart_kw
        live_flex_measured = live_flex.measured_ids
        # The booking of an unmetered consumer is about the power it gets from now on.
        booking_kw = dict(flex_kw)
        for consumer in live_consumers:
            runtime_id = runtime_consumer_id(consumer)
            if runtime_id not in live_flex_measured:
                booking_kw[runtime_id] = float(
                    solved.consumer_powers.get(consumer["id"], 0.0) or 0.0
                )
    logger.info("cons_data Flex live (kW): %s", flex_kw)
    logger.info(
        "Chart-Ist Flex (kW): %s | gemessen: %s",
        flex_chart_kw,
        sorted(live_flex_measured),
    )
    return LiveMeasurement(
        live_power=live_power,
        total_kw=total_kw,
        flex_kw=flex_kw,
        flex_chart_kw=flex_chart_kw,
        measured_ids=live_flex_measured,
        booking_kw=booking_kw,
    )


def _powers_before_this_cycle() -> dict[str, float]:
    """Powers [kW] the last cycle sent: what an unmetered consumer drew until now.

    The house power was read at the start of the cycle, before the new setpoints. Empty when
    nothing was sent (silent mode) or the last cycle is older than two slots; the consumer's
    power then stays in the base load.
    """
    from runtime_store import optimization_history
    from runtime_store.planning_clock import planning_now

    if config.is_loxone_silent_mode():
        return {}
    try:
        rows = optimization_history.recent_history_rows(1)
    except OSError as exc:
        logger.warning("cons_data: Leistungen des letzten Laufs nicht lesbar: %s", exc)
        return {}
    if not rows:
        return {}
    age = planning_now(timezone.utc) - optimization_history.row_instant(rows[-1])
    if age > _LAST_POWERS_MAX_AGE:
        return {}
    powers = (rows[-1].get("_raw") or {}).get("consumer_powers_kw") or {}
    return {cid: float(kw) for cid, kw in powers.items()}


def sent_snapshot(
    control: ControlDecision,
    solved: SolveResult,
    prepared: PreparedPlan,
    live_consumers: list,
    powerstation: PowerstationSetpoints,
) -> tuple[dict, dict[str, float]]:
    """P14g: ``(loxone_sent, sent_flex_kw)`` — what the cycle sent, as Loxone values and kW."""
    from optimizer.powerstation_live import planned_powerstation_loxone_sent
    from settings.ess_limits_resolve import apply_effective_ess_limits

    loxone_sent = ehal_live.build_sent_loxone_snapshot(
        control.mode,
        control.target_power,
        control.target_soc,
        solved.consumer_powers,
        prepared.charging_contexts,
        solved.consumer_pv_follow,
        export_cap_kw=control.export_cap,
        automatik_discharge_cap_kw=control.automatik_discharge_cap,
        battery_params=apply_effective_ess_limits(
            config.get_battery_params(), telemetry=prepared.telemetry
        ),
    )
    loxone_sent.update(
        planned_powerstation_loxone_sent(powerstation.phys_charge, powerstation.standby_sources)
    )
    sent_flex_kw: dict[str, float] = {}
    for consumer in live_consumers:
        setpoint_name = marker_set_evcs_max_current(consumer)
        if not setpoint_name:
            continue
        amps = float(loxone_sent.get(setpoint_name, 0.0) or 0.0)
        voltage_v, phases = ev_nominal_power_conversion(consumer)
        sent_flex_kw[consumer["id"]] = round(
            ampere_to_kw(amps, voltage_v=voltage_v, phases=phases), 3
        )
    return loxone_sent, sent_flex_kw
