"""Abweichungsliste für Backtesting-Ergebnisse (Kalender-Navigator + Chart1/2)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import config

from simulation.backtesting_log import extract_critical_cases, summarize_critical_cases
from simulation.backtesting_snapshots import normalize_window_anchor_key
from simulation.reference_costs import is_scenario_reference_id
from simulation.engine import (
    HISTORICAL_REFERENCE_ID,
    HistoricalDataCache,
    list_simulation_anchors,
    window_anchor_for_date,
)
from ui.number_format import format_decimal
from ui.backtesting_deviation_calendar import (
    build_deviation_calendar_index,
    cases_for_date_and_scenario,
    default_calendar_date,
    deviation_marker_for_case,
    render_deviation_calendar,
    stored_window_anchors,
)
from ui.backtesting_diag_single_window import render_diag_single_window_panel
from ui.backtesting_display_bundle import (
    VIEW_MODE_24H,
    VIEW_MODE_SUNRISE,
    format_backtesting_window_range,
    log_supports_sunrise_chart_view,
    preferred_sa_segment_toggle,
    resolve_backtesting_display_bundle,
)
from simulation.backtesting_snapshots import load_window_snapshot
from ui.backtesting_results_helpers import nav_bounds_from_period
from ui.backtesting_standard_rules import standard_rules_caption
from ui.simulation_results import (
    render_optimization_chart1,
    render_optimization_chart2,
)

_DASH = "—"
RECALCULATED_WINDOW_NOTE = (
    "Nachrechnung: Für dieses Fenster hat der Lauf keinen Plan gespeichert, Earnie hat es "
    "einzeln neu gerechnet. Übernommen wird nur der Ladestand der Batterie, nicht der "
    "Wärmespeicherstand und nicht die Bezugsspitze des Monats. Das Chart kann deshalb von "
    "den gebuchten Kosten des Laufs abweichen."
)

KIND_LABELS: dict[str, str] = {
    "consumption_tolerance": "Verbrauchstoleranz",
    "strict_slow": "CBC strict (langsam)",
    "strict_fallback": "CBC Fallback",
    "milp_no_optimal": "MILP ohne Optimum",
}


def kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind)


def _format_window_anchor(anchor: str | None) -> str:
    if not anchor:
        return _DASH
    try:
        ts = datetime.fromisoformat(str(anchor).replace("Z", "+00:00"))
        if ts.tzinfo is not None:
            ts = ts.replace(tzinfo=None)
        return ts.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(anchor)


def _format_deviation_window(case: dict, meta: dict) -> str:
    anchor = case.get("window_anchor")
    if not anchor:
        return _DASH
    if log_supports_sunrise_chart_view(meta):
        return _format_window_anchor(str(anchor))
    return format_backtesting_window_range(
        str(anchor),
        config.get_planning_timezone(),
    )


def deviation_cases_for_display(meta: dict) -> list[dict]:
    """Kritische Fälle ohne Referenz-Szenario, dedupliziert pro Fenster."""
    from simulation.backtesting_log import dedupe_critical_cases_by_window

    ref_id = meta.get("reference_id", HISTORICAL_REFERENCE_ID)
    cases = extract_critical_cases(meta)
    filtered = [case for case in cases if case.get("scenario_id") != ref_id]
    return dedupe_critical_cases_by_window(filtered)


def _format_deviation_pct(diff_kwh: float, historical_kwh: object | None) -> str | None:
    if historical_kwh is None:
        return None
    hist = float(historical_kwh)
    if hist <= 0:
        return None
    return f"{format_decimal(100.0 * float(diff_kwh) / hist, 1, signed=True)}%"


def format_deviation_delta_kwh(case: dict) -> str:
    if case.get("kind") == "consumption_tolerance":
        diff = case.get("diff_kwh")
        if diff is None:
            return _DASH
        delta = format_decimal(float(diff), signed=True)
        pct = _format_deviation_pct(float(diff), case.get("historical_kwh"))
        return f"{delta} ({pct})" if pct else delta
    window_diff = case.get("window_consumption_diff_kwh")
    if window_diff is not None:
        delta = format_decimal(float(window_diff), signed=True)
        pct = _format_deviation_pct(float(window_diff), case.get("historical_kwh"))
        return f"{delta} ({pct})" if pct else delta
    return _DASH


def case_to_plausibility_failure(case: dict) -> dict:
    return {
        "window_end": case.get("window_anchor"),
        "historical_kwh": case.get("historical_kwh"),
        "optimized_kwh": case.get("optimized_kwh"),
        "diff_kwh": case.get("diff_kwh"),
    }


def _scenario_label(scenario_id: str, labels_map: dict[str, str]) -> str:
    return labels_map.get(scenario_id, scenario_id)


def _render_consumption_caption(case: dict) -> None:
    if case.get("kind") != "consumption_tolerance":
        return
    hist = case.get("historical_kwh")
    opt = case.get("optimized_kwh")
    diff = case.get("diff_kwh")
    if hist is not None and opt is not None and diff is not None:
        st.caption(
            f"Soll/Ist-Summen (24h): historisch {format_decimal(float(hist), 1)} kWh · "
            f"optimiert {format_decimal(float(opt), 1)} kWh · Δ {format_decimal(float(diff), signed=True)} kWh"
        )


def _format_consumer_targets(targets: dict | None) -> str | None:
    if not targets:
        return None
    parts = [f"{key}={format_decimal(float(value), 3)} kWh" for key, value in sorted(targets.items())]
    return ", ".join(parts)


def _render_cbc_facts_caption(case: dict) -> None:
    facts: list[str] = []
    slot = case.get("slot_datetime")
    if slot:
        facts.append(f"Slot: {_format_window_anchor(str(slot))}")
    hour_idx = case.get("simulation_hour_index")
    if hour_idx is not None:
        facts.append(f"Simulationsstunde: {hour_idx}")
    elapsed = case.get("strict_elapsed_sec")
    if elapsed is not None:
        facts.append(f"Strict-Laufzeit: {format_decimal(float(elapsed))} s")
    limit = case.get("strict_limit_sec")
    if limit is not None:
        facts.append(f"Strict-Limit: {format_decimal(float(limit))} s")
    gap = case.get("gap_rel")
    if gap is not None:
        facts.append(f"Gap: {format_decimal(float(gap), 4)}")
    status = case.get("strict_status") or case.get("final_status")
    if status:
        facts.append(f"Status: {status}")
    if case.get("window_consumption_ok") is True:
        facts.append("24h-Gesamtverbrauch: innerhalb Toleranz")
    targets = _format_consumer_targets(case.get("consumer_targets_kwh"))
    if targets:
        facts.append(f"Verbraucherziele: {targets}")
    if facts:
        st.caption(" · ".join(facts))


def _resolve_chart_view(
    meta: dict,
    *,
    segment_toggle: str,
) -> tuple[str, int]:
    """Chart-Ansicht folgt dem Planungshorizont des Backtesting-Logs."""
    if not log_supports_sunrise_chart_view(meta):
        return VIEW_MODE_24H, 0
    segment_index = 0 if segment_toggle == "SA₀→SA₁" else 1
    return VIEW_MODE_SUNRISE, segment_index


def _render_sa_segment_toggle(
    meta: dict,
    *,
    log_dir: str,
    window_anchor: str,
    scenario_id: str,
    selected_date: date,
) -> str:
    if not log_supports_sunrise_chart_view(meta):
        return "SA₀→SA₁"
    segment_key = "backtesting_deviation_sa_segment"
    window_key = "backtesting_deviation_sa_segment_window"
    scope = f"{window_anchor}|{scenario_id}|{selected_date.isoformat()}"
    if st.session_state.get(window_key) != scope:
        st.session_state[window_key] = scope
        snapshot = load_window_snapshot(log_dir, window_anchor, scenario_id)
        preferred = (
            preferred_sa_segment_toggle(snapshot, selected_date)
            if snapshot is not None
            else "SA₁→SA₂"
        )
        st.session_state[segment_key] = preferred
    return st.radio(
        "SA-Segment",
        options=["SA₀→SA₁", "SA₁→SA₂"],
        horizontal=True,
        key=segment_key,
    )


def _render_deviation_charts(
    window_anchor: str,
    scenario_id: str,
    meta: dict,
    log_dir: str,
    hourly_df: pd.DataFrame,
    *,
    segment_toggle: str,
) -> None:
    view_mode, segment_index = _resolve_chart_view(
        meta,
        segment_toggle=segment_toggle,
    )

    try:
        bundle = resolve_backtesting_display_bundle(
            log_dir,
            window_anchor,
            scenario_id,
            meta,
            hourly_df,
            view_mode=view_mode,
            segment_index=segment_index,
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    if bundle is None:
        st.info(
            "Chart-Daten für dieses Fenster konnten nicht geladen werden."
        )
        return

    if bundle.window_recalculated:
        st.info(RECALCULATED_WINDOW_NOTE)
    chart_suffix = f"{view_mode}_{segment_index}_{scenario_id}"
    render_optimization_chart1(
        bundle,
        chart_key=f"backtesting_power_soc_{chart_suffix}",
    )
    render_optimization_chart2(
        bundle,
        chart_key=f"backtesting_price_savings_{chart_suffix}",
    )
    caption = standard_rules_caption(bundle.savings_info)
    if caption:
        st.caption(caption)


def _optimized_scenario_ids(meta: dict) -> list[str]:
    ref_id = meta.get("reference_id", HISTORICAL_REFERENCE_ID)
    return [
        str(scenario_id)
        for scenario_id in meta.get("scenario_ids", [])
        # References (ref:/l1:/l2:) are not optimized and have no window plans.
        if scenario_id != ref_id and not is_scenario_reference_id(str(scenario_id))
    ]


_SESSION_RUN_ANCHORS_KEY = "backtesting_deviation_run_anchors"


def _run_anchors_cache_key(meta: dict) -> tuple:
    period = meta.get("period") or {}
    return (
        str(period.get("start")),
        str(period.get("end")),
        str(period.get("backtesting_year")),
        str(meta.get("created_at") or ""),
        str(meta.get("config_fingerprint") or ""),
    )


def _run_anchors_from_hourly(
    meta: dict,
    hourly_df: pd.DataFrame,
) -> list[datetime] | None:
    """In-run anchors from already-loaded hourly log (avoids cons_data rescan)."""
    bounds = nav_bounds_from_period(meta.get("period") or {})
    if bounds is None or hourly_df is None or hourly_df.empty:
        return None
    if "ts" not in hourly_df.columns:
        return None
    start, end = bounds
    part = hourly_df
    if "scenario_id" in hourly_df.columns:
        part = hourly_df[hourly_df["scenario_id"] != HISTORICAL_REFERENCE_ID]
    if part.empty:
        return None
    ts_set = {pd.Timestamp(value) for value in pd.to_datetime(part["ts"])}
    anchors: list[datetime] = []
    for day in pd.date_range(
        pd.Timestamp(start).normalize(),
        pd.Timestamp(end).normalize(),
        freq="D",
    ):
        anchor = window_anchor_for_date(day.date())
        last_slot = pd.Timestamp(anchor - timedelta(hours=1))
        if last_slot in ts_set:
            anchors.append(anchor)
    return anchors


def _run_anchors_from_stored(
    stored: dict[date, str],
    hourly_df: pd.DataFrame | None,
) -> list[datetime]:
    """The run's saved anchors whose 24 h before the anchor hold booked rows."""
    if hourly_df is None or hourly_df.empty or "ts" not in hourly_df.columns:
        return []
    part = hourly_df
    if "scenario_id" in hourly_df.columns:
        part = hourly_df[hourly_df["scenario_id"] != HISTORICAL_REFERENCE_ID]
    stamps = pd.DatetimeIndex(pd.to_datetime(part["ts"]).unique()).sort_values()
    anchors: list[datetime] = []
    for key in sorted(set(stored.values())):
        anchor = pd.Timestamp(key)
        position = stamps.searchsorted(anchor - pd.Timedelta(hours=24))
        if position < len(stamps) and stamps[position] < anchor:
            anchors.append(anchor.to_pydatetime())
    return anchors


def _run_anchors_via_cons_data(meta: dict) -> list[datetime]:
    bounds = nav_bounds_from_period(meta.get("period") or {})
    if bounds is None:
        return []
    start, end = bounds
    cache = HistoricalDataCache()
    return list_simulation_anchors(pd.Timestamp(start), pd.Timestamp(end), cache)


def _run_anchors_for_meta(
    meta: dict,
    hourly_df: pd.DataFrame | None = None,
) -> list[datetime]:
    cache_key = _run_anchors_cache_key(meta)
    cached = st.session_state.get(_SESSION_RUN_ANCHORS_KEY)
    if isinstance(cached, dict) and cached.get("key") == cache_key:
        anchors = cached.get("anchors")
        if isinstance(anchors, list):
            return anchors

    stored = stored_window_anchors(meta)
    if stored is not None:
        anchors = _run_anchors_from_stored(stored, hourly_df)
        st.session_state[_SESSION_RUN_ANCHORS_KEY] = {"key": cache_key, "anchors": anchors}
        return anchors

    if hourly_df is not None:
        from_hourly = _run_anchors_from_hourly(meta, hourly_df)
        if from_hourly is not None:
            st.session_state[_SESSION_RUN_ANCHORS_KEY] = {
                "key": cache_key,
                "anchors": from_hourly,
            }
            return from_hourly

    anchors = _run_anchors_via_cons_data(meta)
    st.session_state[_SESSION_RUN_ANCHORS_KEY] = {
        "key": cache_key,
        "anchors": anchors,
    }
    return anchors

def _default_active_scenario(
    scenario_options: list[str],
    cases_by_scenario: dict[str, dict],
    *,
    live_scenario_id: str | None = None,
) -> str:
    for scenario_id in scenario_options:
        if scenario_id in cases_by_scenario:
            return scenario_id
    if live_scenario_id and live_scenario_id in scenario_options:
        return live_scenario_id
    return scenario_options[0]


def _scenario_option_label(
    scenario_id: str,
    labels_map: dict[str, str],
    case: dict | None,
) -> str:
    marker = deviation_marker_for_case(case)
    label = _scenario_label(scenario_id, labels_map)
    if marker:
        return f"{marker} {label}"
    return label


def _select_scenario_from_radio(
    selected_date: date,
    scenario_options: list[str],
    cases_by_scenario: dict[str, dict],
    labels_map: dict[str, str],
) -> str | None:
    """Einzel-Auswahl per Radio-Liste; Abweichungen am Label markiert."""
    if not scenario_options:
        return None
    default = _default_active_scenario(
        scenario_options,
        cases_by_scenario,
        live_scenario_id=config.get_live_scenario_id(),
    )
    default_index = scenario_options.index(default)
    st.caption("Markierung = Abweichung an diesem Tag")
    return st.radio(
        "Szenario",
        options=scenario_options,
        index=default_index,
        format_func=lambda sid: _scenario_option_label(
            sid,
            labels_map,
            cases_by_scenario.get(sid),
        ),
        horizontal=True,
        key=f"backtesting_cal_scenario_{selected_date.isoformat()}",
    )


def _render_deviation_header(
    case: dict | None,
    labels_map: dict[str, str],
    *,
    meta: dict,
    window_anchor: str,
    scenario_id: str,
) -> None:
    """Fenster/Szenario/Art headline plus the kind-specific captions."""
    window = _format_deviation_window({"window_anchor": window_anchor}, meta)
    scenario = _scenario_label(scenario_id, labels_map)
    if case is None:
        st.markdown(
            f"**Fenster:** {window} · **Szenario:** {scenario} · **Keine Abweichung**"
        )
        return
    art = kind_label(str(case.get("kind", "?")))
    delta = format_deviation_delta_kwh(case)
    st.markdown(
        f"**Fenster:** {window} · **Szenario:** {scenario} · **Art:** {art} · "
        f"**Δ kWh (Soll/Ist):** {delta}"
    )
    _render_consumption_caption(case)
    if case.get("kind") != "consumption_tolerance":
        _render_cbc_facts_caption(case)


def render_deviation_detail(
    case: dict | None,
    labels_map: dict[str, str],
    *,
    meta: dict,
    log_dir: str,
    hourly_df: pd.DataFrame,
    window_anchor: str,
    scenario_id: str,
    segment_toggle: str,
) -> None:
    _render_deviation_header(
        case,
        labels_map,
        meta=meta,
        window_anchor=window_anchor,
        scenario_id=scenario_id,
    )
    render_diag_single_window_panel(
        window_anchor,
        scenario_id,
        meta,
        hourly_df,
    )
    _render_deviation_charts(
        window_anchor,
        scenario_id,
        meta,
        log_dir,
        hourly_df,
        segment_toggle=segment_toggle,
    )


_DETAIL_MODE_OVERVIEW = "overview"
_DETAIL_MODE_CHARTS = "charts"


def _render_detail_mode_radio() -> str:
    return st.radio(
        "Detailansicht",
        options=[_DETAIL_MODE_OVERVIEW, _DETAIL_MODE_CHARTS],
        format_func=lambda mode: (
            "Nur Übersicht (Kalender + Metadaten)"
            if mode == _DETAIL_MODE_OVERVIEW
            else "Charts & Diagnose laden"
        ),
        horizontal=True,
        key="backtesting_deviation_detail_mode",
    )


def _render_deviation_summary_caption(cases: list[dict], index: dict) -> None:
    if not cases:
        st.caption("Keine auffälligen Abweichungen — alle in-run Tage sind dennoch wählbar.")
        return
    summary = summarize_critical_cases(cases)
    text = f"{summary['total']} Abweichungen in {summary['distinct_windows']} Fenstern"
    in_calendar = {cell.anchor_iso for cell in index.values() if cell.in_run}
    outside = [
        case
        for case in cases
        if normalize_window_anchor_key(str(case.get("window_anchor"))) not in in_calendar
    ]
    if outside:
        text += (
            f"; {len(outside)} davon in Fenstern, die der Kalender nicht zeigt "
            "(Fenster über den Rand des Zeitraums hinaus)"
        )
    st.caption(text)


def _scenario_options_for_cell(
    fallback_ids: list[str],
    cases_by_scenario: dict[str, dict],
) -> list[str]:
    """Szenarien mit Abweichung zuerst, danach die unauffälligen."""
    with_deviation = [sid for sid in fallback_ids if sid in cases_by_scenario]
    without_deviation = [sid for sid in fallback_ids if sid not in cases_by_scenario]
    return with_deviation + without_deviation


def _resolve_deviation_selection(
    index: dict,
    meta: dict,
    labels_map: dict[str, str],
) -> tuple[date, str, str] | None:
    """Kalendertag, Szenario und Fenster-Anker; None wenn nichts wählbar ist."""
    selected_date = render_deviation_calendar(index, meta)
    if selected_date is None:
        selected_date = default_calendar_date(index)
    if selected_date is None:
        return None

    fallback_ids = _optimized_scenario_ids(meta)
    if not fallback_ids:
        st.info("Kein optimiertes Szenario für den gewählten Tag.")
        return None

    cell = index[selected_date]
    cases_by_scenario = cell.cases_by_scenario
    scenario_id = _select_scenario_from_radio(
        selected_date,
        _scenario_options_for_cell(fallback_ids, cases_by_scenario),
        cases_by_scenario,
        labels_map,
    )
    if not scenario_id:
        return None
    return selected_date, scenario_id, cell.anchor_iso or ""


def render_deviation_list(
    meta: dict,
    labels_map: dict[str, str],
    *,
    log_dir: str,
    hourly_df: pd.DataFrame,
) -> None:
    st.subheader("Detaillierte Simulationsansicht")

    run_anchors = _run_anchors_for_meta(meta, hourly_df)
    if not run_anchors:
        st.info("Keine Simulationsfenster im Backtesting-Zeitraum.")
        return

    cases = deviation_cases_for_display(meta)
    index = build_deviation_calendar_index(meta, cases, run_anchors=run_anchors)
    _render_deviation_summary_caption(cases, index)
    if stored_window_anchors(meta) is None:
        st.caption(
            "Älterer Lauf ohne gespeicherte Fensteranker: Die Kalendertage folgen dem "
            "aktuellen Ladeplan. Nach einer Änderung von „fertig bis“ bitte neu berechnen."
        )

    selection = _resolve_deviation_selection(index, meta, labels_map)
    if selection is None:
        return
    selected_date, scenario_id, window_anchor = selection

    detail_mode = _render_detail_mode_radio()
    case = cases_for_date_and_scenario(index, selected_date, scenario_id)
    if detail_mode == _DETAIL_MODE_OVERVIEW:
        _render_deviation_header(
            case,
            labels_map,
            meta=meta,
            window_anchor=window_anchor,
            scenario_id=scenario_id,
        )
        st.info(
            "Charts und Fenster-Diagnose werden erst nach Auswahl "
            "„Charts & Diagnose laden“ berechnet."
        )
        return

    segment_toggle = _render_sa_segment_toggle(
        meta,
        log_dir=log_dir,
        window_anchor=window_anchor,
        scenario_id=scenario_id,
        selected_date=selected_date,
    )
    render_deviation_detail(
        case,
        labels_map,
        meta=meta,
        log_dir=log_dir,
        hourly_df=hourly_df,
        window_anchor=window_anchor,
        scenario_id=scenario_id,
        segment_toggle=segment_toggle,
    )

