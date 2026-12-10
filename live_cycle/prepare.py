"""Prepare phase of the cycle (P10): prepared matrix, consumer contexts, telemetry, batteries.

Module attributes are looked up at call time (``optimizer.prepare_optimization_matrix``,
``ehal_live.get_adapter``, ``cycle_recorder.record_*``): tests patch them there.
"""
from __future__ import annotations

import logging
from typing import Any

import config
import optimizer
from integrations import ehal_live
from live_cycle.context import ConsumerSetup, CycleInputs, PreparedPlan
from runtime_store import cycle_recorder

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")


def plan_device_min_soc(
    battery_params: dict | list[dict],
    active_reserves: list[dict],
    current_soc: float,
    telemetry: dict | None,
):
    """``set_ess_min_soc`` decision of this cycle and the battery params marked with it.

    Not in silent / shadow mode (``plan_cycle`` returns ``None`` there: nothing is written,
    the old reserve hold applies). A failure here is logged as an error and the cycle runs with
    the old reserve hold (Entladesperre / discharge cap) — the device keeps its last value.
    """
    from integrations.ehal_live_ess_min_soc import plan_cycle
    from optimizer.ess_min_soc import apply_device_min_soc

    try:
        cycle = plan_cycle(battery_params, active_reserves, current_soc, telemetry=telemetry)
    except Exception:
        logger.exception(
            "set_ess_min_soc: Entscheidung fehlgeschlagen — dieser Zyklus hält die Reserve "
            "per Entladesperre / Entladegrenze, das Gerät behält seinen letzten Wert."
        )
        return None, battery_params
    if cycle is None:
        return None, battery_params
    return cycle, apply_device_min_soc(battery_params, cycle.held_pct)


def prepare_plan_inputs(
    inputs: CycleInputs, consumers: ConsumerSetup, current_soc, recorder_token
) -> PreparedPlan:
    """P10: prepared matrix, consumer contexts, telemetry, batteries, reserves, grid caps."""
    live_consumers = consumers.live_consumers
    optimization_matrix, charging_contexts, targets = optimizer.prepare_optimization_matrix(
        inputs.optimization_matrix,
        consumers.targets,
        consumers=live_consumers,
    )
    filter_contexts, consumer_remaining, delivery_plausibility = _prepare_consumer_contexts(
        optimization_matrix,
        targets,
        charging_contexts,
        live_consumers,
        inputs.flex_kw_for_matrix,
    )
    _log_live_nominal_power(live_consumers)
    from optimizer.live_export_limit import resolve_live_export_context

    telemetry_for_export = _read_export_telemetry()
    battery_params = _effective_battery_params(telemetry_for_export)
    cycle_recorder.record_ess_limits(recorder_token, battery_params)
    reserves = _apply_reserves_and_standby(
        optimization_matrix,
        battery_params,
        telemetry_for_export,
        current_soc,
        inputs.soc_by_id,
        absent_active=bool(consumers.absent_status["effective"]),
        recorder_token=recorder_token,
    )
    battery_params, active_reserves, min_soc_cycle = reserves[:3]
    standby_packs, standby_plans, optimization_matrix = reserves[3:]
    export_ctx = resolve_live_export_context(
        matrix_row=optimization_matrix[0] if optimization_matrix else None,
        telemetry=telemetry_for_export,
    )
    cycle_recorder.record_export_limits(recorder_token, export_ctx)
    from optimizer.live_import_cap import resolve_live_import_caps

    import_ctx = resolve_live_import_caps(optimization_matrix)
    cycle_recorder.record_import_caps(recorder_token, import_ctx)
    return PreparedPlan(
        optimization_matrix=optimization_matrix,
        targets=targets,
        charging_contexts=charging_contexts,
        filter_contexts=filter_contexts,
        consumer_remaining=consumer_remaining,
        delivery_plausibility=delivery_plausibility,
        telemetry=telemetry_for_export,
        battery_params=battery_params,
        active_reserves=active_reserves,
        min_soc_cycle=min_soc_cycle,
        standby_packs=standby_packs,
        standby_plans=standby_plans,
        export_ctx=export_ctx,
        import_ctx=import_ctx,
    )


def _prepare_consumer_contexts(
    optimization_matrix: list,
    targets: dict,
    charging_contexts: dict,
    live_consumers: list,
    flex_kw_for_matrix: dict[str, float],
) -> tuple[Any, dict, dict]:
    """``(filter_contexts, consumer_remaining, delivery_plausibility)`` of the prepared matrix."""
    delivery_plausibility: dict = {}
    filter_contexts = optimizer.resolve_filter_contexts(optimization_matrix, live_consumers)
    consumer_remaining = optimizer.get_consumer_remaining_kwh(
        consumer_daily_targets_kwh=targets,
        optimization_matrix=optimization_matrix,
        charging_contexts=charging_contexts,
        filter_contexts=filter_contexts,
        live_flex_kw=flex_kw_for_matrix,
        trigger_snapshot=None,
        delivery_plausibility=delivery_plausibility,
    )
    return filter_contexts, consumer_remaining, delivery_plausibility


def _log_live_nominal_power(live_consumers: list) -> None:
    for consumer in live_consumers:
        lox = (consumer.get("charging_schedule") or {}).get("loxone") or {}
        if lox.get("get_evcs_nominal_current") or lox.get(
            "sens_evcs_nominal_current"
        ) or lox.get("nominal_power_kw_name"):
            marker = (
                lox.get("get_evcs_nominal_current")
                or lox.get("sens_evcs_nominal_current")
                or lox.get("nominal_power_kw_name")
            )
            logger.info(
                "Verbraucher %s: Nennleistung live = %.2f kW (Loxone: %s)",
                consumer["name"],
                consumer["nominal_power_kw"],
                marker,
            )


def _read_export_telemetry() -> dict | None:
    """Adapter telemetry enriched with the ESS live limits; failures are logged."""
    telemetry_for_export = None
    try:
        telemetry_for_export = ehal_live.get_adapter().read_telemetry()
    except Exception as exc:  # noqa: BLE001 — Live continues without inbound cap
        logger.warning("Export-Limit Telemetrie nicht lesbar: %s", exc)
    try:
        from integrations.ehal_live_ess_limits import (
            enrich_telemetry_with_ess_live_limits,
        )

        telemetry_for_export = enrich_telemetry_with_ess_live_limits(
            telemetry_for_export
        )
    except Exception as exc:  # noqa: BLE001 — limits stay HK when enrich fails
        logger.warning("ESS live-limit Telemetrie-Anreicherung fehlgeschlagen: %s", exc)
    return telemetry_for_export


def _effective_battery_params(telemetry_for_export: dict | None):
    """Battery params with the effective (HK ∩ live) ESS limits; a list for several ESS."""
    from settings.ess_limits_resolve import apply_effective_ess_limits

    get_battery_list = getattr(config, "get_battery_params_list", None)
    listed_batteries = get_battery_list() if callable(get_battery_list) else None
    if listed_batteries and len(listed_batteries) > 1:
        return [
            apply_effective_ess_limits(bat, telemetry=telemetry_for_export)
            for bat in listed_batteries
            if isinstance(bat, dict)
        ]
    return apply_effective_ess_limits(
        config.get_battery_params(), telemetry=telemetry_for_export
    )


def _apply_reserves_and_standby(
    optimization_matrix: list,
    battery_params,
    telemetry_for_export: dict | None,
    current_soc,
    current_soc_by_id: dict | None,
    *,
    absent_active: bool,
    recorder_token,
) -> tuple:
    """Reserves, device min SoC and standby packs of this cycle.

    ``(battery_params, active_reserves, min_soc_cycle, standby_packs, standby_plans,
    optimization_matrix)``; the matrix carries the standby load relief.
    """
    from optimizer.powerstation_live import (
        apply_reserves_to_battery_params,
        load_cycle_reserves,
        load_standby_packs,
    )
    from optimizer.powerstation_standby import (
        apply_standby_load_relief,
        plan_standby_horizon,
    )
    from optimizer.slot_duration import DEFAULT_DT_H

    active_reserves = load_cycle_reserves(
        telemetry_for_export, absent_active=absent_active
    )
    cycle_recorder.record_active_reserves(recorder_token, active_reserves)
    battery_params = apply_reserves_to_battery_params(battery_params, active_reserves)
    battery_params = ehal_live.filter_planning_batteries_with_soc(
        battery_params, current_soc_by_id
    )
    # Device minimum SoC (set_ess_min_soc): decided before the solve, so the plan knows
    # which floor the device holds (design ess-min-soc-reserve-hold).
    min_soc_cycle, battery_params = plan_device_min_soc(
        battery_params, active_reserves, float(current_soc), telemetry_for_export
    )
    standby_packs = load_standby_packs(telemetry=telemetry_for_export)
    standby_plans = plan_standby_horizon(
        optimization_matrix,
        standby_packs,
        current_soc_by_id=current_soc_by_id or None,
        dt_h=DEFAULT_DT_H,
    )
    if standby_plans:
        optimization_matrix = apply_standby_load_relief(
            optimization_matrix, standby_plans
        )
        logger.info(
            "standby_backup plans: %s",
            {
                ps: {
                    "slot0_source": (plan.get("source_select") or [None])[0],
                    "load_kw": plan.get("load_kw"),
                    "slot0_charge_kw": (plan.get("charge_kw") or [None])[0],
                }
                for ps, plan in standby_plans.items()
            },
        )
    return (
        battery_params,
        active_reserves,
        min_soc_cycle,
        standby_packs,
        standby_plans,
        optimization_matrix,
    )
