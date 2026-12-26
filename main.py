# main.py
import os
import sys
import time
from datetime import datetime
import logging

from runtime_store.config_load import load_config_or_exit, reinit_config_or_exit
from runtime_store import power_interval_sampler

config = load_config_or_exit()
import logger_config
from integrations import ehal_live
from integrations import ev_assignment_live
from data import pv_tuner
from runtime_store import cycle_duration_stats
from runtime_store.cycle_timing import CycleTimer
from optimizer.live_cycle_scope import live_cycle_scope
from runtime_store.single_instance import SingleInstanceError, ensure_single_instance
from optimizer import schedule as optimization_schedule
from optimizer.start_scheduler import (
    LEAD_MAX_SEC,
    decide_lead,
    early_start_enabled,
    missed_slot_start,
    next_regular_start,
)
from optimizer.run_trigger import (
    TRIGGER_QUARTER_HOUR,
    TRIGGER_REQUEST_OPTIMIZE,
    is_out_of_band_trigger,
    wait_until_next_run,
)
import optimizer
from version import __version__
from live_cycle.context import CycleOutputs, CycleRun
from live_cycle.inputs import (
    ABORTED_CYCLE_RETRY_SEC,
    begin_cycle_run,
    begin_recording,
    log_cycle_banner,
    plausible_soc,
    read_cycle_inputs,
    resolve_consumers,
)
from live_cycle import heat_pump_runs
from live_cycle.prepare import prepare_plan_inputs
from runtime_store.memory_trim import release_free_memory
from runtime_store.planning_clock import elapsed_sec, planning_now as run_planning_now, shift_elapsed
from live_cycle.control import derive_control, solve_cycle
from live_cycle.writes import (
    dispatch_setpoints,
    measure_live_flex,
    sent_snapshot,
    write_powerstation_setpoints,
)
from live_cycle.persist import forecast_savings, persist_cycle

# Facade for tests and the EarlyStart runner: they patch these modules through ``main``
# (``main.run_state.save_run_state = …``) and call these helpers on ``main``. The cycle
# phases in ``live_cycle/`` use the same module objects at call time.
from data import cons_data_store, consumer_targets, profile_manager  # noqa: F401
from runtime_store import (  # noqa: F401
    cycle_recorder,
    live_optimization_debug,
    optimization_history,
    run_state,
    savings_ledger_daemon,
)
from runtime_store.live_display_loader import serialize_planning_window  # noqa: F401
from live_cycle.prepare import plan_device_min_soc as _plan_device_min_soc  # noqa: F401
from live_cycle.persist import save_import_cap_report as _save_import_cap_report  # noqa: F401
from runtime_store.planning_clock import planning_anchor

logger = logging.getLogger("main")

# Wait at a closed setup gate or a skipped shadow cycle.
_SETUP_WAIT_SEC = 60

# Closed interval finalized by the previous regular cycle. An early-started cycle
# plans before its own interval [T-15, T) is closed, so its SoC plausibility
# check uses [T-30, T-15) (spec early-start-scheduling.md §4).
_last_closed_interval: dict | None = None
# ``(slot start, closed interval)`` until a cycle has stored it (an aborted cycle does not).
_unsaved_interval: tuple[datetime, dict] | None = None



def main(
    run_trigger: str = TRIGGER_QUARTER_HOUR,
    *,
    woke_at: datetime | None = None,
    cold_start: bool = False,
    tick: datetime | None = None,
    lead_sec: float = 0.0,
):
    """One optimization cycle.

    ``tick``: early start (EarlyStart P1) — the cycle runs before this
    quarter-hour boundary, plans for slot ``[tick, tick+15)`` and writes no
    setpoint before ``tick``. ``None``: plan for the current slot, write when
    ready (out-of-band runs, first run after start, ``EARNIE_EARLY_START=off``).

    Returns ``False`` when the cycle aborted before planning (no SoC, no prices): the
    caller must neither report success nor restart at once (L12).
    """
    if tick is not None and is_out_of_band_trigger(run_trigger):
        raise ValueError("Out-of-band runs are never early-started (tick must be None).")
    with planning_anchor(tick), cycle_duration_stats.cycle_stats_session(
        trigger=run_trigger,
        version=__version__,
        woke_at=woke_at,
        cold_start=cold_start,
        tick=tick,
        lead_sec=lead_sec if tick is not None else 0.0,
    ):
        timing = CycleTimer(slot_key=optimization_schedule.quarter_hour_slot_key())
        timing.activate()
        try:
            # One Live store plan (readings + forecast) per cycle: ThermalHorizon P2.
            with live_cycle_scope():
                return _main_cycle(run_trigger, timing, tick=tick)
        finally:
            timing.finish()

def _finalize_previous_interval() -> dict | None:
    """Close ``[slot-15, slot)`` of the current (planning) slot in the sampler."""
    global _last_closed_interval, _unsaved_interval
    previous_slot = shift_elapsed(
        optimization_schedule.quarter_hour_slot_start(),
        -optimization_schedule.QUARTER_HOUR_SECONDS,
    )
    _last_closed_interval = power_interval_sampler.finalize_closed_interval(previous_slot)
    if _last_closed_interval is not None:
        _unsaved_interval = (previous_slot, _last_closed_interval)
        _record_month_peak(_last_closed_interval)
        heat_pump_runs.book_closed_interval(_last_closed_interval)
    elif _unsaved_interval is not None and _unsaved_interval[0] == previous_slot:
        # Closed by a cycle that was aborted before it stored anything: this one stores it.
        _last_closed_interval = _unsaved_interval[1]
    return _last_closed_interval


def _interval_stored() -> None:
    """The history row of the cycle holds the closed interval: no later cycle stores it again."""
    global _unsaved_interval
    _unsaved_interval = None


def _record_month_peak(closed: dict) -> None:
    """Month peak for the capacity charge and the measured cap check (P6a).

    In the cap's observe mode (P6d) the check runs on the hypothetical quarter hour, measured
    import plus what the plan with the cap would have changed. A failure is logged and never
    stops the cycle.
    """
    from house_config.import_cap import MODE_OBSERVE, parse_import_cap_mode
    from runtime_store import capacity_peak_store, import_cap_report_store

    try:
        before = capacity_peak_store.month_peak(
            capacity_peak_store.planning_month(closed["interval_start"])
        )
        capacity_peak_store.record_closed_interval(closed)
    except Exception as exc:  # noqa: BLE001 — the cycle must still plan and write
        logger.warning("capacity_peak_store: %s not recorded: %s", closed.get("interval_start"), exc)
        return
    try:
        params = config.get_resolved_runtime_settings()
        measured_kw = capacity_peak_store.measured_import_kw(closed)
        if parse_import_cap_mode(params, required=True) == MODE_OBSERVE:
            event = import_cap_report_store.record_observed(
                closed["interval_start"], measured_kw, params=params
            )
        else:
            event = import_cap_report_store.record_measured(
                closed["interval_start"],
                measured_kw,
                params=params,
                peak_before_kw=None if before is None else before.peak_kw,
            )
    except Exception as exc:  # noqa: BLE001 — the cycle must still plan and write
        logger.warning("import_cap_report: %s not checked: %s", closed.get("interval_start"), exc)
        return
    if event is not None and event.get("hypothetical"):
        logger.warning(
            "Bezugsgrenze (Beobachtung): Viertelstunde %s mit Earnie geschätzt %.2f kW "
            "(gemessen %.2f kW), %.2f kW über %.2f kW (Ursache %s).",
            event["slot"],
            event["import_kw"],
            event["measured_kw"],
            event["over_kw"],
            event["threshold_kw"],
            event["cause"],
        )
    elif event is not None:
        logger.warning(
            "Bezugsgrenze: Viertelstunde %s gemessen %.2f kW, %.2f kW über %.2f kW (Ursache %s).",
            event["slot"],
            event["import_kw"],
            event["over_kw"],
            event["threshold_kw"],
            event["cause"],
        )


def _daemon_wait_poll() -> None:
    """Main-thread tasks while the daemon waits: usage ping and EV assignment poll.

    Heartbeat and sampler run in the signal thread (``_make_signal_thread``).
    """
    from runtime_store.usage_ping import spawn_maybe_send_ping

    spawn_maybe_send_ping()
    # Dynamic EV assignment: plug events and the test charge between cycles (multi-EV M3).
    ev_assignment_live.poll()


def _sampler_tick() -> bool:
    """Signal thread: one sample on its own clock (``force``: the thread keeps the interval)."""
    return power_interval_sampler.tick(force=True)


def _flush_shadow_feed_after_sample() -> None:
    from runtime_store.shadow.hooks import maybe_flush_after_sampler

    maybe_flush_after_sampler()


def _refresh_openems_setpoints() -> None:
    """Signal thread: repeat the OpenEMS setpoints before its REST timeout (60 s) drops them."""
    from integrations.ehal_live_adapters import refresh_openems_setpoints

    refresh_openems_setpoints()


def _make_signal_thread():
    """Signal thread of the daemon: heartbeat, setpoint repeat, sampler tick and its tasks."""
    from runtime_store.daemon_heartbeat import touch_daemon_heartbeat
    from runtime_store.signal_thread import SignalThread

    return SignalThread(
        sample=_sampler_tick,
        before_sample=(_refresh_openems_setpoints,),
        after_sample=(_flush_shadow_feed_after_sample, _observe_idle_drain),
        heartbeat=touch_daemon_heartbeat,
        always=(_release_setpoints_when_due,),
        sample_interval_sec=power_interval_sampler.SAMPLE_INTERVAL_SEC,
    )


def _release_setpoints_when_due() -> None:
    """Release the published setpoints in Silent mode or without a completed cycle."""
    from integrations.ehal_live_release import RELEASE

    RELEASE.tick()


def _observe_idle_drain() -> None:
    """Feed the new sample to the idle-drain learner (Reserve P4; suggestion only)."""
    from integrations.ehal_live_ess_min_soc import held_device_min_soc_pct
    from runtime_store import idle_drain_learner

    try:
        idle_drain_learner.observe_latest_live_sample(
            config.get_battery_params_list(), device_min_soc_pct=held_device_min_soc_pct()
        )
    except Exception as exc:  # noqa: BLE001 — never break the signal thread (as the sampler tick)
        logger.warning("idle_drain_learner: observe failed: %s", exc)


def _reserve_release_wait_poll(*, wait_sec: float, run_estimate_sec: float):
    """``on_poll`` for the wait between regular runs: sampler + reserve release (Reserve P1)."""
    from optimizer.powerstation_live import (
        WaitReadErrors,
        release_virtual_reserves_on_appliance_start,
    )
    from optimizer.run_trigger import reserve_release_poll

    # One warning per failing read source and wait (no 30-s log flood, no silent outage).
    read_errors = WaitReadErrors()
    return reserve_release_poll(
        base_poll=_daemon_wait_poll,
        check_release=lambda: bool(release_virtual_reserves_on_appliance_start(read_errors)),
        wake_until=time.monotonic() + float(wait_sec) - float(run_estimate_sec),
    )


def _wait_after_aborted_cycle() -> str:
    """Back off after a cycle that aborted before planning; returns the next trigger.

    Without it the scheduler restarts at once inside the lead window (L12). An
    ``Earnie_Request_Optimize`` wake ends the wait early.
    """
    from runtime_store.shadow.hooks import resolve_next_trigger

    early = wait_until_next_run(
        total_wait_sec=ABORTED_CYCLE_RETRY_SEC,
        on_poll=_daemon_wait_poll,
    )
    return resolve_next_trigger(
        early,
        TRIGGER_QUARTER_HOUR,
        optimize_trigger=TRIGGER_REQUEST_OPTIMIZE,
    )


def _closed_setup_gate() -> tuple[str, str] | None:
    """Key and log text of the first setup gate that holds the daemon, or ``None``."""
    from runtime_store.dotenv_io import needs_loxone_setup
    from runtime_store.env_vars import is_planning_offline_gated
    from ui.setup_readiness import is_planning_ready, needs_planning_onboarding

    if needs_loxone_setup():
        return (
            "loxone_setup",
            "Loxone-Zugangsdaten fehlen oder sind noch Platzhalter. "
            "Bitte in der Weboberfläche (Port %s) die Ersteinrichtung abschließen. "
            "Erneuter Versuch in %s Sekunden.",
        )
    if is_planning_offline_gated():
        return (
            "planning_offline",
            "Ist-Szenario unvollständig (Planung offline). "
            "Bitte in der Weboberfläche (Port %s) das Ist-Szenario im "
            "Szenarienkonfigurator vervollständigen (Entitäts-Referenzen speichern). "
            "Erneuter Versuch in %s Sekunden.",
        )
    if needs_planning_onboarding() and not is_planning_ready():
        return (
            "planning_onboarding",
            "Planungs-Konfiguration unvollständig. "
            "Bitte in der Weboberfläche (Port %s) Hauskonfigurator und Runtime-Szenario abschließen. "
            "Erneuter Versuch in %s Sekunden.",
        )
    return None


def _setup_gates_open(signal_thread, state: dict) -> bool:
    """Whether a cycle may run now; ``False`` after one wait at a closed gate.

    An error (e.g. a config file that is just being replaced) must not end the daemon: it is
    logged and the gates are checked again after the wait.
    """
    from runtime_store.dotenv_loader import load_app_dotenv
    from runtime_store.setup_gate_log import log_setup_gate_wait

    try:
        signal_thread.ensure_running()
        gate = _closed_setup_gate()
        if gate is None:
            return True
        key, text = gate
        signal_thread.pause_sampling()
        log_setup_gate_wait(state, key, text, config.get_ui_streamlit_port(), _SETUP_WAIT_SEC)
        time.sleep(_SETUP_WAIT_SEC)
        if key == "loxone_setup":
            load_app_dotenv(override=True)
        config.reinit_config()
    except Exception:  # noqa: BLE001 — logged; the daemon goes on and checks again
        logger.exception(
            "🚨 Prüfung der Einrichtung fehlgeschlagen — erneuter Versuch in %s Sekunden.",
            _SETUP_WAIT_SEC,
        )
        time.sleep(_SETUP_WAIT_SEC)
    return False


def _hold_until_tick(
    tick: datetime,
    *,
    poll_interval_sec: float = 1.0,
    on_poll=_daemon_wait_poll,
    sleep_fn=time.sleep,
    clock_fn=time.monotonic,
    now_fn=datetime.now,
) -> None:
    """Block until ``tick`` (real clock) so no setpoint is written before it.

    A plan that is ready only after the tick is written at once (late, as
    without early start). Later than ``LATE_WARN_SEC`` after the tick →
    warning, otherwise info.
    """
    from optimizer.start_scheduler import LATE_WARN_SEC

    remaining = elapsed_sec(tick, now_fn())
    if remaining <= 0:
        late = -remaining
        level = logging.WARNING if late > LATE_WARN_SEC else logging.INFO
        logger.log(
            level,
            "Plan für %s %.0f s nach dem Takt fertig%s — "
            "Sollwerte werden sofort geschrieben.",
            tick.strftime("%H:%M"),
            late,
            f" (> {LATE_WARN_SEC:.0f} s)" if late > LATE_WARN_SEC else "",
        )
        return
    logger.info(
        "Plan für %s fertig — Sollwerte werden in %.0f s zum Takt geschrieben.",
        tick.strftime("%H:%M"),
        remaining,
    )
    deadline = clock_fn() + remaining
    while True:
        left = deadline - clock_fn()
        if left <= 0:
            return
        sleep_fn(min(poll_interval_sec, left))
        if on_poll is not None:
            on_poll()


def _prefetch_for_next_cycle(tick: datetime, start_at: datetime) -> None:
    """Warm slow input caches for the next cycle in the idle time (spec §8)."""
    from data.live_prefetch import MIN_IDLE_SEC, prefetch_live_inputs

    idle = elapsed_sec(start_at, datetime.now())
    if idle < MIN_IDLE_SEC:
        logger.info("Prefetch übersprungen: nur %.0f s bis zum nächsten Start.", idle)
        return
    try:
        prefetch_live_inputs(tick, start_at)
    except Exception as exc:  # noqa: BLE001 — the cycle fetches its inputs itself
        logger.warning("Prefetch für %s abgebrochen (%s).", tick.strftime("%H:%M"), exc)


def _measure_solver_index(start_at: datetime) -> None:
    """Once per device: its speed for the MILP time limits, in the idle time."""
    from optimizer.solver_index import measure_if_due

    try:
        measure_if_due(start_at)
    except Exception as exc:  # noqa: BLE001 — the cycles run with the reference times
        logger.warning("Solver-Index nicht gemessen (%s) — neuer Versuch in 24 Stunden.", exc)


def _read_pv_delta(out_of_band: bool) -> float:
    if out_of_band:
        pv_delta = pv_tuner.get_pv_delta_peek()
    else:
        pv_delta = pv_tuner.get_pv_delta_and_update()
    if pv_delta is None:
        logger.warning(
            "Kein PV-Zähler-Delta verfügbar — cons_data nutzt 0.0 kWh für dieses Intervall."
        )
        pv_delta = 0.0
    logger.info(
        "PV-Energie-Delta (Integral letztes Intervall): %.3f kWh", pv_delta
    )
    return pv_delta


def _closed_interval_for_run(run: CycleRun) -> tuple[dict | None, dict | None]:
    """``(closed_interval, plausibility_interval)`` of the cycle start.

    Regular run: closes ``[T-15, T)`` now. Early start: ``[T-15, T)`` is still open (closed
    after the hold, right before the writes); the plausibility check uses the interval the
    previous regular cycle closed. Out-of-band: neither.
    """
    if run.early_start:
        return None, _last_closed_interval
    if not run.out_of_band:
        closed_interval = _finalize_previous_interval()
        return closed_interval, closed_interval
    return None, None


def _hold_and_close_interval(run: CycleRun) -> dict | None:
    """P12 (early start only): wait for the tick, then close ``[T-15, T)``."""
    with run.timing.phase("hold"):
        _hold_until_tick(run.tick)
    return _finalize_previous_interval()


def _main_cycle(
    run_trigger: str, timing: CycleTimer, *, tick: datetime | None = None
) -> bool:
    """One optimization cycle: inputs, plan, setpoint writes, persistence.

    Phases P0–P16 (``docs/dev/done/main-cycle-split.md`` §2); each returns its result, the data
    flow between them stays here. ``False``: aborted before planning (no SoC, no prices).
    """
    run = begin_cycle_run(run_trigger, timing, tick)
    closed_interval, plausibility_interval = _closed_interval_for_run(run)
    log_cycle_banner(run)
    inputs = read_cycle_inputs(run)
    if inputs is None:
        return False
    current_soc = plausible_soc(inputs, plausibility_interval)
    consumers = resolve_consumers(inputs)
    # Before the recorder's start state: a replay sees the same heat pump run state.
    heat_pump_runs.mark_cycle_start(
        consumers.live_consumers, inputs.flex_kw_for_matrix, run_planning_now()
    )
    recorder_token = begin_recording(inputs, current_soc, consumers.targets)
    with timing.phase("prepare"):
        prepared = prepare_plan_inputs(inputs, consumers, current_soc, recorder_token)
    solved = solve_cycle(timing, inputs, consumers, prepared, current_soc)
    if run.early_start:
        closed_interval = _hold_and_close_interval(run)
    pv_delta = _read_pv_delta(run.out_of_band)

    with timing.phase("writes"):
        control = derive_control(
            solved, prepared, consumers.thermal_observability, current_soc
        )
        powerstation = write_powerstation_setpoints(prepared)
        logger.info(
            "Berechnete Werte für Loxone -> MODE: %s | TARGET_POWER: %s kW | "
            "TARGET_SOC: %s | Verbraucher: %s | pv_follow: %s",
            control.mode,
            control.target_power,
            control.target_soc,
            solved.consumer_powers,
            solved.consumer_pv_follow,
        )
        writes = dispatch_setpoints(control, solved, prepared, powerstation.writes)
        heat_pump_runs.record_sent_targets(control.heat_storage_targets, run_planning_now())
        from optimizer.powerstation_live import update_reserve_fill_basis
        from optimizer.slot_duration import DEFAULT_DT_H

        # Reserve P2: keep the fill price of a held reserve for the next re-plan. After the
        # setpoint writes: a failure here must not leave the slot without control.
        update_reserve_fill_basis(
            prepared.battery_params,
            prepared.optimization_matrix,
            prepared.active_reserves,
            dt_h=DEFAULT_DT_H,
        )
        measured = measure_live_flex(inputs.live_power, consumers, solved, prepared)
        loxone_sent, sent_flex_kw = sent_snapshot(
            control, solved, prepared, consumers.live_consumers, powerstation
        )
        delivery_compliance = optimizer.register_consumer_delivery(
            solved.consumer_powers,
            charging_contexts=prepared.charging_contexts,
            consumers=consumers.live_consumers,
            live_flex_kw=measured.booking_kw,
            sent_flex_kw=sent_flex_kw,
            book_planned=not run.out_of_band,
        )
    cycle_duration_stats.mark_writes_done()

    savings = forecast_savings(
        timing, inputs, consumers, prepared, solved, current_soc, closed_interval
    )
    outputs = CycleOutputs(
        current_soc=current_soc,
        closed_interval=closed_interval,
        pv_delta=pv_delta,
        recorder_token=recorder_token,
        loxone_sent=loxone_sent,
        delivery_compliance=delivery_compliance,
    )
    with timing.phase("persist"):
        persist_cycle(
            run, inputs, consumers, prepared, solved, control, writes, measured, savings, outputs
        )
    if closed_interval is not None:
        _interval_stored()
    return True


if __name__ == "__main__":
    from runtime_store import bootstrap
    from runtime_store.config_drift import log_config_drift
    from runtime_store.persist_paths import log_file

    bootstrap.run()
    reinit_config_or_exit(config)
    logger_config.setup_logging(log_file=log_file(), level=logging.INFO)
    log_config_drift(logging.getLogger("main"))
    from runtime_store.shadow.hooks import refuse_shadow_startup_or_exit

    refuse_shadow_startup_or_exit()
    try:
        ensure_single_instance("main")
    except SingleInstanceError as exc:
        logger.error("%s", exc)
        print(f"Abbruch: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    _sep = "=" * 72
    logger.info(_sep)
    logger.info(
        "main.py started — pid=%s — Earnie %s",
        os.getpid(),
        __version__,
    )
    logger.info(_sep)

    from scripts.startup_checks import (
        prepare_loxone_push_inbox_for_startup,
        run_live_scenario_entity_check_on_startup,
        run_loxone_verify_on_startup,
        run_pv_power_plausibility_on_startup,
        run_tariff_plausibility_on_startup,
    )
    from integrations.ehal_request_http import start_ehal_request_http

    from runtime_store.clock_skew import install_requests_hook

    # Clock-skew diagnostics from Date headers of responses the cycle receives anyway.
    install_requests_hook()
    run_tariff_plausibility_on_startup()
    run_pv_power_plausibility_on_startup()
    run_live_scenario_entity_check_on_startup()
    # Off by default (EARNIE_WEB_UI_PORT, docs/dev/web-ui.md). Before the push inbox, which waits
    # up to 40 s for the smart home.
    from ui.web.server import start_configured_web_ui

    start_configured_web_ui()
    prepare_loxone_push_inbox_for_startup(
        start_http_fn=lambda: start_ehal_request_http(config.get_ehal_http_port()),
    )
    run_loxone_verify_on_startup()
    # Before the first write: no EV ↔ wallbox assignment survives a restart (D7).
    ev_assignment_live.start()
    ehal_live.push_safe_setpoints_on_startup()

    _setup_gate_state: dict = {}
    next_trigger = TRIGGER_QUARTER_HOUR
    cold_start = True
    woke_at: datetime | None = None
    # Early start (EarlyStart P1): tick + lead of the next regular cycle; None for
    # the first run after start and after an out-of-band wake.
    early_start_on = early_start_enabled()
    pending_tick: datetime | None = None
    pending_lead_sec = 0.0
    lead_was_capped = False
    # Heartbeat now, samples once the setup gates pass (docs/dev/signal-thread.md).
    signal_thread = _make_signal_thread()
    signal_thread.start()

    while True:
        if not _setup_gates_open(signal_thread, _setup_gate_state):
            continue
        _setup_gate_state.clear()
        signal_thread.resume_sampling()
        try:
            from runtime_store.shadow.hooks import (
                after_prod_cycle,
                prepare_shadow_cycle,
                resolve_next_trigger,
            )
            from runtime_store.loxone_push_inbox import log_link_transition

            log_link_transition()

            prep = prepare_shadow_cycle(
                next_trigger, optimize_trigger=TRIGGER_REQUEST_OPTIMIZE
            )
            next_trigger = prep.trigger
            if prep.skipped:
                logger.warning(
                    "shadow: cycle skipped (%s) — warte %ss",
                    prep.reason,
                    _SETUP_WAIT_SEC,
                )
                time.sleep(_SETUP_WAIT_SEC)
                continue

            cycle_woke_at, woke_at = woke_at, None
            cycle_cold_start, cold_start = cold_start, False
            # ``pending_tick`` stays until a cycle completed: after an abort or an error the
            # retry still plans for this tick, not for the slot that is about to end.
            cycle_tick = pending_tick
            if next_trigger != TRIGGER_QUARTER_HOUR or (
                # Stale after a skipped/failed iteration: plan for the current slot.
                cycle_tick is not None
                and elapsed_sec(datetime.now(), cycle_tick)
                >= optimization_schedule.QUARTER_HOUR_SECONDS
            ):
                cycle_tick = None
            cycle_started_at, cycle_trigger = datetime.now(), next_trigger
            completed = main(
                run_trigger=next_trigger,
                woke_at=cycle_woke_at,
                cold_start=cycle_cold_start,
                tick=cycle_tick,
                lead_sec=pending_lead_sec,
            )
            if not completed:
                next_trigger = _wait_after_aborted_cycle()
                woke_at = datetime.now()
                continue
            pending_tick = None
            next_trigger = TRIGGER_QUARTER_HOUR
            after_prod_cycle()
            from runtime_store.usage_ping import spawn_maybe_send_ping

            spawn_maybe_send_ping()

            stats_records = cycle_duration_stats.load_records()
            stats_platform = cycle_duration_stats.platform_info()["id"]
            decision = decide_lead(
                stats_records, platform=stats_platform, enabled=early_start_on
            )
            if decision.capped and not lead_was_capped:
                logger.warning(
                    "Vorlauf-Schätzung %.0f s > %.0f s (Median der letzten %d Läufe) — "
                    "Start wird nicht weiter vorverlegt; Sollwerte können zu spät kommen.",
                    decision.estimate_sec,
                    LEAD_MAX_SEC,
                    decision.samples,
                )
            lead_was_capped = decision.capped
            now = datetime.now()
            missed = missed_slot_start(cycle_started_at, cycle_tick, now)
            if missed is not None:
                # E.g. a reserve release run (P1) started shortly before the tick and ended
                # after it: the current slot gets its own plan now, not a quarter hour late.
                logger.warning(
                    "Lauf (%s, Start %s) endete nach dem Takt %s — regulärer Lauf für den "
                    "laufenden Slot startet sofort.",
                    cycle_trigger,
                    cycle_started_at.strftime("%H:%M:%S"),
                    missed.strftime("%H:%M"),
                )
                woke_at = now
                continue
            next_tick, start_at = next_regular_start(now, decision.lead_sec)
            _prefetch_for_next_cycle(next_tick, start_at)
            _measure_solver_index(start_at)
            release_free_memory()
            now = datetime.now()
            wait_sec = max(0.0, elapsed_sec(start_at, now))
            if early_start_on:
                pending_tick, pending_lead_sec = next_tick, decision.lead_sec
                logger.info(
                    "✅ Durchlauf erfolgreich beendet. Nächster regulärer Lauf um %s "
                    "für den Takt %s (Vorlauf %.0f s, %s; in %.0f s).",
                    start_at.strftime("%H:%M:%S"),
                    next_tick.strftime("%H:%M"),
                    decision.lead_sec,
                    decision.reason,
                    wait_sec,
                )
            else:
                logger.info(
                    "✅ Durchlauf erfolgreich beendet. Nächster regulärer Lauf um %s (in %.0f s).",
                    start_at.strftime("%H:%M:%S"),
                    wait_sec,
                )
            # Reserve P1: no release wake when the regular run starts within its
            # expected run time anyway (the lead; also measured with early start off).
            run_estimate_sec = (
                decision.lead_sec
                if early_start_on
                else decide_lead(
                    stats_records, platform=stats_platform, enabled=True
                ).lead_sec
            )
            early = wait_until_next_run(
                total_wait_sec=wait_sec,
                on_poll=_reserve_release_wait_poll(
                    wait_sec=wait_sec, run_estimate_sec=run_estimate_sec
                ),
            )
            woke_at = datetime.now()
            next_trigger = resolve_next_trigger(
                early,
                next_trigger,
                optimize_trigger=TRIGGER_REQUEST_OPTIMIZE,
            )

        except Exception as e:
            logger.exception(
                "🚨 Unerwarteter Fehler während des Durchlaufs: %s", e
            )
            print(
                "🔄 Skript läuft weiter. Schneller Wiederholungsversuch in 60 Sekunden...",
                flush=True,
            )
            time.sleep(60)
