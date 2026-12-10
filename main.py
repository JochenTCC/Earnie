# main.py
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from runtime_store.config_load import load_config_or_exit, reinit_config_or_exit
from runtime_store import power_interval_sampler

config = load_config_or_exit()
import logger_config
from integrations import ehal_live
from integrations import ev_assignment_live
from integrations.loxone_comm_trace import serialize_write_records
from data import profile_manager, consumer_targets, pv_tuner, cons_data_store, live_consumption, pv_forecast
from data.tared_live_market import fetch_live_day_ahead_prices
from data.feed_in_prices import k_push_act_for_matrix_row
from runtime_store import run_state, optimization_history
from runtime_store import cycle_recorder
from runtime_store import savings_ledger_daemon
from runtime_store.soc_plausibility import (
    closed_interval_confirms_reported,
    count_consecutive_reported_soc,
    sanitize_soc_reading,
)
from runtime_store import live_optimization_debug
from runtime_store import cycle_duration_stats
from runtime_store.cycle_timing import CycleTimer
from optimizer.live_cycle_scope import live_cycle_scope
from optimizer.cbc_solver import begin_solve_log, take_solve_log
from optimizer.milp import HEAT_STORE_PLANNED_KEY, HORIZON_SCHEDULE_KEY
from optimizer.sim_baseline import plan_battery_limits
from runtime_store.live_display_loader import serialize_planning_window
from runtime_store.single_instance import SingleInstanceError, ensure_single_instance
from optimizer import schedule as optimization_schedule
from optimizer.thermal_targets import (
    collect_thermal_observability,
    thermal_horizon_hours_from_slots,
    thermal_rc_horizon_hours,
)
from optimizer.thermal_live_store import collect_heat_storage_observability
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
from settings.ehal_marker_resolve import marker_set_evcs_max_current
from settings.ev_power import ampere_to_kw, ev_nominal_power_conversion
from version import __version__
from runtime_store.planning_clock import planning_anchor, planning_now

logger = logging.getLogger("main")

# Wait after a cycle that aborted before planning (no SoC / no prices yet). Not shorter than
# the HA push interval (10 s): a retry cannot see newer inputs earlier.
ABORTED_CYCLE_RETRY_SEC = 30.0

# Closed interval finalized by the previous regular cycle. An early-started cycle
# plans before its own interval [T-15, T) is closed, so its SoC plausibility
# check uses [T-30, T-15) (spec early-start-scheduling.md §4).
_last_closed_interval: dict | None = None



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
    global _last_closed_interval
    previous_slot = optimization_schedule.quarter_hour_slot_start() - timedelta(
        minutes=optimization_schedule.QUARTER_HOUR_MINUTES
    )
    _last_closed_interval = power_interval_sampler.finalize_closed_interval(previous_slot)
    if _last_closed_interval is not None:
        _record_month_peak(_last_closed_interval)
    return _last_closed_interval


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


def _make_signal_thread():
    """Signal thread of the daemon: heartbeat, sampler tick, feed flush, idle-drain learner."""
    from runtime_store.daemon_heartbeat import touch_daemon_heartbeat
    from runtime_store.signal_thread import SignalThread

    return SignalThread(
        sample=_sampler_tick,
        after_sample=(_flush_shadow_feed_after_sample, _observe_idle_drain),
        heartbeat=touch_daemon_heartbeat,
        sample_interval_sec=power_interval_sampler.SAMPLE_INTERVAL_SEC,
    )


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

    remaining = (tick - now_fn()).total_seconds()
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

    idle = (start_at - datetime.now()).total_seconds()
    if idle < MIN_IDLE_SEC:
        logger.info("Prefetch übersprungen: nur %.0f s bis zum nächsten Start.", idle)
        return
    try:
        prefetch_live_inputs(tick, start_at)
    except Exception as exc:  # noqa: BLE001 — the cycle fetches its inputs itself
        logger.warning("Prefetch für %s abgebrochen (%s).", tick.strftime("%H:%M"), exc)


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


def _save_import_cap_report(report: dict | None) -> None:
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


def _plan_device_min_soc(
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


@dataclass(frozen=True)
class CycleRun:
    """How this cycle runs: trigger, timer and early-start tick (P0)."""

    run_trigger: str
    timing: CycleTimer
    tick: datetime | None
    out_of_band: bool
    early_start: bool


@dataclass(frozen=True)
class CycleInputs:
    """Inputs read before planning (P1–P6).

    ``reported_soc`` is the SoC as ``read_ess_soc`` returned it (not converted); the
    plausibility check (P7) may correct it.
    """

    reported_soc: Any
    soc_by_id: dict | None
    planning_window: Any
    optimization_matrix: list
    pv_forecast_sources: Any
    pv_forecast_primary: Any
    pv_forecast_kw_for_log: float
    sunrise_soc_min_index: Any
    live_power: dict | None
    flex_kw_for_matrix: dict[str, float]
    pv_snow_log: Any


def _begin_cycle_run(run_trigger: str, timing: CycleTimer, tick: datetime | None) -> CycleRun:
    """P0: reload the config and fix how this cycle runs."""
    config.reload_config()
    config.require_runtime_params_loaded()
    return CycleRun(
        run_trigger=run_trigger,
        timing=timing,
        tick=tick,
        out_of_band=is_out_of_band_trigger(run_trigger),
        early_start=tick is not None,
    )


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


def _log_cycle_banner(run: CycleRun) -> None:
    if run.out_of_band:
        logger.info(
            "--- Earnie außerplanmäßiger Lauf (v%s, Trigger: %s) ---",
            __version__,
            run.run_trigger,
        )
    else:
        logger.info("--- Earnie Live-Abfrage gestartet (v%s) ---", __version__)
    from runtime_store.shadow.mode import is_shadow_mode as _shadow_startup

    if _shadow_startup():
        logger.warning(
            "Shadow: cycle setpoints go through the write path for would-write "
            "logging only (no backend send; see shadow_writes.jsonl)."
        )
    elif config.is_loxone_silent_mode():
        if ehal_live.is_ehal_network_backend():
            logger.warning(
                "Silent-Modus aktiv: Optimierung ohne Schreibzugriffe auf EHAL-Southbound."
            )
        else:
            logger.warning(
                "Loxone Silent-Modus aktiv: Optimierung ohne Schreibzugriffe auf den Miniserver."
            )


def _read_cycle_inputs(run: CycleRun) -> CycleInputs | None:
    """P1–P6: profile month, SoC, planning window, prices and matrix, live snapshot, snow.

    ``None``: the cycle aborts before planning (the reason is logged here).
    """
    try:
        profile_manager.check_and_update_profile_if_new_month()
    except profile_manager.ConsumptionProfileUnavailableError as exc:
        logger.error("Optimierung abgebrochen: %s", exc)
        return None
    soc = _read_soc(run.timing)
    if soc is None:
        return None
    current_soc, current_soc_by_id = soc
    planning_window = _read_planning_window()
    planned = _build_planning_matrix(run.timing, planning_window)
    if planned is None:
        return None
    optimization_matrix, pv_api_status, sunrise_soc_min_index, pv_forecast_kw_for_log = planned
    with run.timing.phase("ehal_read"):
        live_power, flex_kw_for_matrix, optimization_matrix = _apply_live_snapshot(
            optimization_matrix
        )

    from data import pv_snow

    pv_snow_log = pv_snow.run_daemon_check(optimization_matrix)
    return CycleInputs(
        reported_soc=current_soc,
        soc_by_id=current_soc_by_id,
        planning_window=planning_window,
        optimization_matrix=optimization_matrix,
        pv_forecast_sources=pv_api_status["source_by_system"],
        pv_forecast_primary=pv_api_status["primary_source"],
        pv_forecast_kw_for_log=pv_forecast_kw_for_log,
        sunrise_soc_min_index=sunrise_soc_min_index,
        live_power=live_power,
        flex_kw_for_matrix=flex_kw_for_matrix,
        pv_snow_log=pv_snow_log,
    )


def _read_soc(timing: CycleTimer) -> tuple[Any, dict | None] | None:
    """P2: SoC and SoC by ESS id; ``None`` aborts the cycle (no SoC yet)."""
    with timing.phase("ehal_read"):
        current_soc = ehal_live.read_ess_soc()
        if current_soc is None:
            if ehal_live.is_ehal_network_backend():
                logger.warning(
                    "Optimierung wartet auf den EHAL-SoC (noch kein SoC-Wert im "
                    "Push-Posteingang); neuer Versuch in %.0f s.",
                    ABORTED_CYCLE_RETRY_SEC,
                )
            else:
                logger.error("Optimierung abgebrochen: Kein Zugriff auf Loxone SoC.")
            return None
        current_soc_by_id = ehal_live.read_ess_soc_by_id()
    return current_soc, current_soc_by_id


def _read_planning_window():
    """P3: live planning window of this cycle (logged)."""
    config.is_sunrise_planning_horizon()
    planning_window = profile_manager.compute_live_planning_window()
    logger.info(
        "Planungsfenster: %s → %s (%d h), SU₁=%s, SU₂=%s, Sonnenaufgang-Anker=%s",
        planning_window.start.strftime("%Y-%m-%d %H:%M"),
        planning_window.end.strftime("%Y-%m-%d %H:%M"),
        planning_window.horizon_hours,
        planning_window.sunset_1.strftime("%Y-%m-%d %H:%M"),
        planning_window.sunset_2.strftime("%Y-%m-%d %H:%M"),
        planning_window.sunrise_anchor.strftime("%Y-%m-%d %H:%M"),
    )
    return planning_window


def _build_planning_matrix(timing: CycleTimer, planning_window):
    """P4: prices and planning matrix.

    ``(optimization_matrix, pv_api_status, sunrise_soc_min_index, pv_forecast_kw_for_log)``,
    or ``None`` when the cycle aborts (no prices, no PV forecast or consumption profile).
    """
    with timing.phase("prices_matrix"):
        market_data = fetch_live_day_ahead_prices(planning_end=planning_window.end)
        if not market_data:
            logger.error("Optimierung abgebrochen: Keine Day-Ahead-Preise empfangen.")
            return None

        try:
            optimization_matrix = profile_manager.build_live_planning_matrix(
                market_data, planning_window
            )
        except (
            pv_forecast.PvForecastUnavailableError,
            profile_manager.ConsumptionProfileUnavailableError,
        ) as exc:
            logger.error("Optimierung abgebrochen: %s", exc)
            return None
        cycle_duration_stats.set_horizon_slots(len(optimization_matrix))
        pv_api_status = pv_forecast.get_api_status()
        _log_pv_forecast_status(pv_api_status)
        from data.planning_window import sunrise_anchor_slot_index

        sunrise_soc_min_index = sunrise_anchor_slot_index(planning_window)
        pv_forecast_kw_for_log = float(optimization_matrix[0]["expected_p_pv"])
    return optimization_matrix, pv_api_status, sunrise_soc_min_index, pv_forecast_kw_for_log


def _log_pv_forecast_status(pv_api_status: dict) -> None:
    if pv_api_status["retry_at"]:
        logger.warning(
            "forecast.solar Rate-Limit (HTTP 429): Nächster API-Aufruf erlaubt ab %s "
            "(PV-Quelle: %s, Cache: %s).",
            pv_api_status["retry_at"],
            pv_api_status["source"],
            "ja" if pv_api_status["cache_available"] else "nein",
        )
    if pv_api_status["substituted_systems"]:
        logger.warning(
            "PV-Prognose aus der Ersatzquelle statt %s für: %s "
            "(Hauptquelle ohne Daten, forecast.solar-Abruf: %s).",
            pv_api_status["primary_source"],
            ", ".join(pv_api_status["substituted_systems"]),
            pv_api_status["source"],
        )


def _apply_live_snapshot(optimization_matrix: list) -> tuple[dict | None, dict[str, float], list]:
    """P5: live power into matrix row 0 when the snapshot is accepted.

    ``(live_power, flex_kw_for_matrix, optimization_matrix)``; the matrix is the input one
    when there is no live power or the snapshot is rejected (reason logged).
    """
    live_power = ehal_live.read_live_power_kw()
    flex_kw_for_matrix: dict[str, float] = {}
    if live_power:
        if ehal_live.is_ehal_network_backend():
            # HA: only the heating rod is measured here; it leaves the base load.
            flex_kw_for_matrix = ehal_live.fetch_network_flex_live_kw(
                config.get_flexible_consumers()
            )
        else:
            flex_kw_for_matrix = ehal_live.fetch_flexible_consumers_live_kw()
        matrix_snapshot = live_consumption.build_consumption_snapshot(
            live_power, flex_kw_for_matrix
        )
        reject_reason = live_consumption.reject_live_matrix_snapshot_reason(
            matrix_snapshot
        )
        if reject_reason == "all_zero":
            logger.warning(
                "Live-Telemetrie liefert Nullwerte (PV/Haus/Netz/Batterie) — "
                "Optimierungsmatrix behält Prognose-Werte."
            )
        elif reject_reason == "negative_house":
            logger.warning(
                "Live-Telemetrie: house_kw=%.3f ungültig (negativ) — "
                "Optimierungsmatrix behält Prognose-Werte.",
                float(matrix_snapshot.get("house_kw") or 0.0),
            )
        elif reject_reason is None:
            optimization_matrix = live_consumption.apply_live_snapshot_to_matrix(
                optimization_matrix, matrix_snapshot, hour_index=0
            )
            logger.info(
                "Live-Snapshot in Optimierungsmatrix: PV=%.2f kW, Grundlast=%.2f kW",
                matrix_snapshot["pv_kw"],
                matrix_snapshot["baseload_kw"],
            )
        else:
            logger.warning(
                "Live-Telemetrie abgelehnt (%s) — Optimierungsmatrix behält Prognose-Werte.",
                reject_reason,
            )
    return live_power, flex_kw_for_matrix, optimization_matrix



@dataclass(frozen=True)
class ConsumerSetup:
    """Consumers of this cycle with their targets and thermal state (P8)."""

    current_hour: int
    targets: dict
    live_consumers: list
    absent_status: dict
    thermal_observability: list


def _plausible_soc(inputs: CycleInputs, plausibility_interval: dict | None):
    """P7: SoC to plan with — the reported one, unless the history shows a bad reading."""
    current_soc = inputs.reported_soc
    reported_soc = float(current_soc)
    prev_logged_soc, history_rows = _load_soc_history()
    if prev_logged_soc is None:
        return current_soc
    live_power = inputs.live_power
    battery_kw = float(live_power["battery"]) if live_power else 0.0
    consecutive_reported, closed_confirms = _consecutive_reported(
        history_rows, reported_soc, plausibility_interval, prev_logged_soc
    )
    current_soc, soc_corrected = sanitize_soc_reading(
        prev_logged_soc,
        reported_soc,
        battery_kw,
        consecutive_same_reported=consecutive_reported,
    )
    _log_soc_check(
        current_soc,
        reported_soc,
        prev_logged_soc,
        battery_kw,
        soc_corrected=soc_corrected,
        closed_confirms=closed_confirms,
        plausibility_interval=plausibility_interval,
    )
    return current_soc


def _load_soc_history() -> tuple[Any, list]:
    """Last logged SoC and the sorted history rows; ``(None, [])`` skips the check."""
    history_rows: list = []
    try:
        prev_logged_soc = optimization_history.latest_logged_soc_percent()
        if prev_logged_soc is not None:
            history_rows = optimization_history._sorted_history_rows(
                optimization_history._load_jsonl_history()
            )
    except OSError as exc:
        # The cycle still plans with the reported SoC; only the plausibility check is lost.
        logger.warning(
            "SoC-Plausibilität entfällt in diesem Zyklus: %s",
            exc,
        )
        prev_logged_soc = None
    return prev_logged_soc, history_rows


def _consecutive_reported(
    history_rows: list,
    reported_soc: float,
    plausibility_interval: dict | None,
    prev_logged_soc,
) -> tuple[int, bool]:
    """Cycles in a row that reported this SoC, and whether the closed interval confirms it."""
    history_raw = [
        (row.get("_raw") or row)
        for row in history_rows
        if isinstance(row.get("_raw") or row, dict)
    ]
    consecutive_reported = count_consecutive_reported_soc(
        history_raw, reported_soc
    )
    closed_confirms = closed_interval_confirms_reported(
        plausibility_interval, reported_soc, prev_logged_soc
    )
    if closed_confirms:
        consecutive_reported = max(consecutive_reported, 2)
    return consecutive_reported, closed_confirms


def _log_soc_check(
    current_soc,
    reported_soc: float,
    prev_logged_soc,
    battery_kw: float,
    *,
    soc_corrected: bool,
    closed_confirms: bool,
    plausibility_interval: dict | None,
) -> None:
    if soc_corrected and abs(float(current_soc) - reported_soc) > 0.05:
        logger.warning(
            "SoC-Lesung korrigiert: Miniserver %.1f%% → %.1f%% "
            "(Integration aus %.1f%%, Batterie %.2f kW).",
            reported_soc,
            current_soc,
            prev_logged_soc,
            battery_kw,
        )
    elif closed_confirms and abs(reported_soc - float(prev_logged_soc)) > 1.0:
        logger.info(
            "SoC-Kette verworfen: Miniserver %.1f%% bestätigt durch "
            "Intervall-Sampler (Start %.1f%% → Ende %.1f%%), Historie war %.1f%%.",
            reported_soc,
            float((plausibility_interval or {}).get("soc_start_percent") or reported_soc),
            float((plausibility_interval or {}).get("soc_end_percent") or reported_soc),
            float(prev_logged_soc),
        )


def _resolve_consumers(inputs: CycleInputs) -> ConsumerSetup:
    """P8: EV assignment, live consumers, absent mode, daily targets, thermal state (logged)."""
    optimization_matrix = inputs.optimization_matrix
    current_hour = planning_now().hour
    # Dynamic EV assignment before any consumer is read: assigned cars are planned with
    # their wallbox, unassigned ones are not planned (multi-EV M3).
    ev_assignment_live.tick()
    targets = consumer_targets.resolve_consumer_daily_targets(matrix=optimization_matrix)
    if ehal_live.is_ehal_network_backend():
        live_consumers = config.get_flexible_consumers()
    else:
        live_consumers = ehal_live.consumers_with_live_nominal_power()
    from optimizer.absent_mode import (
        apply_absent_mode_to_live_flex,
        resolve_absent_status,
    )

    house_profile = (config.get_resolved_runtime_settings() or {}).get(
        "_house_profile"
    ) or {}
    absent_status = resolve_absent_status(house_profile)
    if absent_status["effective"]:
        logger.info(
            "Abwesenheitsmodus wirksam (Quelle: %s).",
            absent_status["source"] or "?",
        )
        live_consumers = apply_absent_mode_to_live_flex(
            live_consumers,
            house_profile,
            active=True,
        )
    live_ids = {str(c.get("id") or "") for c in live_consumers}
    targets = {
        cid: value for cid, value in (targets or {}).items() if cid in live_ids
    }
    thermal_observability = _collect_thermal_state(
        optimization_matrix, live_consumers, targets, house_profile
    )
    _log_thermal_observability(thermal_observability)
    return ConsumerSetup(
        current_hour=current_hour,
        targets=targets,
        live_consumers=live_consumers,
        absent_status=absent_status,
        thermal_observability=thermal_observability,
    )


def _collect_thermal_state(
    optimization_matrix: list, live_consumers: list, targets: dict, house_profile: dict
) -> list:
    """Thermal observability of the live consumers plus the heat storages."""
    baseline_targets = consumer_targets.resolve_historical_baseline_targets_kwh(
        matrix=optimization_matrix,
    )
    thermal_horizon = thermal_horizon_hours_from_slots(len(optimization_matrix))
    thermal_observability = collect_thermal_observability(
        live_consumers,
        active_targets_kwh=targets,
        baseline_targets_kwh=baseline_targets,
        # Same hours as the pool's RC target and Live store: one memoized plan per cycle.
        horizon=thermal_rc_horizon_hours(optimization_matrix),
    )
    thermal_observability.extend(
        collect_heat_storage_observability(
            list(house_profile.get("consumers") or []),
            house_profile=house_profile,
            horizon=thermal_horizon,
        )
    )
    return thermal_observability


def _log_thermal_observability(thermal_observability: list) -> None:
    for item in thermal_observability:
        if item.get("error"):
            logger.warning(
                "Thermisch %s: %s",
                item.get("consumer_id", "?"),
                item["error"],
            )
            continue
        _log_thermal_item(item)


def _log_thermal_item(item: dict) -> None:
    _rc = item.get("readings_c") or {}
    # Optional °C may be None (missing live Ist / heat_storage uses temp_eq).
    _ist_c = _rc.get("actual")
    if _ist_c is None:
        _ist_c = _rc.get("temp_eq")
    _band_min = _rc.get("band_min")
    _band_max = _rc.get("band_max")
    logger.info(
        "Thermisch %s (mode=%s): aktiv %.2f kWh, thermisch %.2f kWh, Delta %+.2f kWh, "
        "Heizstunden %s, Ist %s °C, Band %s–%s °C%s%s",
        item["consumer_id"],
        item.get("mode"),
        item.get("active_target_kwh", 0.0),
        item.get("thermal_target_kwh", 0.0),
        item.get("delta_kwh", 0.0),
        item.get("heating_hours", 0),
        "n/a" if _ist_c is None else f"{float(_ist_c):.1f}",
        "n/a" if _band_min is None else f"{float(_band_min):.1f}",
        "n/a" if _band_max is None else f"{float(_band_max):.1f}",
        (
            f", T_low {float(_rc['temp_low']):.1f} °C (Schichtung "
            f"{float(_rc.get('stratification_k') or 0.0):.1f} K)"
            if _rc.get("temp_low") is not None
            else ""
        ),
        (
            f", historical {item['baseline_target_kwh']:.2f} kWh"
            if item.get("baseline_target_kwh") is not None
            else ""
        ),
    )



@dataclass(frozen=True)
class PreparedPlan:
    """Everything the solve needs besides the inputs (P10)."""

    optimization_matrix: list
    targets: dict
    charging_contexts: dict
    filter_contexts: Any
    consumer_remaining: dict
    delivery_plausibility: dict
    telemetry: dict | None
    battery_params: Any
    active_reserves: list
    min_soc_cycle: Any
    standby_packs: list
    standby_plans: dict
    export_ctx: dict
    import_ctx: dict


def _begin_recording(inputs: CycleInputs, current_soc, targets: dict):
    """P9: recorder start (opens the forecast and push-read capture); ``None`` on failure."""
    recorder_token = None
    try:
        recorder_token = cycle_recorder.begin_cycle(
            optimization_matrix=inputs.optimization_matrix,
            planning_window=inputs.planning_window,
            soc_percent=float(current_soc),
            soc_percent_by_ess={
                str(ess_id): float(soc)
                for ess_id, soc in (inputs.soc_by_id or {}).items()
            },
            targets=targets,
        )
    except Exception as exc:  # noqa: BLE001 — never abort live run
        logger.warning("cycle_recorder: begin_cycle failed: %s", exc)
        recorder_token = None
    return recorder_token


def _prepare_plan_inputs(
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
    min_soc_cycle, battery_params = _plan_device_min_soc(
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



@dataclass(frozen=True)
class SolveResult:
    """MILP decision for slot 0 and the plan (P11)."""

    mode: Any
    target_power: Any
    target_soc: Any
    consumer_powers: dict
    consumer_pv_follow: dict
    milp_plan: Any
    urgent_obs: Any
    solve_log: list


@dataclass(frozen=True)
class ControlDecision:
    """Control values derived from the plan (P14a); mode / power / SoC after the device floor."""

    mode: Any
    target_power: Any
    target_soc: Any
    plant_curtail_kw: float
    heat_storage_targets: dict
    heat_forced_charge: frozenset
    export_cap: Any
    primary_battery: dict
    battery_plan_kw: Any
    automatik_discharge_cap: float | None


def _solve(
    timing: CycleTimer,
    inputs: CycleInputs,
    consumers: ConsumerSetup,
    prepared: PreparedPlan,
    current_soc,
) -> SolveResult:
    """P11: MILP solve with its solve log; marks the plan ready for the lead estimate."""
    begin_solve_log()
    with timing.phase("milp_live"):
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


def _hold_and_close_interval(run: CycleRun) -> dict | None:
    """P12 (early start only): wait for the tick, then close ``[T-15, T)``."""
    with run.timing.phase("hold"):
        _hold_until_tick(run.tick)
    return _finalize_previous_interval()


def _derive_control(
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
    )
    return heat_storage_targets, heat_forced_charge


def _battery_plan_kw(solved: SolveResult, prepared: PreparedPlan, primary_battery: dict):
    """Battery power of slot 0 from the plan's (unconverted) mode; advances the reserves."""
    from optimizer.powerstation_live import advance_virtual_reserves_from_plan
    from optimizer.slot_duration import DEFAULT_DT_H

    optimization_matrix = prepared.optimization_matrix
    battery_plan_kw = optimizer.battery_plan_kw_from_control(
        solved.mode,
        solved.target_power,
        optimization_matrix[0]["expected_p_pv"],
        optimization_matrix[0]["expected_p_act"],
        sum(solved.consumer_powers.values()),
        primary_battery["max_power_kw"],
    )
    advance_virtual_reserves_from_plan(
        battery_plan_kw=float(battery_plan_kw),
        dt_h=DEFAULT_DT_H,
        reserves=prepared.active_reserves,
    )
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



@dataclass(frozen=True)
class PowerstationSetpoints:
    """Powerstation charge and source setpoints of slot 0 and their write records (P14b)."""

    phys_charge: dict
    standby_sources: dict
    writes: Any


@dataclass(frozen=True)
class SetpointWrites:
    """Write records of the backend dispatch (P14d); ``None`` where nothing was sent."""

    ehal_writes: list[dict] | None
    loxone_writes: list[dict] | None


def _write_powerstation_setpoints(prepared: PreparedPlan) -> PowerstationSetpoints:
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


def _dispatch_setpoints(
    control: ControlDecision,
    solved: SolveResult,
    prepared: PreparedPlan,
    powerstation_writes,
) -> SetpointWrites:
    """P14d: setpoints to the backend — none in silent mode, else network or Loxone."""
    from runtime_store.shadow.hooks import should_invoke_setpoint_writes

    if not should_invoke_setpoint_writes(silent=config.is_loxone_silent_mode()):
        _log_silent_setpoints()
        return SetpointWrites(ehal_writes=None, loxone_writes=None)
    if ehal_live.is_ehal_network_backend():
        return SetpointWrites(
            ehal_writes=_write_network_setpoints(control, solved, prepared),
            loxone_writes=None,
        )
    return SetpointWrites(
        ehal_writes=None,
        loxone_writes=_write_loxone_setpoints(control, solved, prepared, powerstation_writes),
    )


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



@dataclass(frozen=True)
class LiveMeasurement:
    """Live power and measured flexible loads after the writes (P14f)."""

    live_power: dict | None
    total_kw: float | None
    flex_kw: dict
    flex_chart_kw: dict
    measured_ids: set[str]


def _measure_live_flex(
    live_power: dict | None,
    consumers: ConsumerSetup,
    solved: SolveResult,
    prepared: PreparedPlan,
) -> LiveMeasurement:
    """P14f: house load and flexible loads as measured (re-reads live power when P5 had none)."""
    live_consumers = consumers.live_consumers
    if live_power is None:
        live_power = ehal_live.read_live_power_kw()
    total_kw = live_power["house"] if live_power else None
    from optimizer.charging_context import matrix_slot_datetime

    if ehal_live.is_ehal_network_backend():
        measured_flex = ehal_live.fetch_network_flex_live_kw(live_consumers)
        flex_kw = {c["id"]: measured_flex.get(c["id"], 0.0) for c in live_consumers}
        flex_chart_kw = dict(flex_kw)
        live_flex_measured: set[str] = set(measured_flex)
    else:
        live_flex = ehal_live.resolve_flexible_consumers_live_power(
            fallbacks=solved.consumer_powers,
            consumers=live_consumers,
            filter_contexts=prepared.filter_contexts,
            slot_datetime=matrix_slot_datetime(prepared.optimization_matrix, 0),
        )
        flex_kw = live_flex.kw
        flex_chart_kw = live_flex.chart_kw
        live_flex_measured = live_flex.measured_ids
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
    )


def _sent_snapshot(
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



@dataclass(frozen=True)
class SavingsForecast:
    """Savings forecast of the sent plan (P15); ``None`` values when there is none."""

    horizon_schedule: Any
    savings_info: dict | None
    savings_snapshot: dict | None


@dataclass(frozen=True)
class CycleOutputs:
    """What persistence needs besides the phase results.

    The orchestrator's own values (SoC to plan with, closed interval, PV delta, recorder
    token) and the sent snapshot and delivery registration of the writes (P14g–h).
    """

    current_soc: Any
    closed_interval: dict | None
    pv_delta: float
    recorder_token: Any
    loxone_sent: dict
    delivery_compliance: Any


def _forecast_savings(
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
                    # The plan's batteries: live limits and reserves bind the baselines too.
                    battery_params=prepared.battery_params,
                    # Store-planned heat pumps: BL Ziel delivers the plan's energy.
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


def _persist_cycle(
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
    _save_import_cap_report(cap_report)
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
    return run_payload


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



def _main_cycle(
    run_trigger: str, timing: CycleTimer, *, tick: datetime | None = None
) -> bool:
    """One optimization cycle: inputs, plan, setpoint writes, persistence.

    Phases P0–P16 (``docs/dev/main-cycle-split.md`` §2); each returns its result, the data
    flow between them stays here. ``False``: aborted before planning (no SoC, no prices).
    """
    run = _begin_cycle_run(run_trigger, timing, tick)
    closed_interval, plausibility_interval = _closed_interval_for_run(run)
    _log_cycle_banner(run)
    inputs = _read_cycle_inputs(run)
    if inputs is None:
        return False
    current_soc = _plausible_soc(inputs, plausibility_interval)
    consumers = _resolve_consumers(inputs)
    recorder_token = _begin_recording(inputs, current_soc, consumers.targets)
    with timing.phase("prepare"):
        prepared = _prepare_plan_inputs(inputs, consumers, current_soc, recorder_token)
    solved = _solve(timing, inputs, consumers, prepared, current_soc)
    if run.early_start:
        closed_interval = _hold_and_close_interval(run)
    pv_delta = _read_pv_delta(run.out_of_band)

    with timing.phase("writes"):
        control = _derive_control(
            solved, prepared, consumers.thermal_observability, current_soc
        )
        powerstation = _write_powerstation_setpoints(prepared)
        logger.info(
            "Berechnete Werte für Loxone -> MODE: %s | TARGET_POWER: %s kW | "
            "TARGET_SOC: %s | Verbraucher: %s | pv_follow: %s",
            control.mode,
            control.target_power,
            control.target_soc,
            solved.consumer_powers,
            solved.consumer_pv_follow,
        )
        writes = _dispatch_setpoints(control, solved, prepared, powerstation.writes)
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
        measured = _measure_live_flex(inputs.live_power, consumers, solved, prepared)
        loxone_sent, sent_flex_kw = _sent_snapshot(
            control, solved, prepared, consumers.live_consumers, powerstation
        )
        delivery_compliance = optimizer.register_consumer_delivery(
            solved.consumer_powers,
            charging_contexts=prepared.charging_contexts,
            consumers=consumers.live_consumers,
            live_flex_kw=measured.flex_kw,
            sent_flex_kw=sent_flex_kw,
            book_planned=not run.out_of_band,
        )
    cycle_duration_stats.mark_writes_done()

    savings = _forecast_savings(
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
        _persist_cycle(
            run, inputs, consumers, prepared, solved, control, writes, measured, savings, outputs
        )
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
        run_tariff_plausibility_on_startup,
    )
    from integrations.ehal_request_http import start_ehal_request_http

    from runtime_store.clock_skew import install_requests_hook

    # Clock-skew diagnostics from Date headers of responses the cycle receives anyway.
    install_requests_hook()
    run_tariff_plausibility_on_startup()
    run_live_scenario_entity_check_on_startup()
    prepare_loxone_push_inbox_for_startup(
        start_http_fn=lambda: start_ehal_request_http(config.get_ehal_http_port()),
    )
    run_loxone_verify_on_startup()
    # Before the first write: no EV ↔ wallbox assignment survives a restart (D7).
    ev_assignment_live.start()
    ehal_live.push_safe_setpoints_on_startup()

    from runtime_store.dotenv_io import needs_loxone_setup
    from runtime_store.dotenv_loader import load_app_dotenv
    from runtime_store.env_vars import is_planning_offline_gated
    from runtime_store.setup_gate_log import log_setup_gate_wait
    from ui.setup_readiness import is_planning_ready, needs_planning_onboarding

    _SETUP_WAIT_SEC = 60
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
        signal_thread.ensure_running()
        if needs_loxone_setup():
            signal_thread.pause_sampling()
            log_setup_gate_wait(
                _setup_gate_state,
                "loxone_setup",
                "Loxone-Zugangsdaten fehlen oder sind noch Platzhalter. "
                "Bitte in der Streamlit-UI (Port %s) die Ersteinrichtung abschließen. "
                "Erneuter Versuch in %s Sekunden.",
                config.get_ui_streamlit_port(),
                _SETUP_WAIT_SEC,
            )
            time.sleep(_SETUP_WAIT_SEC)
            load_app_dotenv(override=True)
            config.reinit_config()
            continue

        if is_planning_offline_gated():
            signal_thread.pause_sampling()
            log_setup_gate_wait(
                _setup_gate_state,
                "planning_offline",
                "Live-Szenario unvollständig (Planung offline). "
                "Bitte in der Streamlit-UI (Port %s) das Live-Szenario im "
                "Szenarienkonfigurator vervollständigen (Entitäts-Referenzen speichern). "
                "Erneuter Versuch in %s Sekunden.",
                config.get_ui_streamlit_port(),
                _SETUP_WAIT_SEC,
            )
            time.sleep(_SETUP_WAIT_SEC)
            config.reinit_config()
            continue

        if needs_planning_onboarding() and not is_planning_ready():
            signal_thread.pause_sampling()
            log_setup_gate_wait(
                _setup_gate_state,
                "planning_onboarding",
                "Planungs-Konfiguration unvollständig. "
                "Bitte in der Streamlit-UI (Port %s) Hauskonfigurator und Runtime-Szenario abschließen. "
                "Erneuter Versuch in %s Sekunden.",
                config.get_ui_streamlit_port(),
                _SETUP_WAIT_SEC,
            )
            time.sleep(_SETUP_WAIT_SEC)
            config.reinit_config()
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
            cycle_tick, pending_tick = pending_tick, None
            if next_trigger != TRIGGER_QUARTER_HOUR or (
                # Stale after a skipped/failed iteration: plan for the current slot.
                cycle_tick is not None
                and datetime.now() >= cycle_tick
                + timedelta(minutes=optimization_schedule.QUARTER_HOUR_MINUTES)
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
            now = datetime.now()
            wait_sec = max(0.0, (start_at - now).total_seconds())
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
