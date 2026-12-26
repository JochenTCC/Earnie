# simulation_engine.py
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

import pandas as pd
import config
from data import feed_in_prices
from data.backtesting_prices import BacktestingPriceResources
from house_config.import_cap import parse_import_cap
from optimizer.import_cap_report import SLOT_CAUSE_KEY, SLOT_LIMIT_KEY
from optimizer.slot_duration import wall_hours_from_slots
from optimizer import (  # noqa: F401  (simulate_horizon: patch target of the anchor_step facade)
    _calculate_step_cost_parts_from_row,
    simulate_horizon,
)
from simulation.backtesting_horizon import (
    geo_params_from_scenario,
    resolve_sunrise_book_step_for_scenario,
)
from simulation.horizon_mode import (
    BACKTESTING_STEP_HOURS,
    DEFAULT_HORIZON_MODE,
    SUNRISE_WINDOW,
    parse_horizon_mode,
)
from optimizer.cbc_solver import (
    reset_cbc_gap_rel_override,
    reset_cbc_strict_time_limit_override,
    reset_milp_solver_override,
    set_cbc_gap_rel_override,
    set_cbc_strict_time_limit_override,
    set_milp_solver_override,
)
from optimizer.cbc_events import (
    begin_cbc_event_collection,
    clear_cbc_milp_context,
    count_cbc_events,
    list_cbc_events,
    set_cbc_milp_context,
    take_cbc_events,
)
from simulation.backtesting_snapshots import build_window_snapshot


from simulation.historical_cache import HistoricalDataCache, _hour_hold_reindex
from simulation.matrix_builder import (
    build_historical_matrix_for_slots,
    build_historical_window_matrix,
    build_sunrise_window_matrix,
    collect_imported_pv_scenario_meta,
    scenario_uses_imported_pv,
    _imported_pv_kw_for_slots,
    _pricing_kwargs_from_scenario,
)
from simulation.reference_costs import (
    HISTORICAL_REFERENCE_ID,
    RUN_END_SOC_ATTR,
    SCENARIO_REFERENCE_PREFIX,
    build_per_scenario_reference_costs,
    compute_historical_reference_costs,
    is_scenario_reference_id,
    plan_per_scenario_reference_tasks,
    resolve_reference_hourly_load,
    scenario_reference_id,
    scenario_reference_label,
)
from simulation.plausibility import (
    CONSUMPTION_TOLERANCE_KWH,
    CONSUMPTION_TOLERANCE_REL,
    PlausibilityReport,
    PlausibilityResult,
    print_plausibility_report,
    validate_window_consumption,
    _consumption_within_tolerance,
    _plausibility_reference_values,
    _standby_kwh_in_rows,
)
from simulation.anchor_step import (
    _apply_backtesting_step,
    _hour_cost_parts_without_optimization,
    _hour_cost_without_optimization,
    _simulate_anchor_step,
    _stash_sunrise_full_horizon_flex,
    import_peaks_after_window,
    hp_store_levels_after_window,
    rod_store_levels_after_window,
)
from simulation.engine_scenario import (  # noqa: F401  (re-exported)
    _brutto_prices_for_slots,
    _charging_schedule_consumer,
    _consumption_kw_columns_from_chart_rows,
    _critical_snapshot_kind,
    _flexible_consumers_from_scenario,
    _scenario_to_battery_params,
    flex_consumers_for_backtesting_scenario,
    flex_consumers_from_snapshot,
    resolved_flexible_consumers,
    scenario_ev_wallbox_lines,
)

logger = logging.getLogger(__name__)

# SE result attribute: D9 lines "car → wallbox" of the run (multi-EV M4).
EV_WALLBOX_ATTR = "ev_wallbox_assignment"











def _ready_hour_for_date(target_date: date) -> int:
    """ready_by_hour am Fenster-Ende (Wochentag/Wochenende des Abfahrtstags)."""
    consumer = _charging_schedule_consumer()
    if not consumer:
        return 0
    sched = consumer["charging_schedule"]
    day_key = "weekend" if target_date.weekday() >= 5 else "weekday"
    day_sched = sched.get(day_key, {})
    return int(day_sched.get("ready_by_hour", 0)) % 24


def window_anchor_for_date(target_date: date) -> datetime:
    """
    Endzeitpunkt des 24h-Optimierungsfensters.
    Mit E-Auto-Ladeplan: ready_by_hour am Abfahrtstag (z. B. 07:00).
    Ohne Ladeplan: Mitternacht des Folgetags (= Kalendertag 00–23 Uhr).
    """
    if _charging_schedule_consumer():
        ready_h = _ready_hour_for_date(target_date)
        return datetime.combine(target_date, time(hour=ready_h))
    return datetime.combine(target_date + timedelta(days=1), time(0))


def window_slot_datetimes(anchor: datetime) -> list[datetime]:
    """24 wall-clock hours before anchor as QH slots (anchor exclusive)."""
    from optimizer.slot_duration import DEFAULT_DT_H, slots_for_wall_hours

    start = anchor - timedelta(hours=24)
    n = slots_for_wall_hours(24.0, DEFAULT_DT_H)
    step = timedelta(hours=DEFAULT_DT_H)
    return [start + step * i for i in range(n)]






def list_simulation_anchors(
    start: pd.Timestamp,
    end: pd.Timestamp,
    cache: HistoricalDataCache,
) -> list[datetime]:
    """Fertigstellungs-Anker im Simulationszeitraum (je Kalendertag ein 24h-Fenster)."""
    cache.load()
    anchors: list[datetime] = []
    for day in pd.date_range(start.normalize(), end.normalize(), freq="D"):
        anchor = window_anchor_for_date(day.date())
        slots = window_slot_datetimes(anchor)
        _, _, total_load, _ = cache.get_window_consumption(slots)
        if sum(total_load) <= 0:
            continue
        anchors.append(anchor)
    return anchors


def list_sunrise_step_anchors(
    start: pd.Timestamp,
    end: pd.Timestamp,
    cache: HistoricalDataCache,
    scenario_params: dict,
) -> list[datetime]:
    """
    ready_by anchors whose sunrise books chain over ``[start 00:00, end+1 00:00)``.

    A sunrise book ends at the sunrise of its anchor's calendar date
    (``resolve_ready_by_sunrise_step``), so the chain needs the anchors dated
    ``start`` … ``end+1``: the first book starts at SA(start−1), the last ends at
    SA(end+1); the spill outside the period is clipped when the log is written.
    Books without logged load are skipped, as in ``list_simulation_anchors``.
    """
    from simulation.backtesting_horizon import naive_backtesting_slot

    cache.load()
    first_day = start.normalize().date()
    last_day = (end.normalize() + pd.Timedelta(days=1)).date()
    anchors: list[datetime] = []
    for day in pd.date_range(first_day - timedelta(days=1), last_day, freq="D"):
        anchor = window_anchor_for_date(day.date())
        if not first_day <= anchor.date() <= last_day:
            continue
        step = resolve_sunrise_book_step_for_scenario(anchor, scenario_params)
        book_slots = [naive_backtesting_slot(slot) for slot in step.book_slots]
        _, _, total_load, _ = cache.get_window_consumption(book_slots)
        if sum(total_load) <= 0:
            continue
        anchors.append(anchor)
    return anchors


def _assert_unique_book_slots(timestamps: list[datetime]) -> None:
    """Sunrise books chain without overlap; a repeated slot means double booking."""
    from simulation.backtesting_horizon import naive_backtesting_slot

    seen: set[datetime] = set()
    duplicates: list[str] = []
    for ts in timestamps:
        slot = naive_backtesting_slot(ts)
        if slot in seen:
            duplicates.append(slot.isoformat())
        seen.add(slot)
    if duplicates:
        raise ValueError(
            f"Sunrise-Backtesting: {len(duplicates)} Slots doppelt gebucht, z. B. "
            + ", ".join(duplicates[:5])
        )






@dataclass(frozen=True)
class _SimulationRunInit:
    """Szenario-abgeleitete Laufparameter und die aktiven Solver-Overrides."""

    battery_params: dict | list[dict]
    flexible_consumers: list
    feed_in_settings: feed_in_prices.FeedInSettings
    total_hours: float
    solver_tokens: tuple


@dataclass(frozen=True)
class _AnchorRunConfig:
    """Über alle Fenster konstante Eingaben eines ``run_simulation``-Laufs."""

    horizon_mode: str
    cache: HistoricalDataCache
    prices_df: pd.DataFrame
    scenario_params: dict
    battery_params: dict | list[dict]
    feed_in_settings: feed_in_prices.FeedInSettings
    price_resources: BacktestingPriceResources | None
    scenario_id: str | None
    collect_cbc: bool
    snapshot_collector: list[dict] | None
    forecast_planner: object | None = None


class _AnchorStepResult(NamedTuple):
    """Ergebnis eines Anker-Fensters aus ``_simulate_anchor_step``."""

    chart_rows: list[dict]
    matrix: list[dict]
    meta: dict
    sim_soc: float
    chart_rows_full: list[dict] | None
    matrix_full: list[dict] | None
    sunrise_soc_min_index: int | None


def _total_simulation_hours(
    anchors: list[datetime],
    scenario_params: dict,
    horizon_mode: str,
) -> float:
    """Fortschritts-Gesamtstunden: Sunrise-Buchungsschritte bzw. 24h je Anker."""
    if horizon_mode != SUNRISE_WINDOW:
        return len(anchors) * BACKTESTING_STEP_HOURS
    return wall_hours_from_slots(
        sum(
            resolve_sunrise_book_step_for_scenario(anchor, scenario_params).book_hours
            for anchor in anchors
        )
    )


def _init_simulation_run(
    anchors: list[datetime],
    scenario_params: dict,
    horizon_mode: str,
) -> _SimulationRunInit:
    """Batterie-/Flex-Parameter, CBC-Overrides und Fortschrittsbasis des Laufs."""
    battery_params = _scenario_to_battery_params(scenario_params)
    flexible_consumers = _flexible_consumers_from_scenario(scenario_params)
    feed_in_settings = config.get_backtesting_feed_in_settings(
        runtime_override=scenario_params
    )
    gap_token = set_cbc_gap_rel_override(config.get_backtesting_cbc_gap_rel())
    limit_token = set_cbc_strict_time_limit_override(
        config.get_backtesting_cbc_strict_time_limit_sec()
    )
    solver_token = set_milp_solver_override(config.get_backtesting_milp_solver())
    return _SimulationRunInit(
        battery_params=battery_params,
        flexible_consumers=flexible_consumers,
        feed_in_settings=feed_in_settings,
        total_hours=_total_simulation_hours(anchors, scenario_params, horizon_mode),
        solver_tokens=(gap_token, limit_token, solver_token),
    )


def _reset_simulation_run(solver_tokens: tuple) -> None:
    """Setzt die für den Lauf gesetzten CBC-/Solver-Overrides zurück."""
    gap_token, limit_token, solver_token = solver_tokens
    reset_cbc_gap_rel_override(gap_token)
    reset_cbc_strict_time_limit_override(limit_token)
    reset_milp_solver_override(solver_token)


def _collect_critical_snapshot(
    cfg: _AnchorRunConfig,
    anchor: datetime,
    step: _AnchorStepResult,
    *,
    events_before: int,
    plausibility_ok: bool,
    window_initial_soc: float,
) -> None:
    """Hängt bei Toleranzverletzung oder neuem CBC-Event einen Fenster-Snapshot an."""
    events_after = count_cbc_events() if cfg.collect_cbc else 0
    new_cbc_events = (
        list_cbc_events()[events_before:events_after]
        if cfg.collect_cbc and events_after > events_before
        else []
    )
    if plausibility_ok and not new_cbc_events:
        return
    cfg.snapshot_collector.append(
        build_window_snapshot(
            window_anchor=anchor,
            scenario_id=cfg.scenario_id,
            horizon_mode=cfg.horizon_mode,
            kind=_critical_snapshot_kind(plausibility_ok, new_cbc_events),
            initial_soc=window_initial_soc,
            meta=step.meta,
            chart_rows_24h=step.chart_rows,
            matrix_24h=step.matrix,
            chart_rows_full=step.chart_rows_full,
            matrix_full=step.matrix_full,
            sunrise_soc_min_index=step.sunrise_soc_min_index,
            scenario_params=cfg.scenario_params,
            battery_params=cfg.battery_params,
        )
    )


def _process_anchor_window(
    cfg: _AnchorRunConfig,
    anchor: datetime,
    sim_soc: float,
    hours_done: int,
    plausibility: PlausibilityReport,
    rod_store_kwh: dict[str, float],
    import_peak_by_month: dict[str, float],
    hp_store_kwh: dict[str, float],
) -> _AnchorStepResult:
    """Simuliert ein Anker-Fenster inkl. Plausibilitätsprüfung und Snapshot-Sammlung."""
    if cfg.collect_cbc:
        set_cbc_milp_context(window_anchor=pd.Timestamp(anchor).isoformat())
    window_initial_soc = sim_soc
    events_before = count_cbc_events() if cfg.collect_cbc else 0
    collect_snapshots = (
        cfg.snapshot_collector is not None and cfg.scenario_id is not None
    )
    step = _AnchorStepResult(
        *_simulate_anchor_step(
            anchor,
            sim_soc,
            horizon_mode=cfg.horizon_mode,
            cache=cfg.cache,
            prices_df=cfg.prices_df,
            scenario_params=cfg.scenario_params,
            battery_params=cfg.battery_params,
            feed_in_settings=cfg.feed_in_settings,
            hours_done=hours_done,
            collect_cbc=cfg.collect_cbc,
            price_resources=cfg.price_resources,
            collect_full_horizon=collect_snapshots,
            forecast_planner=cfg.forecast_planner,
            rod_store_kwh=rod_store_kwh,
            import_peak_by_month=import_peak_by_month,
            hp_store_kwh=hp_store_kwh,
        )
    )
    if cfg.collect_cbc:
        set_cbc_milp_context(
            consumer_targets_kwh=dict(step.meta["consumer_daily_targets_kwh"]),
        )
    if isinstance(cfg.battery_params, list):
        step.meta["standby_power_kw"] = float(
            sum(float(b.get("standby_power_kw") or 0.0) for b in cfg.battery_params)
        )
    else:
        step.meta["standby_power_kw"] = float(
            cfg.battery_params.get("standby_power_kw") or 0.0
        )
    plausibility_result = validate_window_consumption(step.chart_rows, step.meta)
    plausibility.add(plausibility_result)
    if collect_snapshots:
        _collect_critical_snapshot(
            cfg,
            anchor,
            step,
            events_before=events_before,
            plausibility_ok=plausibility_result.ok,
            window_initial_soc=window_initial_soc,
        )
    return step


def _finalize_simulation_result(
    all_chart_rows: list[dict],
    all_timestamps: list[datetime],
    flexible_consumers: list,
) -> pd.DataFrame:
    """Baut das Ergebnis-DataFrame (Verbrauch, Kosten, SoC, Steuerbefehl) des Laufs."""
    consumption_columns = _consumption_kw_columns_from_chart_rows(
        all_chart_rows,
        flexible_consumers,
    )
    cost_parts = [
        _calculate_step_cost_parts_from_row(row) for row in all_chart_rows
    ]
    df_res = pd.DataFrame(
        {
            **consumption_columns,
            "sim_cost": [parts[2] for parts in cost_parts],
            "import_cost_eur": [parts[0] for parts in cost_parts],
            "export_earn_eur": [parts[1] for parts in cost_parts],
            "import_kwh": [parts[3] for parts in cost_parts],
            "export_kwh": [parts[4] for parts in cost_parts],
            "k_act": [
                float(row["Strompreis (Cent/kWh)"]) for row in all_chart_rows
            ],
            "k_push_act": [
                float(row["Einspeisevergütung (Cent/kWh)"])
                if "Einspeisevergütung (Cent/kWh)" in row
                else float("nan")
                for row in all_chart_rows
            ],
            "pv_kw": [float(row["PV-Prognose (kW)"]) for row in all_chart_rows],
            "sim_soc": [row["Simulierter SoC (%)"] for row in all_chart_rows],
            "batt_action_kw": [row["Geplante Batterie-Aktion (kW)"] for row in all_chart_rows],
            "steuerbefehl": [row["Steuerbefehl"] for row in all_chart_rows],
        },
        index=pd.DatetimeIndex(all_timestamps),
    )
    df_res.index.name = "ts"
    if any(SLOT_LIMIT_KEY in row for row in all_chart_rows):
        # Planned with an import cap: the plan's limit and cause per booked slot (P6c).
        df_res[SLOT_LIMIT_KEY] = [row.get(SLOT_LIMIT_KEY, float("nan")) for row in all_chart_rows]
        df_res[SLOT_CAUSE_KEY] = [row.get(SLOT_CAUSE_KEY) for row in all_chart_rows]
    return df_res


def run_simulation(
    start: pd.Timestamp,
    end: pd.Timestamp,
    scenario_params: dict,
    prices_df: pd.DataFrame,
    cache: HistoricalDataCache | None = None,
    initial_soc: float = 50.0,
    on_progress=None,
    scenario_id: str | None = None,
    horizon_mode: str = DEFAULT_HORIZON_MODE,
    price_resources: BacktestingPriceResources | None = None,
    snapshot_collector: list[dict] | None = None,
    plan_forecast: tuple[str, ...] | None = None,
) -> tuple[pd.DataFrame, PlausibilityReport, list[dict]]:
    """
    Simuliert historische Verbrauchsdaten mit Flex-Optimierung.

    horizon_mode:
      - fixed_24h: [Anker−24h, Anker), SOC frei am Fensterende (E-Auto-Anker)
      - sunrise_window: lückenlose Sonnenaufgang-Kette, je Tag start…end+1 Book
        [SA₁, SA₂) aus MILP SA₀→SA₂; SoC-Kette an den Sonnenaufgängen

    plan_forecast: Forecast-Modus (internal doc ``se-forecast-mode``), die genannten Eingaben
    plant der MILP auf Prognosen, gebucht wird immer auf Ist-Werten. ``price_resources`` wirken
    dann nur auf den Plan. ``None`` = Plan und Buchung auf derselben Matrix.
    """
    horizon_mode = parse_horizon_mode(horizon_mode)
    if horizon_mode == SUNRISE_WINDOW:
        geo_params_from_scenario(scenario_params)

    cache = cache or HistoricalDataCache()
    cache.load()

    anchors = _simulation_run_anchors(start, end, cache, scenario_params, horizon_mode)
    init = _init_simulation_run(anchors, scenario_params, horizon_mode)
    forecast_planner = None
    if plan_forecast is not None:
        forecast_planner = _build_forecast_planner(
            plan_forecast,
            horizon_mode=horizon_mode,
            scenario_params=scenario_params,
            cache=cache,
            prices_df=prices_df,
            feed_in_settings=init.feed_in_settings,
            price_resources=price_resources,
        )
        price_resources = None

    plausibility = PlausibilityReport()
    collect_cbc = scenario_id is not None
    if collect_cbc:
        begin_cbc_event_collection()
        set_cbc_milp_context(scenario_id=scenario_id)

    cfg = _AnchorRunConfig(
        horizon_mode=horizon_mode,
        cache=cache,
        prices_df=prices_df,
        scenario_params=scenario_params,
        battery_params=init.battery_params,
        feed_in_settings=init.feed_in_settings,
        price_resources=price_resources,
        scenario_id=scenario_id,
        collect_cbc=collect_cbc,
        snapshot_collector=snapshot_collector,
        forecast_planner=forecast_planner,
    )
    try:
        all_chart_rows, all_timestamps, sim_soc = _run_anchor_loop(
            cfg, anchors, init, initial_soc, plausibility, on_progress
        )
    finally:
        _reset_simulation_run(init.solver_tokens)
        if collect_cbc:
            clear_cbc_milp_context()

    if horizon_mode == SUNRISE_WINDOW:
        _assert_unique_book_slots(all_timestamps)
    df_res = _finalize_simulation_result(
        all_chart_rows, all_timestamps, init.flexible_consumers
    )
    _attach_run_attrs(df_res, sim_soc, scenario_params)
    cbc_events = take_cbc_events() if collect_cbc else []
    return df_res, plausibility, cbc_events


def _simulation_run_anchors(
    start: pd.Timestamp,
    end: pd.Timestamp,
    cache: HistoricalDataCache,
    scenario_params: dict,
    horizon_mode: str,
) -> list:
    """Anker des Laufs je Horizont-Modus; ohne Verbrauchsfenster ein ValueError."""
    if horizon_mode == SUNRISE_WINDOW:
        anchors = list_sunrise_step_anchors(start, end, cache, scenario_params)
    else:
        anchors = list_simulation_anchors(start, end, cache)
    if not anchors:
        raise ValueError(
            f"Keine historischen Verbrauchsfenster zwischen {start.date()} und {end.date()}."
        )
    return anchors


def _build_forecast_planner(
    plan_forecast: tuple[str, ...],
    *,
    horizon_mode: str,
    scenario_params: dict,
    cache: HistoricalDataCache,
    prices_df: pd.DataFrame,
    feed_in_settings,
    price_resources: BacktestingPriceResources | None,
):
    """Forecast-Planer (nur im Sonnenaufgang-Modus)."""
    if horizon_mode != SUNRISE_WINDOW:
        raise ValueError(f"Forecast-Modus erfordert horizon_mode={SUNRISE_WINDOW}.")
    from simulation.forecast_mode import ForecastPlanner

    return ForecastPlanner(
        plan_forecast,
        scenario_params=scenario_params,
        cache=cache,
        prices_df=prices_df,
        feed_in_settings=feed_in_settings,
        price_resources=price_resources,
    )


def _run_anchor_loop(
    cfg: _AnchorRunConfig,
    anchors: list,
    init,
    initial_soc: float,
    plausibility: PlausibilityReport,
    on_progress,
) -> tuple[list[dict], list[datetime], float]:
    """Simuliert alle Anker-Fenster nacheinander; SoC und Speicherstände laufen mit."""
    scenario_params = cfg.scenario_params
    hours_done = 0
    sim_soc = initial_soc
    rod_store_kwh: dict[str, float] = {}
    hp_store_kwh: dict[str, float] = {}
    plans_with_import_cap = parse_import_cap(scenario_params) is not None
    import_peak_by_month: dict[str, float] = {}
    all_chart_rows: list[dict] = []
    all_timestamps: list[datetime] = []
    for anchor in anchors:
        step = _process_anchor_window(
            cfg, anchor, sim_soc, hours_done, plausibility, rod_store_kwh, import_peak_by_month,
            hp_store_kwh,
        )
        sim_soc = step.sim_soc
        rod_store_kwh = rod_store_levels_after_window(
            step.matrix, step.chart_rows, init.flexible_consumers, scenario_params, rod_store_kwh
        )
        hp_store_kwh = hp_store_levels_after_window(
            step.matrix, step.chart_rows, init.flexible_consumers, scenario_params, hp_store_kwh
        )
        if plans_with_import_cap:
            import_peak_by_month = import_peaks_after_window(step.chart_rows, import_peak_by_month)
        all_chart_rows.extend(step.chart_rows)
        all_timestamps.extend(row["slot_datetime"] for row in step.matrix)

        hours_done += len(step.chart_rows)
        if on_progress is not None:
            on_progress(wall_hours_from_slots(hours_done), init.total_hours)
    return all_chart_rows, all_timestamps, sim_soc


def _attach_run_attrs(df_res: pd.DataFrame, sim_soc: float, scenario_params: dict) -> None:
    """End-SoC und Wallbox-Zuordnung als DataFrame-Attribute des Laufs."""
    df_res.attrs[RUN_END_SOC_ATTR] = float(sim_soc)
    ev_lines = scenario_ev_wallbox_lines(scenario_params)
    if ev_lines:
        # D9: which car charged where (multi-EV M4); the same for the whole run.
        df_res.attrs[EV_WALLBOX_ATTR] = ev_lines
        logger.info("Simulation: Wallbox-Zuordnung (D9): %s", "; ".join(ev_lines))


# Re-Exports für API-Stabilität (from simulation.engine import ...)
__all__ = [
    "CONSUMPTION_TOLERANCE_KWH",
    "CONSUMPTION_TOLERANCE_REL",
    "HISTORICAL_REFERENCE_ID",
    "HistoricalDataCache",
    "PlausibilityReport",
    "PlausibilityResult",
    "SCENARIO_REFERENCE_PREFIX",
    "_apply_backtesting_step",
    "_brutto_prices_for_slots",
    "_charging_schedule_consumer",
    "_consumption_kw_columns_from_chart_rows",
    "_consumption_within_tolerance",
    "_critical_snapshot_kind",
    "_flexible_consumers_from_scenario",
    "_hour_cost_parts_without_optimization",
    "_hour_cost_without_optimization",
    "_hour_hold_reindex",
    "_imported_pv_kw_for_slots",
    "_plausibility_reference_values",
    "_pricing_kwargs_from_scenario",
    "_ready_hour_for_date",
    "_scenario_to_battery_params",
    "_simulate_anchor_step",
    "_standby_kwh_in_rows",
    "_stash_sunrise_full_horizon_flex",
    "build_historical_matrix_for_slots",
    "build_historical_window_matrix",
    "build_per_scenario_reference_costs",
    "build_sunrise_window_matrix",
    "collect_imported_pv_scenario_meta",
    "compute_historical_reference_costs",
    "flex_consumers_for_backtesting_scenario",
    "flex_consumers_from_snapshot",
    "is_scenario_reference_id",
    "list_simulation_anchors",
    "list_sunrise_step_anchors",
    "plan_per_scenario_reference_tasks",
    "print_plausibility_report",
    "resolve_reference_hourly_load",
    "resolved_flexible_consumers",
    "run_simulation",
    "scenario_reference_id",
    "scenario_reference_label",
    "scenario_uses_imported_pv",
    "validate_window_consumption",
    "window_anchor_for_date",
    "window_slot_datetimes",
]
