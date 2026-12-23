"""Savings forecast and persistence of the cycle (P15, P16).

Run state, history, display snapshot, savings ledger, cap report and the recorder line.
Module attributes are looked up at call time (``run_state.save_run_state`` and others):
tests and the EarlyStart runner patch them there.
"""
from __future__ import annotations

import logging

import config
import optimizer
from data import cons_data_store, live_consumption
from data.feed_in_prices import k_push_act_for_matrix_row
from integrations import ev_assignment_live
from live_cycle.context import (
    ConsumerSetup,
    ControlDecision,
    CycleInputs,
    CycleOutputs,
    CycleRun,
    LiveMeasurement,
    PreparedPlan,
    SavingsForecast,
    SetpointWrites,
    SolveResult,
)
from optimizer import schedule as optimization_schedule
from optimizer.milp import HEAT_STORE_PLANNED_KEY, HORIZON_SCHEDULE_KEY
from optimizer.sim_baseline import plan_battery_limits
from runtime_store import (
    cycle_recorder,
    live_optimization_debug,
    optimization_history,
    power_interval_sampler,
    run_state,
    savings_ledger_daemon,
)
from runtime_store.cycle_timing import CycleTimer
from runtime_store.live_display_loader import serialize_planning_window

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")


def _save_no_plan_snapshot(
    run_payload: dict,
    current_soc: float,
    optimization_matrix: list,
    planning_window,
    *,
    reason: str = live_optimization_debug.NO_PLAN_AUTOMATIK,
) -> None:
    """Chart 1 of a cycle without a chart plan: replace the last plan by "kein Plan".

    ``reason``: ``NO_PLAN_AUTOMATIK`` (no optimal solve) or ``NO_PLAN_FORECAST_FAILED``
    (plan sent, but its chart / forecast simulation failed).
    """
    try:
        live_optimization_debug.save_debug_snapshot(
            live_optimization_debug.build_no_plan_payload(
                reason=reason,
                initial_soc=float(current_soc),
                main_state=run_payload,
                quarter_hour_slot=optimization_schedule.quarter_hour_slot_key(),
                planning_matrix=optimization_matrix,
                planning_window=serialize_planning_window(planning_window),
            )
        )
        logger.info(
            "live_optimization_debug: Anzeige-Snapshot gespeichert (%s).",
            live_optimization_debug.NO_PLAN_FORECAST_FAILED_LABEL
            if reason == live_optimization_debug.NO_PLAN_FORECAST_FAILED
            else live_optimization_debug.NO_PLAN_LABEL,
        )
    except Exception as exc:  # noqa: BLE001 — the cycle has already written its setpoints
        logger.warning(
            "live_optimization_debug: Snapshot konnte nicht gespeichert werden: %s", exc
        )


def save_import_cap_report(report: dict | None) -> None:
    """Latest plan's cap report for the Monitor page; a failure is logged, never fatal."""
    from runtime_store import import_cap_report_store

    try:
        import_cap_report_store.save_plan_report(report)
    except Exception as exc:  # noqa: BLE001 — the cycle has already written its setpoints
        logger.warning("import_cap_report: plan report not saved: %s", exc)
        return
    observe = bool(report) and report.get("mode") == "observe"
    if observe and report.get("observe"):
        block = report["observe"]
        if block["delta_import_kw"] is not None and abs(block["delta_import_kw"]) > 0.01:
            logger.info(
                "Bezugsgrenze (Beobachtung): mit Grenze würde Earnie ab %s %.2f kW statt %.2f kW "
                "beziehen (Mehrkosten Energie im Plan %.2f €).",
                block["slot"],
                block["shadow"]["import_kw"],
                block["executed"]["import_kw"],
                block["energy_cost_extra_eur"],
            )
    if report and report.get("slots"):
        first = report["slots"][0]
        logger.warning(
            "Bezugsgrenze%s: Plan hält %d Viertelstunde(n) nicht, erste %s %.2f kW über %.2f kW (Ursache %s).",
            " (Beobachtung)" if observe else "",
            len(report["slots"]),
            first["slot"],
            first["over_kw"],
            first["limit_kw"],
            first["cause"],
        )


def forecast_savings(
    timing: CycleTimer,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    solved: SolveResult,
    current_soc,
    closed_interval: dict | None,
) -> SavingsForecast:
    """P15: savings of the sent plan against the baselines (no own solve)."""
    milp_plan = solved.milp_plan
    savings_snapshot = None
    savings_info = None
    # Chart 1 and the forecast show the plan that was sent (no own solve). The Automatik
    # fallback without an optimal solve has none: no chart plan, no forecast, no other solve.
    horizon_schedule = (
        milp_plan.get(HORIZON_SCHEDULE_KEY) if isinstance(milp_plan, dict) else None
    )
    with timing.phase("savings"):
        if horizon_schedule is None:
            logger.warning(
                "Chart 1 / Ersparnis-Prognose: %s — kein Ersatz-Solve.",
                live_optimization_debug.NO_PLAN_LABEL,
            )
        else:
            try:
                savings_info = optimizer.calculate_optimization_savings(
                    prepared.optimization_matrix,
                    float(current_soc),
                    consumer_daily_targets_kwh=prepared.targets,
                    sunrise_soc_min_index=inputs.sunrise_soc_min_index,
                    filter_contexts=prepared.filter_contexts,
                    consumers=consumers.live_consumers,
                    current_soc_by_id=inputs.soc_by_id or None,
                    baseline_initial_soc=savings_ledger_daemon.planning_shadow_soc(
                        closed_interval
                    ),
                    horizon_schedule=horizon_schedule,
                    horizon_targets_kwh=prepared.consumer_remaining,
                    charging_contexts=prepared.charging_contexts,
                    # The plan's batteries: live power limits bind the baselines too (not the reserve).
                    battery_params=prepared.battery_params,
                    # Heat pumps, pools, rods: BL Ziel delivers the plan's energy in the plan's window.
                    plan_energy_ids=milp_plan.get(HEAT_STORE_PLANNED_KEY, ()),
                )
                savings_snapshot = optimizer.build_savings_snapshot(savings_info)
                logger.info(
                    "Prognostizierte Ersparnis (%d h): %.3f € vs BL Ziel "
                    "(%.3f € optimiert / %.3f € BL Ziel)",
                    len(prepared.optimization_matrix),
                    savings_snapshot["savings_matched_euro"],
                    savings_snapshot["optimized_cost_euro"],
                    savings_snapshot["matched_baseline_cost_euro"],
                )
            except Exception as exc:
                logger.warning("Einsparungs-Prognose konnte nicht berechnet werden: %s", exc)
    return SavingsForecast(
        horizon_schedule=horizon_schedule,
        savings_info=savings_info,
        savings_snapshot=savings_snapshot,
    )


def persist_cycle(
    run: CycleRun,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    solved: SolveResult,
    control: ControlDecision,
    writes: SetpointWrites,
    measured: LiveMeasurement,
    savings: SavingsForecast,
    outputs: CycleOutputs,
) -> None:
    """P16: cons_data, run state, display snapshot, history, ledger, cap report, recorder."""
    if not run.out_of_band:
        _record_cons_data(measured, outputs.pv_delta)
    consumption_snapshot = _consumption_snapshot(measured)
    _save_cycle_outputs(
        run,
        inputs,
        consumers,
        prepared,
        solved,
        control,
        writes,
        measured,
        savings,
        outputs,
        consumption_snapshot,
    )
    milp_plan = solved.milp_plan
    cap_report = milp_plan.get("import_cap_report") if isinstance(milp_plan, dict) else None
    save_import_cap_report(cap_report)
    _finish_recording(run, prepared, solved, control, outputs.recorder_token, cap_report)


def _record_cons_data(measured: LiveMeasurement, pv_delta: float) -> None:
    """Measured loads into cons_data (regular runs only); a failure is logged."""
    try:
        written = cons_data_store.record_and_maybe_flush(
            total_kw=measured.total_kw,
            pv_kwh_interval=pv_delta,
            flex_kw=measured.flex_kw,
        )
        if written:
            logger.info(
                "cons_data: %s Stunde(n) in cons_data.csv geschrieben.", written
            )
    except Exception as e:
        logger.warning(
            "cons_data: Messwerte konnten nicht gespeichert werden: %s", e
        )


def _consumption_snapshot(measured: LiveMeasurement) -> dict | None:
    """Consumption snapshot for the production log; ``None`` without (or with dead) telemetry."""
    consumption_snapshot = None
    if measured.live_power:
        consumption_snapshot = live_consumption.build_consumption_snapshot(
            measured.live_power, measured.flex_chart_kw
        )
        if live_consumption.is_dead_telemetry_snapshot(consumption_snapshot):
            logger.warning(
                "Live-Telemetrie liefert Nullwerte (PV/Haus/Netz/Batterie) — "
                "consumption_snapshot wird nicht ins Produktiv-Log geschrieben."
            )
            consumption_snapshot = None
    return consumption_snapshot


def _save_cycle_outputs(
    run: CycleRun,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    solved: SolveResult,
    control: ControlDecision,
    writes: SetpointWrites,
    measured: LiveMeasurement,
    savings: SavingsForecast,
    outputs: CycleOutputs,
    consumption_snapshot: dict | None,
) -> None:
    """Run payload, decision sample, run state, display snapshot, history and ledger.

    One ``try``: a failure skips everything after it (e.g. no ``k_act`` in row 0).
    """
    try:
        run_payload = _run_payload(
            run,
            inputs,
            consumers,
            prepared,
            solved,
            control,
            writes,
            measured,
            savings,
            outputs,
            consumption_snapshot,
        )
        if consumption_snapshot is not None:
            power_interval_sampler.note_decision_sample(
                consumption_snapshot,
                soc_percent=float(outputs.current_soc),
                soc_percent_by_ess=inputs.soc_by_id or None,
            )
        # A failed save must not skip the display snapshot below: without it Chart 1
        # would keep the previous cycle's plan as the current one.
        _save_run_state(run_payload)
        _save_display_snapshot(
            run_payload,
            savings,
            outputs.current_soc,
            prepared.optimization_matrix,
            inputs.planning_window,
        )
        try:
            optimization_history.append_production_run(run_payload)
        except OSError as exc:
            logger.warning("optimization_history: Anhängen fehlgeschlagen: %s", exc)
        # Savings ledger (Ledger P5): books the slot closed by this cycle; never raises.
        savings_ledger_daemon.on_cycle(outputs.closed_interval, run_payload)
    except Exception as e:
        logger.warning("Durchlauf konnte nicht vollständig gespeichert werden: %s", e)


def _run_payload(
    run: CycleRun,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    solved: SolveResult,
    control: ControlDecision,
    writes: SetpointWrites,
    measured: LiveMeasurement,
    savings: SavingsForecast,
    outputs: CycleOutputs,
    consumption_snapshot: dict | None,
) -> dict:
    """Production log entry of this cycle (run state, history, display snapshot, ledger)."""
    current_market_item = prepared.optimization_matrix[0]
    if "k_act" not in current_market_item:
        raise KeyError(
            "optimization_matrix[0] fehlt 'k_act' (Bezugspreis Cent/kWh) "
            "für market_price_cent im Produktiv-Log."
        )
    market_price_cent = round(float(current_market_item["k_act"]), 4)
    epex_price_cent = round(float(current_market_item["price_buy"]), 4)
    from integrations.ehal_write import load_published_records
    from optimizer.powerstation_soc_chart import load_virtual_soc_by_id

    soc_percent_by_ess = {
        str(ess_id): round(float(soc), 2)
        for ess_id, soc in (inputs.soc_by_id or {}).items()
    }
    soc_percent_by_ess.update(load_virtual_soc_by_id())
    shadow_battery_limits = _shadow_battery_limits(prepared.battery_params)
    run_payload = {
        "source": "main.py",
        "success": True,
        "run_trigger": run.run_trigger,
        "silent_mode": config.is_silent_mode(),
        "optimization_interval_sec": optimization_schedule.optimization_interval_seconds(),
        "event_trigger_snapshot": {},
        "loxone_sent": outputs.loxone_sent,
        "loxone_writes": writes.loxone_writes,
        "ehal_writes": writes.ehal_writes,
        "ehal_published": load_published_records(),
        "soc_percent": round(float(outputs.current_soc), 2),
        "soc_percent_by_ess": soc_percent_by_ess,
        "reported_soc_percent": round(float(inputs.reported_soc), 2),
        "pv_delta_kwh": round(float(outputs.pv_delta), 4),
        "market_price_cent": market_price_cent,
        "epex_price_cent": epex_price_cent,
        "k_push_act": round(
            k_push_act_for_matrix_row(
                current_market_item,
                config.get_push_price_cent(),
            ),
            4,
        ),
        "forecast_pv_kw": round(inputs.pv_forecast_kw_for_log, 3),
        "pv_forecast_sources": inputs.pv_forecast_sources,
        "pv_forecast_primary": inputs.pv_forecast_primary,
        **({"pv_snow": inputs.pv_snow_log} if inputs.pv_snow_log else {}),
        **_run_payload_plan(
            consumers, prepared, solved, control, measured, savings, outputs, consumption_snapshot
        ),
    }
    if shadow_battery_limits is not None:
        run_payload["shadow_battery_limits"] = shadow_battery_limits
    echo = _ess_limit_echo(control, prepared, writes)
    if echo:
        run_payload["ess_limit_echo"] = echo
    return run_payload


def _ess_limit_echo(
    control: ControlDecision, prepared: PreparedPlan, writes: SetpointWrites
) -> list[str]:
    """Directions whose live battery limit is Earnie's own setpoint; a failed check is logged."""
    from live_cycle import ess_limit_echo

    sent = writes.ehal_writes is not None or writes.loxone_writes is not None
    try:
        return ess_limit_echo.note_cycle(control, prepared.telemetry, setpoints_sent=sent)
    except (TypeError, ValueError) as exc:
        logger.warning("Prüfung auf zurückgelesene Batteriegrenzen nicht möglich: %s", exc)
        return []


def _shadow_battery_limits(battery_params) -> dict | None:
    """Savings ledger v4: the plan battery's limits for the shadow plant; ``None`` without one.

    Without a plant battery (house batteries with different control modes) the entry carries
    no limits; the cycle is still saved and logged.
    """
    shadow_battery_limits = None
    try:
        shadow_battery_limits = plan_battery_limits(battery_params)
    except ValueError as exc:
        logger.warning(
            "run_state: shadow_battery_limits nicht berechenbar, Eintrag ohne Limits: %s",
            exc,
        )
    return shadow_battery_limits


def _run_payload_plan(
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    solved: SolveResult,
    control: ControlDecision,
    measured: LiveMeasurement,
    savings: SavingsForecast,
    outputs: CycleOutputs,
    consumption_snapshot: dict | None,
) -> dict:
    """Plan, consumer and measurement part of the run payload (after the price / PV part)."""
    return {
        "forecast_consumption_kw": round(
            float(prepared.optimization_matrix[0]["expected_p_act"]), 3
        ),
        "mode": int(control.mode),
        "target_power_kw": round(float(control.target_power), 3),
        "target_soc_percent": round(float(control.target_soc), 1),
        "battery_plan_kw": control.battery_plan_kw,
        "consumer_powers_kw": {
            k: round(float(v), 3) for k, v in solved.consumer_powers.items()
        },
        "consumer_remaining_kwh": {
            k: round(float(v), 3) for k, v in prepared.consumer_remaining.items()
        },
        "charging_contexts": optimizer.serialize_charging_contexts(
            prepared.charging_contexts
        ),
        "filter_contexts": optimizer.serialize_filter_contexts(prepared.filter_contexts),
        "ev_assignments": ev_assignment_live.snapshot(),
        "urgent_rule_observability": solved.urgent_obs,
        "consumer_pv_follow": {
            k: int(v) for k, v in solved.consumer_pv_follow.items()
        },
        "flex_live_kw": measured.flex_chart_kw,
        "flex_measured_ids": sorted(measured.measured_ids),
        "delivery_compliance": outputs.delivery_compliance,
        "delivery_plausibility": prepared.delivery_plausibility,
        "thermal_observability": consumers.thermal_observability,
        "savings_snapshot": savings.savings_snapshot,
        "consumption_snapshot": consumption_snapshot,
        "closed_interval": outputs.closed_interval,
        "current_hour": int(consumers.current_hour),
    }


def _save_run_state(run_payload: dict) -> None:
    """Run state file; a failure is logged. A saved successful run counts for the usage ping."""
    run_state_saved = False
    try:
        run_state.save_run_state(run_payload)
        run_state_saved = True
        logger.info("run_state: Durchlauf in optimizer_run_state.json gespeichert.")
    except Exception as exc:
        logger.warning("run_state: Zustand konnte nicht gespeichert werden: %s", exc)
    if run_state_saved and run_payload.get("success"):
        from runtime_store.usage_ping import note_live_cycle_success

        note_live_cycle_success()


def _known_cloud_cover() -> dict[str, float]:
    """Cloud cover for the sky in the Cockpit; a failure must not cost the plan its snapshot."""
    from datetime import datetime, timezone

    from data.outdoor_forecast import known_cloud_cover_pct

    try:
        return known_cloud_cover_pct(datetime.now(timezone.utc))
    except Exception as exc:
        logger.warning("Bewölkung für das Cockpit nicht lesbar: %s", exc)
        return {}


def _save_display_snapshot(
    run_payload: dict,
    savings: SavingsForecast,
    current_soc,
    optimization_matrix: list,
    planning_window,
) -> None:
    """Chart 1 snapshot: the sent plan, or "kein Plan" (no solve / failed forecast)."""
    savings_info = savings.savings_info
    if savings_info:
        try:
            overlaid_rows = optimizer.overlay_main_run_on_rows(
                savings_info["optimized_rows"],
                run_payload,
            )
            debug_payload = live_optimization_debug.build_debug_payload(
                savings_info,
                overlaid_rows,
                savings_info["baseline_rows"],
                kind="live",
                initial_soc=float(current_soc),
                main_state=run_payload,
                quarter_hour_slot=optimization_schedule.quarter_hour_slot_key(),
                sync_reason="main_synced",
                optimized_rows_raw=savings_info["optimized_rows"],
                matched_baseline_rows=savings_info.get("matched_baseline_rows"),
                baseline_same_flex_rows=savings_info.get(
                    "baseline_same_flex_rows"
                ),
                source="main.py",
                planning_matrix=optimization_matrix,
                planning_window=serialize_planning_window(planning_window),
            )
            debug_payload["cloud_cover_pct"] = _known_cloud_cover()
            live_optimization_debug.save_debug_snapshot(debug_payload)
            logger.info(
                "live_optimization_debug: Anzeige-Snapshot gespeichert (%d Sim-Zeilen).",
                len(overlaid_rows),
            )
        except Exception as exc:
            logger.warning(
                "live_optimization_debug: Snapshot konnte nicht gespeichert werden: %s",
                exc,
            )
            # Same as a failed forecast: the previous cycle's plan must not stay
            # in Chart 1 as the current one.
            _save_no_plan_snapshot(
                run_payload,
                current_soc,
                optimization_matrix,
                planning_window,
                reason=live_optimization_debug.NO_PLAN_FORECAST_FAILED,
            )
    elif savings.horizon_schedule is None:
        _save_no_plan_snapshot(
            run_payload, current_soc, optimization_matrix, planning_window
        )
    else:
        # The plan was sent but its chart / forecast simulation failed: without a
        # snapshot Chart 1 would keep showing the previous cycle's plan as current.
        _save_no_plan_snapshot(
            run_payload,
            current_soc,
            optimization_matrix,
            planning_window,
            reason=live_optimization_debug.NO_PLAN_FORECAST_FAILED,
        )


def _finish_recording(
    run: CycleRun,
    prepared: PreparedPlan,
    solved: SolveResult,
    control: ControlDecision,
    recorder_token,
    cap_report: dict | None,
) -> None:
    """Recorder line with the converted mode, flags and solve log; a failure is logged."""
    try:
        immediate = any(
            bool((ctx or {}).get("immediate_charge"))
            for ctx in (prepared.charging_contexts or {}).values()
        )
        cycle_recorder.finish_cycle(
            recorder_token,
            mode=int(control.mode),
            target_power_kw=round(float(control.target_power), 3),
            battery_plan_kw=control.battery_plan_kw,
            consumer_powers_kw={
                k: round(float(v), 3) for k, v in solved.consumer_powers.items()
            },
            flags={
                "override": bool(config.is_silent_mode()),
                "immediate_charging": immediate,
                "out_of_band": bool(run.out_of_band),
                "manual_intervention": False,
            },
            solver=solved.solve_log,
            import_cap_report=cap_report,
        )
    except Exception as exc:  # noqa: BLE001 — never abort live run
        logger.warning("cycle_recorder: finish_cycle failed: %s", exc)
