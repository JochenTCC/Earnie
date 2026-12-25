"""Gemeinsame Darstellung von Simulationsergebnissen (Live + Historisch)."""
from __future__ import annotations

import logging
from dataclasses import dataclass


import config
from data.planning_window import ui_chart_zones
from optimizer.deviation_eval import DeviationEvent
from runtime_store import live_optimization_debug
from runtime_store import optimization_history
from ui.frontend import st
from ui.chart_account_render import render_account_chart
from ui.chart_baseline_label import chart_baseline_label_context
from ui.chart_consumer_stack import chart_flex_consumers_context
from ui.chart_context import (
    align_rows_to_chart_slots,
    align_rows_to_display_slots,
    build_chart_display_context,
    build_display_savings_series,
    s2_chart_header_label,
    savings_view_for_chart,
)
from ui.charts import (
    _mask_missing_log_slots,
    build_sun_markers,
    render_power_soc_chart,
)
from ui.history_navigation import s2_zone_help_text

logger = logging.getLogger("app")

SESSION_LIVE_DISPLAY_BUNDLE = "live_display_bundle"


def chart1_arguments(bundle: OptimizationDisplayBundle) -> dict:
    """Everything Chart 1 takes from the bundle beside its three data frames (also ``ui/web``)."""
    return {
        "show_soc_plausibility": bundle.show_soc_plausibility,
        "chart_window": bundle.chart_context.chart_window if bundle.chart_context else None,
        "chart_now": bundle.chart_context.zone_reference if bundle.chart_context else None,
        "chart_zones": bundle.chart_zones,
        "sun_markers": bundle.sun_markers,
        "slot_qualities": bundle.chart_qualities,
        "history_slot_count": bundle.history_slot_count,
        "chart_header_label": bundle.chart_header_label,
        "slot_deviation_events": bundle.slot_deviation_events,
        "optimization_matrix": bundle.optimization_matrix,
        "battery_params": bundle.battery_params,
        "show_baseline_soc": bundle.show_baseline_soc,
        "slot_shadow_soc": bundle.slot_shadow_soc,
    }


def render_optimization_chart1(
    bundle: OptimizationDisplayBundle,
    *,
    chart_key: str = "live_power_soc_chart",
) -> None:
    from ui.chart_pv_compare import pv_compare_series_for_chart

    pv_compare_series = pv_compare_series_for_chart(
        bundle.display_df, toggle_key=f"{chart_key}_pv_compare"
    )
    with chart_flex_consumers_context(
        list(bundle.flex_consumers) if bundle.flex_consumers else None
    ), chart_baseline_label_context(bundle.baseline_label):
        render_power_soc_chart(
            bundle.display_df,
            bundle.baseline_df,
            bundle.display_matched,
            **chart1_arguments(bundle),
            chart_header_help=bundle.chart_header_help,
            chart_key=chart_key,
            pv_compare_series=pv_compare_series,
        )
    if bundle.baseline_soc_hint:
        st.caption(bundle.baseline_soc_hint)


def render_optimization_chart2(
    bundle: OptimizationDisplayBundle,
    *,
    chart_key: str = "live_price_savings_chart",
) -> None:
    """Chart 2 as an account view (spec ``docs/dev/chart2-account-view.md``)."""
    with chart_baseline_label_context(bundle.baseline_label):
        try:
            render_account_chart(
                bundle.display_df,
                bundle.savings_view,
                history_slot_count=int(bundle.history_slot_count or 0),
                chart_window=bundle.chart_context.chart_window if bundle.chart_context else None,
                chart_zones=bundle.chart_zones,
                slot_qualities=bundle.chart_qualities,
                sun_markers=bundle.sun_markers,
                chart_key=chart_key,
            )
        except ValueError as exc:
            logger.warning("Chart 2 cannot be drawn: %s", exc)
            st.error(f"Chart 2 kann nicht gezeichnet werden: {exc}")


def _cost_totals_from_savings(savings: dict) -> tuple[float | None, float | None]:
    """Gesamtkosten BL Ziel und optimiert aus dem Savings-Dict."""
    if "optimized_cost_euro" not in savings:
        return None, None
    matched_key = (
        "matched_baseline_cost_euro"
        if "matched_baseline_cost_euro" in savings
        else "baseline_cost_euro"
    )
    if matched_key not in savings:
        return None, None
    return savings[matched_key], savings["optimized_cost_euro"]


def format_display_data_basis_path(
    log_source: optimization_history.ProductionLogSourceInfo,
) -> str:
    """Kurzlabel für eingeklappte Datenbasis (nur Produktiv-Log-Pfad)."""
    return log_source.history_file


def format_display_data_basis_caption(
    log_source: optimization_history.ProductionLogSourceInfo,
    *,
    merge_active: bool,
    history_slot_count: int | None = None,
) -> str:
    """Markdown für ausgeklappte Datenbasis: Runtime, Merge-Pfad, Flex-Soll."""
    if log_source.env_runtime_dir:
        runtime_note = (
            f"`EARNIE_RUNTIME_PATH` = `{log_source.env_runtime_dir}` "
            f"(aufgelöst: `{log_source.runtime_dir}`)"
        )
    else:
        runtime_note = (
            "Keine `EARNIE_RUNTIME_PATH` gesetzt — "
            f"Standard `{log_source.runtime_dir}`"
        )
    if log_source.history_exists:
        modified = ""
        if log_source.history_modified_at is not None:
            modified = (
                f", zuletzt geändert "
                f"{log_source.history_modified_at:%d.%m.%Y %H:%M:%S}"
            )
        size = log_source.history_size_bytes or 0
        file_note = (
            f"**Produktiv-Log:** `{log_source.history_file}` "
            f"({size} Bytes{modified})"
        )
    else:
        file_note = (
            f"**Produktiv-Log:** `{log_source.history_file}` — "
            "**Datei nicht gefunden** (graue Slots ohne Log-Einträge)"
        )
    flex_note = (
        "Flexible Verbraucher im grauen Bereich: **Soll** aus "
        "`consumer_powers_kw` je Log-Eintrag (Fallback: `consumption_snapshot.flex_kw`)."
    )
    if merge_active:
        slots_note = ""
        if history_slot_count is not None:
            slots_note = f" {history_slot_count} Viertelstunden-Slots aus dem Log."
        merge_note = (
            "**Merge-Pfad aktiv:** Der Chart nutzt die Zeilen aus "
            f"`build_chart_display_context` (Produktiv-Log + MILP-Tail).{slots_note}"
        )
    else:
        merge_note = (
            "**Kein Merge-Pfad:** nur MILP-Simulation (`optimized_df`) — "
            "Produktiv-Log wird für den Chart nicht eingemischt."
        )
    return (
        f"**Datenbasis Produktiv-Log** — {runtime_note}. {file_note} "
        f"{flex_note} {merge_note}"
    )


def render_display_data_basis_expander(
    log_source: optimization_history.ProductionLogSourceInfo,
    *,
    merge_active: bool,
    history_slot_count: int | None = None,
) -> None:
    """Datenbasis-Hinweis — eingeklappt nur Log-Pfad."""
    with st.expander(format_display_data_basis_path(log_source), expanded=False):
        st.markdown(
            format_display_data_basis_caption(
                log_source,
                merge_active=merge_active,
                history_slot_count=history_slot_count,
            )
        )


def _store_s2_data_basis_meta(
    *,
    merge_active: bool,
    history_slot_count: int | None,
) -> None:
    st.session_state["s2_data_basis_meta"] = {
        "merge_active": merge_active,
        "history_slot_count": history_slot_count,
    }


def render_live_display_data_basis_expander() -> None:
    """Datenbasis-Expander für Sunset-2-Sunset (nach Sankey in app.py)."""
    meta = st.session_state.get("s2_data_basis_meta")
    if meta is None:
        return
    log_source = optimization_history.describe_production_log_source()
    render_display_data_basis_expander(
        log_source,
        merge_active=bool(meta["merge_active"]),
        history_slot_count=meta.get("history_slot_count"),
    )


from ui.simulation_display_bundle import (  # noqa: E402
    OptimizationDisplayBundle,
    build_optimization_display_bundle,
    build_optimization_display_bundle_from_snapshot,
)

# Re-Exports für API-Stabilität (from ui.simulation_results import ...)
__all__ = [
    "OptimizationDisplayBundle",
    "SESSION_LIVE_DISPLAY_BUNDLE",
    "build_optimization_display_bundle",
    "build_optimization_display_bundle_from_snapshot",
    "format_display_data_basis_caption",
    "format_display_data_basis_path",
    "render_display_data_basis_expander",
    "render_live_display_data_basis_expander",
    "render_optimization_chart1",
    "render_optimization_chart2",
]
