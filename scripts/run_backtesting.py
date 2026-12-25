# scripts/run_backtesting.py
import os
import sys

if __name__ == "__main__":
    # Nur im Backtesting-Prozess — nicht beim Import aus der Streamlit-UI setzen.
    os.environ["EARNIE_OFFLINE"] = "1"

import argparse
import json
import logging
import math
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from runtime_store.config_load import load_config_or_exit
from simulation.run_exit_codes import aborted_exit

try:
    config = load_config_or_exit()
except SystemExit as _config_abort:
    # As a process: a config that does not load or a pending migration is an abort (exit 2).
    # Imported (UI, other scripts): unchanged.
    if __name__ == "__main__":
        raise aborted_exit(_config_abort) from None
    raise
import logger_config
from data import profile_manager
from simulation.backtesting_log import save_backtesting_log
from simulation.backtesting_log import build_critical_cases, summarize_critical_cases
from simulation.booked_consumption import booked_consumption_by_result
from simulation.engine_scenario import scenario_standby_power_kw
from simulation.backtesting_horizon import BOOK_PERIOD_KEY
from simulation.period_clip import clip_results_map_to_period
from simulation.reference_costs import reference_standby_power_kw
from house_config.import_cap import parse_import_cap
from simulation.capacity_charge import capacity_by_result, check_capacity_coverage
from simulation.monthly_fees import fee_breakdowns_by_result_id
from simulation.se_invoice_markdown import write_se_invoices
from data.data_loader import resolve_simulation_window
from data.tared_market_range import load_market_prices
from data.backtesting_prices import (
    MISSING_PRICE_STRATEGY_FORECAST,
    PRICE_STRATEGY_PERFECT,
    VALID_PRICE_STRATEGIES,
    load_price_resources,
    parse_price_strategy,
)
from house_config.entity_resolution import strip_assets_for_reference
from simulation.engine import (
    HISTORICAL_REFERENCE_ID,
    HistoricalDataCache,
    compute_historical_reference_costs,
    list_simulation_anchors,
    list_sunrise_step_anchors,
    print_plausibility_report,
    run_simulation,
    window_anchor_for_date,
    window_slot_datetimes,
)
from simulation.reference_costs import LADDER_L2
from simulation.forecast_mode import PLAN_PRICE, parse_plan_forecast
from simulation.reference_dedup import fill_rebooked_results
from simulation.reference_ladder import (
    LadderReferenceSpec,
    compute_ladder_reference,
    ladder_soc_correction,
    rule_share,
)
from simulation.reference_selection import (
    DEFAULT_REFERENCES,
    NO_REFERENCES,
    SELECTABLE_REFERENCES,
    format_references,
    parse_references,
    plan_references,
)
from simulation.backtesting_progress import (
    EXIT_CANCELLED,
    BacktestingCancelled,
    clear_progress_dir,
    ordered_backtesting_result_ids,
    prepare_progress_dir,
    reorder_results_by_ids,
    clear_cancel_request,
    request_cancel,
    worker_cancel_requested,
    worker_progress_path,
)
from simulation.horizon_mode import (
    DEFAULT_HORIZON_MODE,
    FIXED_24H,
    SUNRISE_WINDOW,
    parse_horizon_mode,
)

from simulation.backtesting_labels import BACKTESTING_YEAR, HISTORICAL_REFERENCE_LABEL


def backtesting_base_year() -> int:
    """Calendar year for --start-month/--end-month: year of cons_data max."""
    _, data_max = profile_manager.get_cons_data_date_bounds()
    if data_max is not None:
        return data_max.year
    return int(pd.Timestamp.now().year)


def _month_arg_help() -> str:
    return f"Monatsnummer 1–12 (Basisjahr {backtesting_base_year()}) oder JJJJ-MM"


def _format_month_period(start: pd.Timestamp, end: pd.Timestamp) -> str:
    if start.month == end.month and start.year == end.year:
        return f"Monat {start.month}/{start.year}"
    return f"Monat {start.month}–{end.month}/{start.year}"


def calendar_window_anchors(
    start: pd.Timestamp,
    end: pd.Timestamp,
    horizon_mode: str,
) -> dict[str, str]:
    """Calendar date → window anchor of this run (``window_anchor_for_date``).

    Saved in the log, so the SE calendar maps its days as the run did, not as a later
    charging plan would. Sunrise covers the dates of ``list_sunrise_step_anchors``.
    """
    first = start.normalize()
    last = end.normalize()
    if horizon_mode == SUNRISE_WINDOW:
        days = pd.date_range(first - pd.Timedelta(days=1), last + pd.Timedelta(days=1), freq="D")
        allowed = (first.date(), (last + pd.Timedelta(days=1)).date())
    else:
        days = pd.date_range(first, last, freq="D")
        allowed = None
    anchors: dict[str, str] = {}
    for day in days:
        anchor = window_anchor_for_date(day.date())
        if allowed is not None and not allowed[0] <= anchor.date() <= allowed[1]:
            continue
        anchors[day.date().isoformat()] = anchor.isoformat()
    return anchors


def _parse_month(value: str) -> pd.Timestamp:
    """Parst ``JJJJ-MM`` oder eine Monatsnummer 1–12 (dann im cons_data-Basisjahr)."""
    text = value.strip()
    year_text, dash, month_text = text.partition("-")
    try:
        year = int(year_text) if dash else None
        month = int(month_text) if dash else int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Ungültiger Monat '{value}'. Erwartet wird {_month_arg_help()}."
        ) from exc
    if not 1 <= month <= 12:
        raise argparse.ArgumentTypeError(
            f"Monat muss zwischen 1 und 12 liegen, nicht {value}."
        )
    return pd.Timestamp(backtesting_base_year() if year is None else year, month, 1)


def resolve_backtesting_window(
    start_month: pd.Timestamp | None,
    end_month: pd.Timestamp | None,
    range_mode: str = "last_12_months",
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Ermittelt Start/Ende für die Simulation.
    Mit start_month/end_month: erster Tag des Startmonats bis letzter Tag des Endmonats.
    Ohne Angabe: month-aligned Fenster aus cons_data (resolve_simulation_window).
    """
    if start_month is None and end_month is None:
        return resolve_simulation_window(range_mode)

    if start_month is None or end_month is None:
        raise SystemExit(
            "Bitte --start-month und --end-month gemeinsam angeben "
            f"({_month_arg_help()})."
        )

    start = start_month.normalize()
    end = (end_month + pd.offsets.MonthEnd(0)).normalize()

    if start > end:
        raise SystemExit(
            f"Startmonat ({start.month}) darf nicht nach Endmonat ({end_month.month}) liegen."
        )

    today = pd.Timestamp.now().normalize()
    end = min(end, today)

    from data.cons_data_season_mirror import is_season_mirror_enabled

    if is_season_mirror_enabled():
        if start > end:
            raise SystemExit(
                "Kein gültiger Monatszeitraum für Season-Mirror "
                "(Start nach Ende bzw. nach heute)."
            )
        return start, end

    lox_min, lox_max = profile_manager.get_cons_data_date_bounds()
    if lox_min is not None:
        start = max(start, pd.Timestamp(lox_min))
    if lox_max is not None:
        end = min(end, pd.Timestamp(lox_max))

    if start > end:
        raise SystemExit(
            "Kein gültiger Schnitt zwischen gewähltem Monatszeitraum "
            "und verfügbaren cons_data."
        )

    return start, end


# Days of prices before the period start for perfect foresight (first window plans from SA₀).
PERFECT_PRICE_LOOKBACK_DAYS = 3
# Upper bound of the local sunrise hour (SA₂) for the price load end.
LATEST_SUNRISE_HOUR = 12


def _price_load_window(
    start: pd.Timestamp,
    end: pd.Timestamp,
    price_strategy: str,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Preisabruf: Lookback für Spiegelung/Prognose, plus der Tag nach dem Ende.

    Auch Perfect Foresight lädt Tage vor dem Start: das erste Sunrise-Fenster plant ab SA₀,
    bis etwa zwei Tage vor dem Periodenstart. Die Preissperre der Standard-Regeln rangiert
    am letzten Nachmittag auch den dann veröffentlichten Folgetag (Spec
    ``rule-based-reference.md`` § 4.2). The last window plans to SA₂ (sunrise on that day,
    before noon) plus the look-ahead, so a look-ahead past noon needs the days after it too.
    """
    from optimizer.milp_horizon_extras import lookahead_hours

    extra_days = max(0, math.ceil((lookahead_hours() - (24 - LATEST_SUNRISE_HOUR)) / 24))
    load_end = end + pd.Timedelta(days=1 + extra_days)
    if price_strategy == PRICE_STRATEGY_PERFECT:
        return (start - pd.Timedelta(days=PERFECT_PRICE_LOOKBACK_DAYS)).normalize(), load_end
    from data.market_prices import MAX_MIRROR_LOOKBACK_DAYS

    load_start = (start - pd.Timedelta(days=MAX_MIRROR_LOOKBACK_DAYS + 1)).normalize()
    return load_start, load_end


def scenarios_for_period(
    scenarios: dict[str, dict],
    start: pd.Timestamp,
    end: pd.Timestamp,
    horizon_mode: str,
) -> dict[str, dict]:
    """First / last sunrise book reach over the period edges: book only the in-period part.

    See ``BOOK_PERIOD_KEY``; this way no clip shifts energy.
    """
    if horizon_mode != SUNRISE_WINDOW:
        return scenarios
    book_period = (
        start.normalize().to_pydatetime(),
        (end.normalize() + pd.Timedelta(days=1)).to_pydatetime(),
    )
    return {
        scenario_id: {**params, BOOK_PERIOD_KEY: book_period}
        for scenario_id, params in scenarios.items()
    }


def _selected_scenarios(scenarios: dict[str, dict], selected: list[str] | None) -> dict[str, dict]:
    if not selected:
        return scenarios
    unknown = [sid for sid in selected if sid not in scenarios]
    if unknown:
        raise SystemExit(
            f"Unbekanntes Szenario: {', '.join(unknown)}. Vorhanden: {', '.join(scenarios)}."
        )
    return {sid: scenarios[sid] for sid in dict.fromkeys(selected)}


def load_run_prices(
    load_start: pd.Timestamp,
    load_end: pd.Timestamp,
    sim_cfg: dict,
    live_params: dict | None,
) -> pd.DataFrame:
    return load_market_prices(
        load_start,
        load_end,
        sim_cfg,
        timeout=config.get_global_timeout(default=30),
        market_zone=live_params.get("market_zone") if live_params is not None else None,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Backtesting der Energie-Optimierung auf historischen Loxone-Daten.",
    )
    parser.add_argument(
        "--references",
        default=format_references(DEFAULT_REFERENCES),
        metavar="LISTE",
        help=(
            f"Referenzen neben den Szenarien, kommagetrennt aus {','.join(SELECTABLE_REFERENCES)} "
            f"oder {NO_REFERENCES}: historical = Live ohne PV und Speicher, l0 = Referenz ohne "
            "Speicher je Szenario, l1 = Batterie im Eigenverbrauchsmodus je Szenario "
            f"(Standard: {format_references(DEFAULT_REFERENCES)})."
        ),
    )
    parser.add_argument(
        "--rule-reference",
        action="store_true",
        help=(
            "Standard-Regeln (L2) mitrechnen (Dev), dann laufen l0 und l1 immer mit. Die UI "
            "setzt das nur mit rule_reference in EARNIE_UI_MODES."
        ),
    )
    parser.add_argument(
        "--start-month",
        type=_parse_month,
        metavar="MONAT",
        help=f"Erster Monat der Simulation (inkl.). {_month_arg_help()}",
    )
    parser.add_argument(
        "--end-month",
        type=_parse_month,
        metavar="MONAT",
        help=f"Letzter Monat der Simulation (inkl.). {_month_arg_help()}",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        metavar="N",
        help="Parallele Worker für Szenario-Simulationen (Standard: 1, sequentiell).",
    )
    parser.add_argument(
        "--horizon-mode",
        choices=[FIXED_24H, SUNRISE_WINDOW],
        default=DEFAULT_HORIZON_MODE,
        help=(
            "Planungshorizont für die Optimierung: "
            f"'{SUNRISE_WINDOW}' (SA_0-->SA_2, SE-Standard, wie Live) oder "
            f"'{FIXED_24H}' (24h/E-Auto-Anker, Vergleich)."
        ),
    )
    parser.add_argument(
        "--log-file",
        metavar="PFAD",
        help=(
            "Zusätzliche UTF-8-Logdatei (empfohlen: backtesting_logs/lauf.log; "
            "nicht Shell-Umleitung unter Windows)."
        ),
    )
    parser.add_argument(
        "--price-strategy",
        choices=list(VALID_PRICE_STRATEGIES),
        default=PRICE_STRATEGY_PERFECT,
        help=(
            "Preise in der grünen Zone (nur sunrise_window): "
            "'perfect' = historischer Ist-Preis (Standard), "
            "'mirror' = Spiegelung, 'forecast' = OLS-Prognose."
        ),
    )
    parser.add_argument(
        "--plan-forecast",
        metavar="EINGABEN",
        help=(
            "Forecast-Modus (nur sunrise_window): der MILP plant diese Eingaben auf Prognosen, "
            "gebucht wird auf Ist-Werten. Kommagetrennt aus price, pv, load; 'price' braucht "
            "--price-strategy mirror|forecast. Leer = Plan auf Ist-Werten, gleiches Ergebnis wie "
            "ohne Schalter. Siehe docs/dev/se-forecast-mode.md."
        ),
    )
    parser.add_argument(
        "--feature-dataset",
        metavar="CSV",
        help="Training-CSV für price_strategy=forecast (Standard: neuestes data/cache/price_training_*.csv).",
    )
    parser.add_argument(
        "--forecast-model",
        metavar="JSON",
        help="OLS-Koeffizienten für price_strategy=forecast (Standard: market_prices.forecast_model_path).",
    )
    parser.add_argument(
        "--output-dir",
        metavar="PFAD",
        default=".",
        help="Zielordner für backtesting_log.json und backtesting.csv (Standard: .).",
    )
    parser.add_argument(
        "--progress-file",
        metavar="PFAD",
        help=(
            "Fortschrittsverzeichnis für UI (pro Worker eine JSON-Datei); "
            "Legacy: einzelne *.json-Datei → Sibling .backtesting_workers/."
        ),
    )
    parser.add_argument(
        "--scenario",
        action="append",
        metavar="ID",
        help="Nur dieses Szenario rechnen (mehrfach möglich; Standard: alle).",
    )
    parser.add_argument(
        "--allow-stale-cons-data",
        action="store_true",
        help=(
            "Backtest auch mit veralteten/nicht zur Konfiguration passenden Verbrauchsdaten "
            "starten (Standard: Abbruch, wie der gesperrte Start-Button in der UI)."
        ),
    )
    return parser


def _default_feature_dataset() -> Path:
    cache = Path("data/cache")
    candidates = sorted(cache.glob("price_training_*.csv"), key=lambda p: p.stat().st_mtime)
    if not candidates:
        raise SystemExit(
            "Kein price_training_*.csv in data/cache — "
            "python -m scripts.build_price_training_dataset ausführen."
        )
    return candidates[-1]


def _default_forecast_model() -> Path:
    from data.price_forecast_live import get_forecast_model_path

    return get_forecast_model_path()


def _resolve_price_paths(args) -> tuple[Path | None, Path | None]:
    strategy = parse_price_strategy(args.price_strategy)
    if strategy != MISSING_PRICE_STRATEGY_FORECAST:
        return None, None
    dataset = Path(args.feature_dataset) if args.feature_dataset else _default_feature_dataset()
    model = Path(args.forecast_model) if args.forecast_model else _default_forecast_model()
    return dataset, model


def _reference_feed_in_settings(scenario_params: dict | None):
    """Feed-in settings an L0 series books with: its scenario's, else the global ones."""
    if scenario_params is None:
        return config.get_backtesting_feed_in_settings()
    return config.get_backtesting_feed_in_settings(runtime_override=scenario_params)


def _run_reference_worker(
    ref_id: str,
    start_iso: str,
    end_iso: str,
    prices: pd.DataFrame,
    scenario_params: dict | None,
    progress_file: str | None,
    progress_label: str,
    worker_key: str,
    horizon_mode: str,
) -> tuple[str, pd.DataFrame]:
    """Top-Level-Worker für Referenzkosten (ProcessPoolExecutor, Windows spawn)."""
    from simulation.engine import compute_historical_reference_costs, HistoricalDataCache

    start = pd.Timestamp(start_iso)
    end = pd.Timestamp(end_iso)
    from data.cons_data_season_mirror import is_season_mirror_enabled

    mirror_window = (start, end) if is_season_mirror_enabled() else None
    cache = HistoricalDataCache(season_mirror_window=mirror_window)
    cache.load()
    ref_settings = _reference_feed_in_settings(scenario_params)
    worker_path = worker_progress_path(progress_file, worker_key)
    on_progress = (
        _make_progress_printer(
            progress_label,
            worker_path,
            phase="reference",
            result_id=ref_id,
        )
        if worker_path
        else None
    )
    df_result = compute_historical_reference_costs(
        start,
        end,
        prices,
        ref_settings,
        cache=cache,
        scenario_params=scenario_params,
        horizon_mode=horizon_mode,
        on_progress=on_progress,
    )
    return ref_id, df_result


def _run_ladder_worker(
    ref_id: str,
    step: str,
    start_iso: str,
    end_iso: str,
    prices: pd.DataFrame,
    scenario_params: dict,
    progress_file: str | None,
    progress_label: str,
    horizon_mode: str,
) -> tuple[str, pd.DataFrame, dict]:
    """Top-Level-Worker für L1 / L2 (ProcessPoolExecutor, Windows spawn)."""
    from data.cons_data_season_mirror import is_season_mirror_enabled

    start = pd.Timestamp(start_iso)
    end = pd.Timestamp(end_iso)
    mirror_window = (start, end) if is_season_mirror_enabled() else None
    cache = HistoricalDataCache(season_mirror_window=mirror_window)
    cache.load()
    worker_path = worker_progress_path(progress_file, ref_id)
    result = compute_ladder_reference(
        step,
        start,
        end,
        scenario_params,
        prices,
        cache,
        horizon_mode=horizon_mode,
        on_progress=(
            _make_progress_printer(
                progress_label, worker_path, phase="reference", result_id=ref_id
            )
            if worker_path
            else None
        ),
    )
    return ref_id, result.frame, result.report()


def _run_scenario_worker(
    name: str,
    params: dict,
    start_iso: str,
    end_iso: str,
    prices: pd.DataFrame,
    horizon_mode: str,
    price_strategy: str,
    feature_dataset_path: str | None,
    forecast_model_path: str | None,
    progress_file: str | None = None,
    progress_label: str | None = None,
    plan_forecast: tuple[str, ...] | None = None,
) -> tuple[str, pd.DataFrame, object, list[dict], list[dict]]:
    """Top-Level-Worker für ProcessPoolExecutor (Windows spawn)."""
    from pathlib import Path

    from simulation.engine import run_simulation, HistoricalDataCache

    start = pd.Timestamp(start_iso)
    end = pd.Timestamp(end_iso)
    from data.cons_data_season_mirror import is_season_mirror_enabled

    mirror_window = (start, end) if is_season_mirror_enabled() else None
    cache = HistoricalDataCache(season_mirror_window=mirror_window)
    cache.load()
    price_resources = load_price_resources(
        price_strategy,
        feature_dataset_path=Path(feature_dataset_path) if feature_dataset_path else None,
        forecast_model_path=Path(forecast_model_path) if forecast_model_path else None,
    )
    snapshots: list[dict] = []
    display = progress_label or name
    worker_path = worker_progress_path(progress_file, name)
    on_progress = (
        _make_progress_printer(display, worker_path, result_id=name)
        if worker_path
        else None
    )
    df_result, plausibility, cbc_events = run_simulation(
        start,
        end,
        params,
        prices,
        cache=cache,
        scenario_id=name,
        horizon_mode=horizon_mode,
        price_resources=price_resources,
        snapshot_collector=snapshots,
        on_progress=on_progress,
        plan_forecast=plan_forecast,
    )
    return name, df_result, plausibility, cbc_events, snapshots


def _run_parallel_backtesting(
    reference_specs: list[tuple[str, dict | None, str, str]],
    scenarios: dict[str, dict],
    labels: dict[str, str],
    start: pd.Timestamp,
    end: pd.Timestamp,
    prices: pd.DataFrame,
    workers: int,
    horizon_mode: str,
    price_strategy: str,
    feature_dataset_path: str | None,
    forecast_model_path: str | None,
    progress_file: str | None = None,
    *,
    ladder_specs: list[LadderReferenceSpec],
    plan_forecast: tuple[str, ...] | None = None,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, object],
    dict[str, list[dict]],
    list[dict],
    dict[str, dict],
]:
    ladder_report: dict[str, dict] = {}
    ref_results: dict[str, pd.DataFrame] = {}
    sim_results: dict[str, pd.DataFrame] = {}
    plausibility_by_scenario: dict[str, object] = {}
    cbc_events_by_scenario: dict[str, list[dict]] = {}
    window_snapshots: list[dict] = []
    start_iso = start.isoformat()
    end_iso = end.isoformat()

    ref_count = len(reference_specs) + len(ladder_specs)
    sim_count = len(scenarios)
    print(
        f"Parallele Berechnung: {ref_count} Referenz(en) + {sim_count} Szenarien "
        f"({workers} Worker)..."
    )
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures: dict = {}
        for ref_id, params, label, worker_key in reference_specs:
            futures[
                pool.submit(
                    _run_reference_worker,
                    ref_id,
                    start_iso,
                    end_iso,
                    prices,
                    dict(params) if params is not None else None,
                    progress_file,
                    label,
                    worker_key,
                    horizon_mode,
                )
            ] = ("ref", ref_id, label)
        for spec in ladder_specs:
            futures[
                pool.submit(
                    _run_ladder_worker,
                    spec.ref_id,
                    spec.step,
                    start_iso,
                    end_iso,
                    prices,
                    dict(spec.params),
                    progress_file,
                    spec.label,
                    horizon_mode,
                )
            ] = ("ladder", spec.ref_id, spec.label)
        for name, params in scenarios.items():
            futures[
                pool.submit(
                    _run_scenario_worker,
                    name,
                    dict(params),
                    start_iso,
                    end_iso,
                    prices,
                    horizon_mode,
                    price_strategy,
                    feature_dataset_path,
                    forecast_model_path,
                    progress_file,
                    labels.get(name, name),
                    plan_forecast,
                )
            ] = ("sim", name, labels.get(name, name))
        for future in as_completed(futures):
            kind, name, display = futures[future]
            try:
                if kind == "ref":
                    result_name, df_result = future.result()
                    ref_results[result_name] = df_result
                elif kind == "ladder":
                    result_name, df_result, report = future.result()
                    ref_results[result_name] = df_result
                    ladder_report[result_name] = report
                else:
                    result_name, df_result, plausibility, cbc_events, snapshots = (
                        future.result()
                    )
                    sim_results[result_name] = df_result
                    plausibility_by_scenario[result_name] = plausibility
                    cbc_events_by_scenario[result_name] = cbc_events
                    window_snapshots.extend(snapshots)
            except BacktestingCancelled:
                # The other workers see the same marker and stop at their next hour.
                pool.shutdown(wait=True, cancel_futures=True)
                raise
            except Exception as exc:
                # No log is written without this result: stop the others as a cancel does. The
                # waiting ones first, or a worker the marker stops would start the next.
                for waiting in futures:
                    waiting.cancel()
                if progress_file:
                    request_cancel(progress_file)
                pool.shutdown(wait=True, cancel_futures=True)
                clear_cancel_request(progress_file)
                raise RuntimeError(
                    f"{'Szenario' if kind == 'sim' else 'Referenz'} "
                    f"'{display}' ({name}) fehlgeschlagen: {exc}"
                ) from exc
            print(f"  Fertig: {display}")
    return (
        {**ref_results, **sim_results},
        plausibility_by_scenario,
        cbc_events_by_scenario,
        window_snapshots,
        ladder_report,
    )


_PROGRESS_WRITE_MIN_INTERVAL_SEC = 1.0
_PROGRESS_REPLACE_RETRIES = 3
_PROGRESS_REPLACE_RETRY_DELAY_SEC = 0.05


def _atomic_replace_unavailable(exc: OSError) -> bool:
    """True wenn tmp→Ziel nicht atomar ersetzt werden kann (Windows/SMB/UNC)."""
    if getattr(exc, "errno", None) in (13, 16):
        return True
    return getattr(exc, "winerror", None) == 5


def _write_progress_file(path: str | None, payload: dict) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        for attempt in range(_PROGRESS_REPLACE_RETRIES):
            try:
                tmp.write_text(content, encoding="utf-8")
                tmp.replace(target)  # NOSONAR pythonsecurity:S8707
                return
            except OSError as exc:
                if not _atomic_replace_unavailable(exc):
                    raise
                if attempt + 1 < _PROGRESS_REPLACE_RETRIES:
                    time.sleep(_PROGRESS_REPLACE_RETRY_DELAY_SEC)
                    continue
                target.write_text(content, encoding="utf-8")
                return
    finally:
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass


def _make_progress_printer(
    scenario_name: str,
    progress_file: str | None = None,
    *,
    phase: str = "simulation",
    result_id: str | None = None,
):
    """Gibt eine Callback-Funktion für die Fortschrittsanzeige im Terminal zurück."""
    last_report_at = float("-inf")

    def progress(current: int, total: int) -> None:
        nonlocal last_report_at
        # The UI cancels a run by a marker next to the worker snapshots; stop at this hour.
        if worker_cancel_requested(progress_file):
            raise BacktestingCancelled(f"{scenario_name}: abgebrochen bei {current}/{total} h")
        now = time.monotonic()
        if current != total and now - last_report_at < _PROGRESS_WRITE_MIN_INTERVAL_SEC:
            return
        last_report_at = now
        pct = 100 * current / total if total else 0.0
        bar_width = 30
        filled = int(bar_width * current / total) if total else 0
        bar = "#" * filled + "-" * (bar_width - filled)
        print(
            f"\r  [{bar}] {pct:5.1f}% ({current}/{total} h) – {scenario_name}",
            end="",
            flush=True,
        )
        if current == total:
            print()
        if not progress_file:
            return
        payload = {
            "current": current,
            "total": total,
            "scenario": scenario_name,
            "phase": phase,
        }
        if result_id is not None:
            payload["result_id"] = result_id
        _write_progress_file(progress_file, payload)

    return progress


def _all_labels(scenario_labels: dict[str, str]) -> dict[str, str]:
    labels = {HISTORICAL_REFERENCE_ID: HISTORICAL_REFERENCE_LABEL}
    labels.update(scenario_labels)
    return labels


def _print_cbc_events_summary(cbc_events_by_scenario: dict[str, list[dict]], labels: dict[str, str]) -> None:
    total = sum(len(events) for events in cbc_events_by_scenario.values())
    if total == 0:
        print("\nCBC-Ereignisse: keine (Strict innerhalb Limit und optimal).")
        return
    print(f"\n=== CBC-Ereignisse ({total} gesamt, siehe backtesting_cbc_events.jsonl) ===")
    for scenario_id, events in cbc_events_by_scenario.items():
        display = labels.get(scenario_id, scenario_id)
        counts: dict[str, int] = {}
        for event in events:
            kind = str(event.get("event", "?"))
            counts[kind] = counts.get(kind, 0) + 1
        parts = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        print(f"  {display}: {parts}")
        for event in events[:5]:
            anchor = event.get("window_anchor", "?")
            slot = event.get("slot_datetime", "?")
            hour = event.get("simulation_hour_index", "?")
            kind = event.get("event", "?")
            elapsed = event.get("strict_elapsed_sec")
            elapsed_txt = f", {elapsed:.2f}s" if elapsed is not None else ""
            print(f"    [{kind}] h={hour} Anker={anchor} Slot={slot}{elapsed_txt}")
        if len(events) > 5:
            print(f"    ... und {len(events) - 5} weitere")
    print("====================================================")


def print_monthly_report(results, labels: dict[str, str]):
    """Erstellt den monatlichen tabellarischen Vergleich im Terminal."""
    report_df = pd.DataFrame()
    ref_label = labels.get(HISTORICAL_REFERENCE_ID, HISTORICAL_REFERENCE_ID)
    baseline_id = config.get_live_scenario_id()
    baseline_label = labels.get(baseline_id, baseline_id)

    for name, df in results.items():
        report_df[labels.get(name, name)] = df["sim_cost"].resample("ME").sum()

    formatters = {col: "{:,.2f} €".format for col in report_df.columns}
    if ref_label in report_df.columns:
        for col in report_df.columns:
            if col == ref_label:
                continue
            savings_col = f"Einsparung vs {col}"
            report_df[savings_col] = report_df[ref_label] - report_df[col]
            formatters[savings_col] = "{:,.2f} €".format

    print("\n=== MONATLICHER SIMULATIONS-VERGLEICH ===")
    print(report_df.to_string(formatters=formatters))
    if ref_label in report_df.columns and baseline_label in report_df.columns:
        print(
            f"(Einsparung vs '{ref_label}' = Nutzen der Optimierung gegenüber "
            "historischem Verbrauch ohne Steuerung)"
        )
    print("=======================================================")


def print_total_summary(results, labels: dict[str, str]):
    """Gibt die Gesamtkosten und Einsparung über den gesamten Zeitraum aus."""
    ref_id = HISTORICAL_REFERENCE_ID
    ref_total = results[ref_id]["sim_cost"].sum() if ref_id in results else None
    baseline_id = config.get_live_scenario_id()
    runtime_total = results[baseline_id]["sim_cost"].sum() if baseline_id in results else None

    print("\n=== GESAMTSUMME (gesamter Simulationszeitraum) ===")
    for name, df in results.items():
        total = df["sim_cost"].sum()
        display = labels.get(name, name)
        if name == ref_id:
            print(f"  {display:30s}: {total:>10,.2f} €  (Referenz, keine Optimierung)")
        elif name == baseline_id:
            if ref_total is not None:
                savings = ref_total - total
                print(
                    f"  {display:30s}: {total:>10,.2f} €  "
                    f"(Einsparung vs Referenz: {savings:>+10,.2f} €)"
                )
            else:
                print(f"  {display:30s}: {total:>10,.2f} €  (Baseline)")
        elif ref_total is not None:
            savings = ref_total - total
            print(
                f"  {display:30s}: {total:>10,.2f} €  "
                f"(Einsparung vs Referenz: {savings:>+10,.2f} €)"
            )
        elif runtime_total is not None and name != baseline_id:
            savings = runtime_total - total
            print(f"  {display:30s}: {total:>10,.2f} €  (Einsparung vs Baseline: {savings:>+10,.2f} €)")
        else:
            print(f"  {display:30s}: {total:>10,.2f} €")
    print("================================================")


def print_ladder_summary(
    results: dict[str, pd.DataFrame],
    labels: dict[str, str],
    *,
    ladder_by_scenario: dict[str, dict[str, str]],
    reference_by_scenario: dict[str, str],
    ladder_report: dict[str, dict],
    soc_correction: dict[str, dict],
) -> None:
    """Earnie gegen Standard-Regeln (L2 − L3 mit SoC-Bewertung) über den gebuchten Zeitraum.

    Dazu der Anteil der Regeln an der Gesamtersparnis; L0 hat keinen Speicher und bleibt
    ohne SoC-Term. Ohne ``--rule-reference`` gibt es keine Leiter und keinen Block.
    """
    if not ladder_by_scenario:
        return
    print("\n=== ERSPARNIS GEGEN STANDARD-REGELN ===")
    for scenario_id, steps in ladder_by_scenario.items():
        correction = soc_correction[scenario_id]["steps"][LADDER_L2]["correction_eur"]
        l3 = float(results[scenario_id]["sim_cost"].sum())
        l2 = float(results[steps[LADDER_L2]]["sim_cost"].sum()) + correction
        l0 = float(results[reference_by_scenario[scenario_id]]["sim_cost"].sum())
        share_value = rule_share(l0, l2, l3)
        share = f"{share_value:.0%}" if share_value is not None else "—"
        print(
            f"  {labels.get(scenario_id, scenario_id):30s}: {l2 - l3:>+10,.2f} € "
            f"(davon SoC am Periodenende {correction:+,.2f} €; "
            f"Anteil der Regeln an der Gesamtersparnis: {share})"
        )
    for ref_id, report in ladder_report.items():
        if report["plausibility_failed_windows"]:
            print(
                f"  WARNUNG {labels.get(ref_id, ref_id)}: "
                f"{report['plausibility_failed_windows']} Fenster mit abweichender Energie"
            )
    print("=======================================")


def _warn_cons_data_balance(scenarios: dict, start, end) -> None:
    """Log (not abort) when cons_data in the run window misses a profile's Jahresverbrauch."""
    from data import cons_data_store
    from data.cons_data_balance import cons_data_window_balance

    cons_df = cons_data_store.load_cons_data()
    seen: set[str] = set()
    for scenario_params in scenarios.values():
        profile = scenario_params.get("_house_profile")
        if not isinstance(profile, dict) or profile.get("id") in seen:
            continue
        seen.add(profile.get("id"))
        from house_config.heating_systems import baseload_reference_profile

        # cons_data is the real house: compare it with the installed heating system.
        balance = cons_data_window_balance(
            cons_df, baseload_reference_profile(profile), window=(start, end)
        )
        if balance["status"] != "ok":
            logging.warning("Verbrauchsbilanz Profil '%s': %s", profile.get("id"), balance["message"])


def _warn_load_consistency(
    scenarios: dict,
    anchors: list,
    horizon_mode: str,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cache: HistoricalDataCache,
) -> None:
    """Log (not abort) when the optimisation load differs from the reference load.

    Sunrise mode checks the scenario's own book chain (``list_sunrise_step_anchors``);
    ``anchors`` are the fixed_24h ones.
    """
    from data.modeled_climate import ModeledClimateContext
    from house_config.planning_flex_bridge import PROFILE_SPEC, resolve_consumption_source
    from simulation.load_consistency import (
        fixed_24h_windows,
        profile_spec_vs_reference,
        sunrise_book_windows,
    )

    seen: set[str] = set()
    for scenario_id, scenario_params in scenarios.items():
        profile = scenario_params.get("_house_profile")
        if not isinstance(profile, dict) or profile.get("id") in seen:
            continue
        if resolve_consumption_source(scenario_params) != PROFILE_SPEC:
            continue
        seen.add(profile.get("id"))
        report = profile_spec_vs_reference(
            profile,
            (
                list_sunrise_step_anchors(start, end, cache, scenario_params)
                if horizon_mode == SUNRISE_WINDOW
                else anchors
            ),
            climate=ModeledClimateContext.from_scenario(scenario_params),
            window_for_anchor=(
                sunrise_book_windows(scenario_params)
                if horizon_mode == SUNRISE_WINDOW
                else fixed_24h_windows
            ),
        )
        if report["status"] != "ok":
            logging.warning("Lastkonsistenz Profil '%s': %s", profile.get("id"), report["message"])


def main(argv: list[str] | None = None):
    logger_config.configure_utf8_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    from house_config.tariff_plausibility import (
        collect_tariff_plausibility_errors,
        format_tariff_plausibility_errors,
    )
    from runtime_store.persist_paths import (
        resolve_backtesting_scenarios_json_path,
        resolve_tariffs_json_path,
        resolve_tariffs_schema_template_path,
    )

    tariff_errors = collect_tariff_plausibility_errors(
        tariffs_path=resolve_tariffs_json_path(),
        scenarios_path=resolve_backtesting_scenarios_json_path(),
        schema_path=resolve_tariffs_schema_template_path(),
    )
    if tariff_errors:
        raise SystemExit(format_tariff_plausibility_errors(tariff_errors))

    args = _build_arg_parser().parse_args(argv)
    horizon_mode = parse_horizon_mode(args.horizon_mode)
    price_strategy = parse_price_strategy(args.price_strategy)
    if price_strategy != PRICE_STRATEGY_PERFECT and horizon_mode != SUNRISE_WINDOW:
        raise SystemExit(
            f"--price-strategy {price_strategy} erfordert --horizon-mode {SUNRISE_WINDOW}."
        )
    plan_forecast = parse_plan_forecast(args.plan_forecast)
    if plan_forecast is not None:
        if horizon_mode != SUNRISE_WINDOW:
            raise SystemExit(f"--plan-forecast erfordert --horizon-mode {SUNRISE_WINDOW}.")
        if (PLAN_PRICE in plan_forecast) != (price_strategy != PRICE_STRATEGY_PERFECT):
            raise SystemExit(
                f"--plan-forecast {PLAN_PRICE} und --price-strategy mirror|forecast gehören zusammen."
            )
    feature_dataset_path, forecast_model_path = _resolve_price_paths(args)
    feature_dataset_str = str(feature_dataset_path) if feature_dataset_path else None
    forecast_model_str = str(forecast_model_path) if forecast_model_path else None
    price_resources = load_price_resources(
        price_strategy,
        feature_dataset_path=feature_dataset_path,
        forecast_model_path=forecast_model_path,
    )
    if args.log_file:
        logger_config.attach_utf8_log_file(args.log_file)
    if args.workers < 1:
        raise SystemExit("--workers muss >= 1 sein.")

    sim_cfg = config.get_scenario_explorer_conf()
    range_mode = sim_cfg.get("price_range", "last_12_months")
    price_source = sim_cfg.get("price_source", "csv")

    start, end = resolve_backtesting_window(
        args.start_month,
        args.end_month,
        range_mode,
    )

    if args.start_month is not None:
        print(
            f"Gewählter Zeitraum: {_format_month_period(start, end)} "
            f"({start.date()} – {end.date()})"
        )
    else:
        print(
            f"Standard-Zeitraum aus config ({range_mode}): "
            f"{start.date()} – {end.date()}"
        )

    if plan_forecast is not None:
        print(f"Forecast-Modus: Plan auf {', '.join(plan_forecast) or 'Ist-Werten'}, Buchung auf Ist-Werten.")
    if price_strategy != PRICE_STRATEGY_PERFECT:
        print(f"Preisstrategie grüne Zone: {price_strategy}")
        if feature_dataset_path is not None:
            print(f"  Feature-Dataset: {feature_dataset_path}")
        if forecast_model_path is not None:
            print(f"  Prognosemodell: {forecast_model_path}")

    from data import cons_data_store as _cons_data_store

    _cons_data_store.ensure_cons_data_current(allow_stale=args.allow_stale_cons_data)
    print("Lade historische Verbrauchsdaten (Loxone-Logs)...")
    from data.cons_data_season_mirror import is_season_mirror_enabled

    mirror_window = (start, end) if is_season_mirror_enabled() else None
    cache = HistoricalDataCache(season_mirror_window=mirror_window)
    cache.load()
    anchors = list_simulation_anchors(start, end, cache)
    if not anchors:
        raise SystemExit(
            f"Keine historischen Verbrauchsfenster zwischen {start.date()} und {end.date()}."
        )

    if price_source == "api":
        price_load_start, price_load_end = _price_load_window(start, end, price_strategy)
        if price_load_start < start:
            print(
                f"Lade Börsenpreise per API (Energy-Charts, aWATTar-Fallback) für "
                f"{price_load_start.date()} bis {price_load_end.date()} "
                f"(Simulation {start.date()}–{end.date()}, "
                f"+{ (start - price_load_start).days}d Lookback für {price_strategy})..."
            )
        else:
            print(
                f"Lade Börsenpreise per API (Energy-Charts, aWATTar-Fallback) "
                f"für {start.date()} bis {end.date()}..."
            )
    else:
        price_load_start, price_load_end = _price_load_window(start, end, price_strategy)
        if price_load_start < start:
            print(
                f"Lade Börsenpreise aus CSV für {price_load_start.date()} bis "
                f"{price_load_end.date()} (+Lookback für {price_strategy})..."
            )
        else:
            print(f"Lade Börsenpreise aus CSV für {start.date()} bis {end.date()}...")

    scenario_labels = config.get_scenario_labels()
    labels = _all_labels(scenario_labels)
    # The Live scenario and the reference plan always see all scenarios; the run only the chosen.
    all_scenarios = scenarios_for_period(
        config.get_backtesting_scenarios(), start, end, horizon_mode
    )
    scenarios = _selected_scenarios(all_scenarios, args.scenario)
    from house_config.baseload import (
        BaseloadOverAllocatedError,
        ensure_baseload_not_over_allocated,
    )

    for scenario_id, scenario_params in scenarios.items():
        house_profile = scenario_params.get("_house_profile")
        if isinstance(house_profile, dict):
            try:
                ensure_baseload_not_over_allocated(
                    house_profile, context=f"Szenario '{scenario_id}'"
                )
            except BaseloadOverAllocatedError as exc:
                raise SystemExit(str(exc)) from exc
    _warn_cons_data_balance(scenarios, start, end)
    _warn_load_consistency(
        scenarios, anchors, horizon_mode, start=start, end=end, cache=cache
    )
    live_scenario_id = config.get_live_scenario_id()
    live_params = all_scenarios.get(live_scenario_id) or (
        next(iter(all_scenarios.values())) if all_scenarios else None
    )
    prices = load_run_prices(price_load_start, price_load_end, sim_cfg, live_params)

    first_window = window_slot_datetimes(anchors[0])[0]
    last_window = window_slot_datetimes(anchors[-1])[-1]
    ready_h = window_anchor_for_date(anchors[-1].date()).strftime("%H:%M")
    print(
        f"Simulationszeitraum: {first_window.date()} bis {last_window.date()} "
        f"({len(anchors)} x 24h-Schritte, {len(anchors) * 24} Stunden Output)"
    )
    print(
        "Modus: tagweise Optimierung (Batterie + flexible Verbraucher), "
        f"horizon_mode={horizon_mode}"
    )
    if horizon_mode == FIXED_24H:
        print(
            f"  {len(anchors)} x 24h-Fenster endend um ready_by_hour (z. B. {ready_h})"
        )
    else:
        print(
            f"  {len(anchors)} Schritte à 24h Output; MILP SA_0-->SA_2 pro Schritt "
            f"(SOC_min am Sonnenaufgang)"
        )

    reference_params = (
        strip_assets_for_reference(live_params) if live_params is not None else None
    )
    progress_file = args.progress_file
    total_hours = len(anchors) * 24
    try:
        chosen_references = parse_references(args.references)
    except ValueError as exc:
        raise SystemExit(f"--references: {exc}") from exc
    plan = plan_references(
        all_scenarios,
        scenarios,
        live_scenario_id=live_scenario_id,
        references=chosen_references,
        rule_reference=args.rule_reference,
        historical_params=reference_params,
        historical_label=HISTORICAL_REFERENCE_LABEL,
        scenario_labels=scenario_labels,
    )
    added = [name for name in plan.references if name not in chosen_references]
    if added:
        print(f"--rule-reference: rechne auch {', '.join(added)} (Standard-Regeln brauchen sie).")
    print(f"Referenzen: {format_references(plan.references)}")
    reference_by_scenario = plan.reference_by_scenario
    ladder_by_scenario = plan.ladder_by_scenario
    labels.update({ref_id: label for ref_id, _params, label in plan.l0_specs})
    labels.update({spec.ref_id: spec.label for spec in plan.ladder_specs})
    # L0, L1 and L2 alike for what every result series needs (fees, fuel, invoices).
    all_ref_specs = plan.all_ref_specs
    params_by_ref_id = {
        **{ref_id: params for ref_id, params, _label in plan.l0_specs},
        **{spec.ref_id: spec.params for spec in plan.ladder_specs},
    }
    # A gap in a grid area's capacity charge fails here, not after the run.
    for params in (
        *scenarios.values(),
        *(params for _ref_id, params, _label in all_ref_specs),
        *((reference_params,) if plan.runs_historical else ()),
    ):
        check_capacity_coverage(params, start, end)
    ladder_report: dict[str, dict] = {}
    # Only the series with flows of their own run; the others are booked from them afterwards.
    reference_specs: list[tuple[str, dict | None, str, str]] = [
        (ref_id, params, label, "_reference" if ref_id == HISTORICAL_REFERENCE_ID else ref_id)
        for ref_id, params, label in plan.computed_l0_specs
    ]
    ladder_specs = plan.computed_ladder_specs
    shared = len(plan.l0_sharing.rebooked) + len(plan.l1_sharing.rebooked)
    if shared:
        print(f"{shared} Referenz(en) übernehmen die Energieflüsse eines Szenarios mit anderem Tarif.")

    if progress_file:
        prepare_progress_dir(progress_file)
        for ref_id, _params, label, worker_key in reference_specs:
            _write_progress_file(
                worker_progress_path(progress_file, worker_key),
                {
                    "current": 0,
                    "total": total_hours,
                    "scenario": label,
                    "phase": "reference",
                    "result_id": ref_id,
                },
            )
        for spec in ladder_specs:
            _write_progress_file(
                worker_progress_path(progress_file, spec.ref_id),
                {
                    "current": 0,
                    "total": total_hours,
                    "scenario": spec.label,
                    "phase": "reference",
                    "result_id": spec.ref_id,
                },
            )
        for name in scenarios:
            _write_progress_file(
                worker_progress_path(progress_file, name),
                {
                    "current": 0,
                    "total": total_hours,
                    "scenario": labels.get(name, name),
                    "phase": "simulation",
                    "result_id": name,
                },
            )

    plausibility_by_scenario: dict = {}
    cbc_events_by_scenario: dict[str, list[dict]] = {}
    window_snapshots: list[dict] = []
    sim_results: dict[str, pd.DataFrame] = {}

    if args.workers == 1:
        for ref_id, params, label, worker_key in reference_specs:
            print(f"Berechne Referenz '{label}'...")
            sim_results[ref_id] = compute_historical_reference_costs(
                start,
                end,
                prices,
                _reference_feed_in_settings(params),
                cache=cache,
                scenario_params=params,
                horizon_mode=horizon_mode,
                on_progress=_make_progress_printer(
                    label,
                    worker_progress_path(progress_file, worker_key),
                    phase="reference",
                    result_id=ref_id,
                ),
            )
        for spec in ladder_specs:
            print(f"Berechne Referenz '{spec.label}'...")
            ladder = compute_ladder_reference(
                spec.step,
                start,
                end,
                spec.params,
                prices,
                cache,
                horizon_mode=horizon_mode,
                on_progress=_make_progress_printer(
                    spec.label,
                    worker_progress_path(progress_file, spec.ref_id),
                    phase="reference",
                    result_id=spec.ref_id,
                ),
            )
            sim_results[spec.ref_id] = ladder.frame
            ladder_report[spec.ref_id] = ladder.report()
        for name, params in scenarios.items():
            display = labels.get(name, name)
            print(f"Simuliere Szenario: '{display}'...")
            scenario_snapshots: list[dict] = []
            df_result, plausibility, cbc_events = run_simulation(
                start,
                end,
                params,
                prices,
                cache=cache,
                on_progress=_make_progress_printer(
                    display,
                    worker_progress_path(progress_file, name),
                    result_id=name,
                ),
                scenario_id=name,
                horizon_mode=horizon_mode,
                price_resources=price_resources,
                snapshot_collector=scenario_snapshots,
                plan_forecast=plan_forecast,
            )
            sim_results[name] = df_result
            plausibility_by_scenario[name] = plausibility
            cbc_events_by_scenario[name] = cbc_events
            window_snapshots.extend(scenario_snapshots)
            print_plausibility_report(plausibility)
    else:
        (
            sim_results,
            plausibility_by_scenario,
            cbc_events_by_scenario,
            window_snapshots,
            ladder_report,
        ) = (
            _run_parallel_backtesting(
                reference_specs,
                scenarios,
                labels,
                start,
                end,
                prices,
                args.workers,
                horizon_mode,
                price_strategy,
                feature_dataset_str,
                forecast_model_str,
                progress_file=progress_file,
                ladder_specs=ladder_specs,
                plan_forecast=plan_forecast,
            )
        )
        for name in scenarios:
            print_plausibility_report(plausibility_by_scenario[name])
    fill_rebooked_results(sim_results, plan.l0_sharing, params_by_ref_id, prices)
    fill_rebooked_results(sim_results, plan.l1_sharing, params_by_ref_id, prices)
    for ref_id, source_id in plan.l1_sharing.rebooked.items():
        ladder_report[ref_id] = ladder_report[source_id]

    ordered_ids = ordered_backtesting_result_ids(
        scenarios,
        live_scenario_id=live_scenario_id,
        extra_ref_ids=[ref_id for ref_id, _params, _label in all_ref_specs],
    )
    sim_results = reorder_results_by_ids(sim_results, ordered_ids)

    _print_cbc_events_summary(cbc_events_by_scenario, labels)

    critical_cases = build_critical_cases(
        plausibility_by_scenario,
        cbc_events_by_scenario,
    )
    if critical_cases:
        summary = summarize_critical_cases(critical_cases)
        print(
            f"\nKritische Fälle gesamt: {summary['total']} "
            f"({summary['distinct_windows']} Fenster) – siehe critical_cases in backtesting_log.json"
        )

    print_monthly_report(sim_results, labels)
    print_total_summary(sim_results, labels)

    period_meta = {
        "start": start.date().isoformat(),
        "end": end.date().isoformat(),
        "windows": len(anchors),
        "window_anchors": calendar_window_anchors(start, end, horizon_mode),
        "horizon_mode": horizon_mode,
        "start_month": args.start_month.month if args.start_month is not None else None,
        "end_month": args.end_month.month if args.end_month is not None else None,
        "backtesting_year": start.year,
        "price_source": price_source,
        "price_strategy": price_strategy,
        "season_mirror_to_last_month": is_season_mirror_enabled(),
        "references": list(plan.references),
        "reference_by_scenario": reference_by_scenario,
        "l1_by_scenario": plan.l1_by_scenario,
        "ladder_by_scenario": ladder_by_scenario,
        "ladder_report": ladder_report,
        "live_scenario_id": live_scenario_id,
    }
    if plan_forecast is not None:
        period_meta["plan_forecast"] = list(plan_forecast)
    from simulation.engine import collect_imported_pv_scenario_meta

    used_pv, missing_pv = collect_imported_pv_scenario_meta(scenarios)
    if used_pv:
        period_meta["imported_pv_scenario_ids"] = used_pv
    if missing_pv:
        period_meta["imported_pv_missing_scenario_ids"] = missing_pv
    from house_config.heating_systems import heating_result_hints_by_scenario

    heating_hints = heating_result_hints_by_scenario(scenarios)
    if heating_hints:
        period_meta["heating_hints_by_scenario"] = heating_hints
    fee_breakdown_by_scenario = fee_breakdowns_by_result_id(
        scenarios=scenarios,
        historical_params=reference_params,
        historical_id=HISTORICAL_REFERENCE_ID,
        extra_ref_specs=all_ref_specs,
    )
    monthly_fee_by_scenario = {
        sid: breakdown.total_monthly_eur
        for sid, breakdown in fee_breakdown_by_scenario.items()
    }
    # Optimized series and scenario refs carry the battery standby in their load;
    # only Historisch (assets stripped) has none.
    standby_kw_by_result = {
        sid: scenario_standby_power_kw(params) for sid, params in scenarios.items()
    }
    standby_kw_by_result.update(
        {ref_id: reference_standby_power_kw(params) for ref_id, params, _label in all_ref_specs}
    )
    standby_kw_by_result[HISTORICAL_REFERENCE_ID] = reference_standby_power_kw(
        reference_params
    )
    clipped_results = clip_results_map_to_period(
        sim_results, period_meta["start"], period_meta["end"]
    )
    period_meta["ladder_soc_correction"] = {
        scenario_id: ladder_soc_correction(
            sim_results, scenario_id, steps, scenarios[scenario_id], period_meta["end"]
        )
        for scenario_id, steps in ladder_by_scenario.items()
    }
    print_ladder_summary(
        clipped_results,
        labels,
        ladder_by_scenario=ladder_by_scenario,
        reference_by_scenario=reference_by_scenario,
        ladder_report=ladder_report,
        soc_correction=period_meta["ladder_soc_correction"],
    )
    booked_consumption = booked_consumption_by_result(
        clipped_results,
        standby_kw_by_result=standby_kw_by_result,
        reference_by_scenario=dict(period_meta.get("reference_by_scenario") or {}),
    )
    from simulation.heat_fuel import heat_fuel_by_result

    params_by_result = {
        **scenarios,
        **{ref_id: params for ref_id, params, _label in all_ref_specs},
        HISTORICAL_REFERENCE_ID: reference_params,
    }
    heat_fuel = heat_fuel_by_result(clipped_results, params_by_result)
    capacity = capacity_by_result(
        clipped_results,
        params_by_result,
        # Only the optimized runs plan with the cap, the references carry the same params.
        {
            scenario_id: cap.cap_kw
            for scenario_id, params in scenarios.items()
            if (cap := parse_import_cap(params)) is not None
        },
    )
    log_path = save_backtesting_log(
        sim_results,
        labels,
        plausibility_by_scenario,
        period_meta,
        log_dir=args.output_dir,
        cbc_events_by_scenario=cbc_events_by_scenario,
        window_snapshots=window_snapshots,
        monthly_fee_by_scenario=monthly_fee_by_scenario,
        fee_breakdown_by_scenario={
            sid: breakdown.as_dict()
            for sid, breakdown in fee_breakdown_by_scenario.items()
        },
        prices=prices if sim_cfg.get("export_price_series", False) else None,
        booked_consumption=booked_consumption,
        heat_fuel=heat_fuel,
        capacity_by_scenario=capacity,
    )
    from runtime_store.usage_ping import note_scenarios_calculated

    if scenarios:
        note_scenarios_calculated(len(scenarios))
    invoice_paths = write_se_invoices(
        log_dir=os.path.dirname(log_path) or args.output_dir or ".",
        results=sim_results,
        labels=labels,
        fee_breakdown_by_scenario=fee_breakdown_by_scenario,
        scenarios=scenarios,
        historical_params=reference_params,
        historical_id=HISTORICAL_REFERENCE_ID,
        extra_ref_specs=all_ref_specs,
        period_start=start.date().isoformat(),
        period_end=end.date().isoformat(),
        booked_consumption_by_scenario=booked_consumption,
        capacity_by_scenario=capacity,
    )
    if progress_file:
        clear_progress_dir(progress_file)
    print(f"\nBacktesting-Log gespeichert: {log_path}")
    if invoice_paths:
        print(f"Fake-Jahresrechnungen: {len(invoice_paths)} Dateien unter invoices/")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as abort:
        # Every deliberate stop of the run (stale cons_data, bad arguments, tariff checks …)
        # exits EXIT_ABORTED; a crash keeps Python's exit code 1.
        raise aborted_exit(abort) from None
    except BacktestingCancelled as cancelled:
        # No log is written; the previous run's results stay as they were.
        print(f"\nSzenario-Explorer abgebrochen ({cancelled}). Kein Log geschrieben.", flush=True)
        sys.exit(EXIT_CANCELLED)
