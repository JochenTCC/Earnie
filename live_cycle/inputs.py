"""Input phases of the cycle (P0–P9): run start, inputs, SoC plausibility, consumers, recorder.

Module attributes are looked up at call time (``ehal_live.read_ess_soc``,
``tared_live_market.fetch_live_day_ahead_prices``, ``thermal_targets.…``): tests and the
EarlyStart runner patch them there.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any

import config
from data import (
    consumer_targets,
    live_consumption,
    profile_manager,
    pv_forecast,
    tared_live_market,
)
from integrations import ehal_live, ev_assignment_live
from live_cycle.context import ConsumerSetup, CycleInputs, CycleRun
from optimizer import schedule as optimization_schedule
from optimizer import thermal_targets
from optimizer.run_trigger import is_out_of_band_trigger
from optimizer.thermal_live_store import collect_heat_storage_observability
from optimizer.thermal_targets import thermal_horizon_hours_from_slots, thermal_rc_horizon_hours
from runtime_store import (
    cycle_duration_stats,
    cycle_recorder,
    optimization_history,
    power_interval_sampler,
)
from runtime_store.cycle_timing import CycleTimer
from runtime_store.log_slot_time import log_entry_instant
from runtime_store.planning_clock import elapsed_sec, planning_now
from runtime_store.soc_plausibility import (
    closed_interval_confirms_reported,
    count_consecutive_reported_soc,
    sanitize_soc_reading,
)
from version import __version__

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")

# Wait after a cycle that aborted before planning (no SoC / no prices yet). Not shorter than
# the HA push interval (10 s): a retry cannot see newer inputs earlier.
ABORTED_CYCLE_RETRY_SEC = 30.0


def begin_cycle_run(run_trigger: str, timing: CycleTimer, tick: datetime | None) -> CycleRun:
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


def log_cycle_banner(run: CycleRun) -> None:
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


def read_cycle_inputs(run: CycleRun) -> CycleInputs | None:
    """P1–P6: profile month, SoC, planning window, prices and matrix, live snapshot, snow.

    ``None``: the cycle aborts before planning (the reason is logged here).
    """
    try:
        profile_manager.check_and_update_profile_if_new_month()
    except profile_manager.ConsumptionProfileUnavailableError as exc:
        logger.error("Optimierung abgebrochen: %s", exc)
        return None
    _apply_cockpit_inputs(run.timing)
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


def _apply_cockpit_inputs(timing: CycleTimer) -> None:
    """P1a: reconcile the Cockpit inputs with the smarthome and install the overlay (D4).

    Before every read of the four inputs in this cycle (deadlines, limit, charge-now floor,
    absence), so the whole cycle sees one decision.
    """
    from integrations import cockpit_inputs_live

    with timing.phase("ehal_read"):
        cockpit_inputs_live.run_daemon_tick(config.get_flexible_consumers(), planning_now())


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
        market_data = tared_live_market.fetch_live_day_ahead_prices(planning_end=planning_window.end)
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
            # HA: the measured consumers leave the base load.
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
            baseload_kw = _planning_baseload_kw(matrix_snapshot)
            optimization_matrix = live_consumption.apply_live_snapshot_to_matrix(
                optimization_matrix, matrix_snapshot, hour_index=0, baseload_kw=baseload_kw
            )
            logger.info(
                "Live-Snapshot in Optimierungsmatrix: PV=%.2f kW, Grundlast=%.2f kW",
                matrix_snapshot["pv_kw"],
                optimization_matrix[0]["expected_p_act"],
            )
        else:
            logger.warning(
                "Live-Telemetrie abgelehnt (%s) — Optimierungsmatrix behält Prognose-Werte.",
                reject_reason,
            )
    return live_power, flex_kw_for_matrix, optimization_matrix


def _planning_baseload_kw(snapshot: dict) -> float | None:
    """Base load for slot 0 from the last minutes; ``None`` keeps the forecast (logged)."""
    baseload_kw = live_consumption.steady_baseload_kw(
        snapshot,
        power_interval_sampler.recent_samples(live_consumption.STEADY_BASELOAD_WINDOW_SEC),
    )
    if baseload_kw is None:
        logger.warning(
            "Live-Telemetrie: Verbraucher melden %.2f kW, das Haus bekommt %.2f kW — "
            "Grundlast bleibt beim Prognose-Wert.",
            snapshot["flex_sum_kw"],
            snapshot["house_kw"],
        )
    elif abs(baseload_kw - snapshot["baseload_kw"]) >= 0.5:
        logger.info(
            "Grundlast %.2f kW aus den letzten Minuten statt %.2f kW von jetzt "
            "(Messwerte passen gerade nicht zusammen oder das Haus springt).",
            baseload_kw,
            snapshot["baseload_kw"],
        )
    return baseload_kw


def plausible_soc(inputs: CycleInputs, plausibility_interval: dict | None):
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


# An older last row (Earnie was off) says nothing about the SoC of today.
_SOC_HISTORY_MAX_AGE_SEC = 2 * optimization_schedule.QUARTER_HOUR_SECONDS


def _history_row_age_sec(row: dict) -> float:
    """Age of a logged row; infinite without a readable time."""
    instant = log_entry_instant(row.get("_raw") or row)
    return math.inf if instant is None else elapsed_sec(datetime.now(), instant)


def _load_soc_history() -> tuple[Any, list]:
    """Last logged SoC and the last history rows; ``(None, [])`` skips the check."""
    try:
        history_rows = optimization_history.recent_history_rows()
    except OSError as exc:
        # The cycle still plans with the reported SoC; only the plausibility check is lost.
        logger.warning(
            "SoC-Plausibilität entfällt in diesem Zyklus: %s",
            exc,
        )
        return None, []
    if not history_rows or _history_row_age_sec(history_rows[-1]) > _SOC_HISTORY_MAX_AGE_SEC:
        return None, []
    prev_logged_soc = optimization_history.logged_soc_percent(history_rows[-1])
    return (None, []) if prev_logged_soc is None else (prev_logged_soc, history_rows)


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


def resolve_consumers(inputs: CycleInputs) -> ConsumerSetup:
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
    measured_consumers = list(live_consumers)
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
        measured_consumers=measured_consumers,
    )


def _collect_thermal_state(
    optimization_matrix: list, live_consumers: list, targets: dict, house_profile: dict
) -> list:
    """Thermal observability of the live consumers plus the heat storages."""
    baseline_targets = consumer_targets.resolve_historical_baseline_targets_kwh(
        matrix=optimization_matrix,
    )
    thermal_horizon = thermal_horizon_hours_from_slots(len(optimization_matrix))
    thermal_observability = thermal_targets.collect_thermal_observability(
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


def begin_recording(inputs: CycleInputs, current_soc, targets: dict):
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
