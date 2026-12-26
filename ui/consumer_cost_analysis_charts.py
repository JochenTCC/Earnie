"""Plotly charts and KPI renderers for Analyse Verbrauch & Kosten."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import plotly.graph_objects as go
import streamlit as st
from tared.ui.number_columns import localized_number_column

import config
from ui.chart_colors import (
    CHART_PV_FILL_COLOR,
    CHART_PV_LINE_COLOR,
    COLOR_BASELOAD,
    COLOR_GRID_IMPORT,
    COLOR_PV,
    MUTED_BATTERY_CHARGE_GRID,
    MUTED_BATTERY_CHARGE_PV,
    MUTED_BATTERY_EXPORT,
    MUTED_BATTERY_LOAD,
    MUTED_BATTERY_STANDBY,
    MUTED_EXPORT_PV,
    flex_bar_chart_color,
)
from ui.chart_flow_segments import _BRIGHT_BAR_OPACITY, _MUTED_BAR_OPACITY
from ui.consumer_cost_analysis_data import (
    BASELOAD_ID,
    CostAnalysisSeries,
    CostAnalysisSlot,
    PeriodTotals,
    aggregate_slots,
    cost_analysis_consumers,
    filter_slots_trailing_days,
    filter_slots_window,
)
from ui.consumer_cost_battery_metrics import (
    BatteryPeriodMetrics,
    build_battery_period_metrics,
)
from ui.consumption_display.period import TimeWindow, format_window_label
from ui.number_format import format_decimal, format_euro, localized_figure


def _label(labels: Mapping[str, str], consumer_id: str) -> str:
    return labels.get(consumer_id, consumer_id)


def _consumer_color(consumer_id: str, consumers_by_id: Mapping[str, Mapping[str, Any]]) -> str:
    if consumer_id == BASELOAD_ID:
        return COLOR_BASELOAD
    consumer = consumers_by_id.get(consumer_id)
    if consumer is None:
        return COLOR_GRID_IMPORT
    return flex_bar_chart_color(consumer)


def _consumers_by_id() -> dict[str, Mapping[str, Any]]:
    return {str(c["id"]): c for c in cost_analysis_consumers()}


def _ordered_consumer_ids(slots: Sequence[CostAnalysisSlot]) -> list[str]:
    order: list[str] = []
    seen: set[str] = set()
    for slot in slots:
        for share in slot.shares:
            if share.consumer_id in seen:
                continue
            seen.add(share.consumer_id)
            order.append(share.consumer_id)
    if BASELOAD_ID in order:
        order.remove(BASELOAD_ID)
        order.insert(0, BASELOAD_ID)
    return order


def window_usage_vs_price_pv_chart(
    slots: Sequence[CostAnalysisSlot],
    *,
    labels: Mapping[str, str],
    window: TimeWindow,
) -> go.Figure:
    """Stacked consumer kWh bars, export below zero, PV (kWh per slot) and price overlays.

    Colors follow Monitor Chart 1 (history zone).
    """
    fig = go.Figure()
    if not slots:
        fig.update_layout(title="Keine Daten")
        return fig

    x_values = [slot.slot_start for slot in slots]
    consumer_ids = _ordered_consumer_ids(slots)
    by_id = _consumers_by_id()
    energy_by_id: dict[str, list[float]] = {cid: [] for cid in consumer_ids}
    for slot in slots:
        share_map = {s.consumer_id: s for s in slot.shares}
        for cid in consumer_ids:
            share = share_map.get(cid)
            if share is None:
                energy_by_id[cid].append(0.0)
            else:
                energy_by_id[cid].append(
                    share.pv_kwh + share.battery_kwh + share.grid_kwh
                )

    for cid in consumer_ids:
        fig.add_bar(
            name=_label(labels, cid),
            x=x_values,
            y=energy_by_id[cid],
            marker_color=_consumer_color(cid, by_id),
            opacity=_BRIGHT_BAR_OPACITY,
            yaxis="y",
        )

    # Export below zero, styled like the muted Chart-1 export segments.
    for name, values, color in (
        ("Einspeisung (PV)", [slot.export_from_pv_kwh for slot in slots], MUTED_EXPORT_PV),
        (
            "Einspeisung (Batterie)",
            [slot.export_from_battery_kwh for slot in slots],
            MUTED_BATTERY_EXPORT,
        ),
    ):
        if not any(v > 1e-9 for v in values):
            continue
        fig.add_bar(
            name=name,
            x=x_values,
            y=[-v for v in values],
            marker_color=color,
            opacity=_MUTED_BAR_OPACITY,
            yaxis="y",
        )

    # PV as kWh per slot: same unit as the consumer bars on the shared axis.
    fig.add_scatter(
        name="PV (kWh)",
        x=x_values,
        y=[slot.pv_kwh for slot in slots],
        mode="lines",
        line={"color": CHART_PV_LINE_COLOR, "width": 2},
        fill="tozeroy",
        fillcolor=CHART_PV_FILL_COLOR,
        yaxis="y",
    )
    fig.add_scatter(
        name="Importpreis",
        x=x_values,
        y=[slot.price_cent for slot in slots],
        mode="lines",
        line={"color": "red", "width": 1.5, "shape": "hv"},
        yaxis="y2",
    )
    fig.update_layout(
        title=f"Verbrauch vs. Preis & PV — {format_window_label(window)}",
        barmode="relative",
        height=380,
        margin={"l": 40, "r": 50, "t": 50, "b": 40},
        yaxis={"title": "kWh je Viertelstunde", "side": "left"},
        yaxis2={
            "title": "Cent/kWh",
            "overlaying": "y",
            "side": "right",
            "showgrid": False,
        },
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
        xaxis={"type": "date", "tickformat": "%a %d.%m. %H:%M"},
    )
    return fig


def window_source_mix_chart(
    slots: Sequence[CostAnalysisSlot],
    *,
    labels: Mapping[str, str],
    window: TimeWindow,
) -> go.Figure:
    """Stacked PV / battery / grid energy per consumer for the window."""
    totals = aggregate_slots(slots)
    fig = go.Figure()
    consumer_ids = list(totals.by_consumer.keys())
    if BASELOAD_ID in consumer_ids:
        consumer_ids.remove(BASELOAD_ID)
        consumer_ids.insert(0, BASELOAD_ID)
    x_labels = [_label(labels, cid) for cid in consumer_ids]
    fig.add_bar(
        name="PV",
        x=x_labels,
        y=[totals.by_consumer[cid].pv_kwh for cid in consumer_ids],
        marker_color=COLOR_PV,
    )
    fig.add_bar(
        name="Batterie",
        x=x_labels,
        y=[totals.by_consumer[cid].battery_kwh for cid in consumer_ids],
        marker_color=MUTED_BATTERY_LOAD,
    )
    fig.add_bar(
        name="Netz",
        x=x_labels,
        y=[totals.by_consumer[cid].grid_kwh for cid in consumer_ids],
        marker_color=COLOR_GRID_IMPORT,
    )
    fig.update_layout(
        title=f"Herkunft je Verbraucher — {format_window_label(window)}",
        barmode="stack",
        height=340,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        yaxis_title="kWh",
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
    )
    return fig


def window_cost_chart(
    slots: Sequence[CostAnalysisSlot],
    *,
    labels: Mapping[str, str],
    window: TimeWindow,
) -> go.Figure:
    """Per-consumer grid-attributed € for the window (option I)."""
    totals = aggregate_slots(slots)
    fig = go.Figure()
    consumer_ids = list(totals.by_consumer.keys())
    if BASELOAD_ID in consumer_ids:
        consumer_ids.remove(BASELOAD_ID)
        consumer_ids.insert(0, BASELOAD_ID)
    by_id = _consumers_by_id()
    fig.add_bar(
        name="Netzanteil-Kosten",
        x=[_label(labels, cid) for cid in consumer_ids],
        y=[totals.by_consumer[cid].cost_euro for cid in consumer_ids],
        marker_color=[_consumer_color(cid, by_id) for cid in consumer_ids],
    )
    fig.update_layout(
        title=f"Kosten (nur Netzanteil) — {format_window_label(window)}",
        height=320,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        yaxis_title="€",
        showlegend=False,
    )
    return fig


def battery_flow_chart(
    totals: PeriodTotals,
    *,
    title: str,
    standby_a_kwh: float = 0.0,
) -> go.Figure:
    """Stacked charge (PV/grid) and discharge (load/export/standby) for the period."""
    categories = ["Laden", "Entladen"]
    fig = go.Figure()
    fig.add_bar(
        name="PV",
        x=categories,
        y=[totals.charge_from_pv_kwh, 0.0],
        marker_color=MUTED_BATTERY_CHARGE_PV,
    )
    fig.add_bar(
        name="Netz (Laden)",
        x=categories,
        y=[totals.charge_from_grid_kwh, 0.0],
        marker_color=MUTED_BATTERY_CHARGE_GRID,
    )
    fig.add_bar(
        name="Verbrauch",
        x=categories,
        y=[0.0, totals.discharge_to_load_kwh],
        marker_color=MUTED_BATTERY_LOAD,
    )
    fig.add_bar(
        name="Netz (Einspeisung)",
        x=categories,
        y=[0.0, totals.export_from_battery_kwh],
        marker_color=MUTED_BATTERY_EXPORT,
    )
    fig.add_bar(
        name="Standby",
        x=categories,
        y=[0.0, max(0.0, float(standby_a_kwh))],
        marker_color=MUTED_BATTERY_STANDBY,
    )
    fig.update_layout(
        title=title,
        barmode="stack",
        height=280,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        yaxis_title="kWh",
        showlegend=True,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
    )
    return fig


def battery_flow_balance_caption(metrics: BatteryPeriodMetrics) -> str:
    """German note: measured balance, SoC correction, η vs nominal, standby A vs B."""
    charge = float(metrics.charge_kwh)
    discharge = float(metrics.discharge_kwh)
    delta = charge - discharge
    parts = [
        f"Batterie gemessen: Laden {format_decimal(charge)} kWh · "
        f"Entladen {format_decimal(discharge)} kWh · Δ {format_decimal(delta, signed=True)} kWh."
    ]
    if metrics.stored_delta_kwh is not None:
        parts.append(
            f"SoC {format_decimal(metrics.soc_start_percent, 0)} % → "
            f"{format_decimal(metrics.soc_end_percent, 0)} % "
            f"(Speicherinhalt {format_decimal(metrics.stored_delta_kwh, signed=True)} kWh, "
            "für Wirkungsgrad und Standby herausgerechnet)."
        )
    elif metrics.soc_start_percent is not None and metrics.soc_end_percent is not None:
        parts.append(
            "Wirkungsgrad und Standby ohne SoC-Korrektur "
            "(Batteriekapazität fehlt im Hauskonfigurator)."
        )
    else:
        parts.append(
            "Wirkungsgrad und Standby ohne SoC-Korrektur "
            "(kein SoC an beiden Fenstergrenzen im Log)."
        )
    if metrics.eta_measured is not None:
        parts.append(
            f"Gemessener Wirkungsgrad ≈ {format_decimal(metrics.eta_measured, 3)} "
            f"(Empfehlung für HK); nominal {format_decimal(metrics.eta_nominal, 3)}."
        )
    else:
        parts.append(
            f"Wirkungsgrad nicht ableitbar (Laden/Entladen unvollständig); "
            f"nominal {format_decimal(metrics.eta_nominal, 3)}."
        )
    parts.append(
        f"Standby HK {format_decimal(metrics.standby_a_kwh)} kWh "
        f"({format_decimal(metrics.standby_nominal_kw, 3)} kW × Fenster) · "
        f"Rest nach Roundtrip {format_decimal(metrics.standby_b_kwh)} kWh."
    )
    if metrics.recommended_standby_kw is not None:
        parts.append(
            f"Empfehlung Standby-Leistung ≈ {format_decimal(metrics.recommended_standby_kw, 3)} kW "
            f"(nominal {format_decimal(metrics.standby_nominal_kw, 3)} kW)."
        )
    if metrics.standby_hint:
        if metrics.recommended_standby_kw is not None:
            parts.append(
                "Hinweis: Standby HK und Rest weichen um mehr als 20 % ab — "
                f"im Hauskonfigurator auf ≈ {format_decimal(metrics.recommended_standby_kw, 3)} kW prüfen."
            )
        else:
            parts.append(
                "Hinweis: Standby HK und Rest weichen um mehr als 20 % ab — "
                "Standby-Leistung im Hauskonfigurator prüfen "
                f"(nominal {format_decimal(metrics.standby_nominal_kw, 3)} kW)."
            )
    parts.extend(_clipped_discharge_hint(metrics))
    return " ".join(parts)


def several_batteries_caption(metrics: BatteryPeriodMetrics, battery_count: int) -> str:
    """German note for several house batteries: measured sums, no value to enter.

    Efficiency and standby are entered per battery; the energies are those of the plant.
    """
    delta = float(metrics.charge_kwh) - float(metrics.discharge_kwh)
    parts = [
        f"Batterien gemessen (Summe aus {battery_count}): "
        f"Laden {format_decimal(metrics.charge_kwh)} kWh · "
        f"Entladen {format_decimal(metrics.discharge_kwh)} kWh · "
        f"Δ {format_decimal(delta, signed=True)} kWh.",
        f"Standby HK {format_decimal(metrics.standby_a_kwh)} kWh "
        f"(Summe {format_decimal(metrics.standby_nominal_kw, 3)} kW × Fenster).",
        "Keine Empfehlung für Wirkungsgrad und Standby: Die Messung gilt für alle Batterien "
        "zusammen, eingetragen werden die Werte je Batterie.",
        *_clipped_discharge_hint(metrics),
    ]
    return " ".join(parts)


def _clipped_discharge_hint(metrics: BatteryPeriodMetrics) -> list[str]:
    if not _clipped_discharge_significant(metrics):
        return []
    return [
        f"Hinweis: {format_decimal(metrics.clipped_discharge_kwh)} kWh gemessene Entladung "
        "fehlen in den Balken, weil PV und Netz die Last laut Messung schon decken — "
        "PV-Messung prüfen (zählt sie die Batterieentladung mit?)."
    ]


_CLIPPED_DISCHARGE_MIN_KWH = 0.1
_CLIPPED_DISCHARGE_MIN_SHARE = 0.05


def idle_drain_learner_caption(learned: Mapping[str, Any], configured_kw: float) -> str:
    """German note: learned idle drain (above the minimum SoC) next to the configured value."""
    from runtime_store.idle_drain_learner import MIN_EPISODES_FOR_VALUE

    configured = (
        f"Eingetragen: {format_decimal(configured_kw, 3)} kW (Hauskonfigurator → Selbstentladung)."
    )
    if learned.get("unsupported"):
        return f"Selbstentladung: kein Lernwert ({learned['unsupported']}). {configured}"
    count = int(learned.get("episodes") or 0)
    uncounted = int(learned.get("uncounted") or 0)
    older = (
        f" {uncounted} ältere Messung(en) ohne Min-SoC-Prüfung nicht gezählt."
        if uncounted
        else ""
    )
    drain = learned.get("drain_kw")
    if drain is None:
        return (
            f"Selbstentladung (gelernt oberhalb Min-SoC): noch zu wenige Messungen "
            f"({count} von {MIN_EPISODES_FOR_VALUE}).{older} {configured}"
        )
    low, high = learned["range_kw"]
    recent = " · ".join(format_decimal(v, 3) for v in learned.get("recent_kw") or [])
    return (
        f"Selbstentladung (gelernt oberhalb Min-SoC): {format_decimal(drain, 3)} kW — Median aus "
        f"{count} Messungen ({format_decimal(low, 3)}–{format_decimal(high, 3)} kW), "
        f"letzte: {recent} kW.{older} {configured}"
    )


def _clipped_discharge_significant(metrics: BatteryPeriodMetrics) -> bool:
    clipped = float(metrics.clipped_discharge_kwh)
    if clipped <= _CLIPPED_DISCHARGE_MIN_KWH:
        return False
    return clipped > _CLIPPED_DISCHARGE_MIN_SHARE * float(metrics.discharge_kwh)


def _format_coverage(series: CostAnalysisSeries) -> str:
    if series.data_start is None or series.data_end is None:
        return "Keine Produktiv-Log-Daten."
    start = series.data_start.strftime("%d.%m.%Y %H:%M")
    end = series.data_end.strftime("%d.%m.%Y %H:%M")
    return (
        f"Datengrundlage Produktiv-Log: {start} – {end} "
        f"({len(series.slots)} Slots). Kosten ≈ Netzanteil × Importpreis "
        f"(PV/Batterie am Verbrauchsort 0 €; keine Rechnungskorrektur)."
    )


def render_period_kpis(
    series: CostAnalysisSeries,
    *,
    window_slots: Sequence[CostAnalysisSlot],
    window: TimeWindow,
    now: datetime,
) -> None:
    """Selected-window and trailing-365-day rough totals plus per-consumer table."""
    selected = aggregate_slots(window_slots)
    year_slots = filter_slots_trailing_days(series.slots, end=now, days=365)
    trailing_year = aggregate_slots(year_slots)

    st.caption(_format_coverage(series))
    c1, c2 = st.columns(2)
    c1.metric(
        format_window_label(window),
        format_euro(selected.cost_euro),
        help=f"{format_decimal(selected.energy_kwh, 1)} kWh · {selected.slot_count} Slots",
    )
    c2.metric(
        "Letzte 365 Tage",
        format_euro(trailing_year.cost_euro),
        help=(
            f"{format_decimal(trailing_year.energy_kwh, 1)} kWh · {trailing_year.slot_count} Slots "
            "(nur vorhandene Log-Daten)"
        ),
    )

    rows = []
    for cid, share in sorted(selected.by_consumer.items(), key=lambda item: item[0]):
        rows.append(
            {
                "Verbraucher": _label(series.consumer_labels, cid),
                "kWh": round(share.pv_kwh + share.battery_kwh + share.grid_kwh, 2),
                "PV kWh": round(share.pv_kwh, 2),
                "Batterie kWh": round(share.battery_kwh, 2),
                "Netz kWh": round(share.grid_kwh, 2),
                "Kosten €": round(share.cost_euro, 2),
            }
        )
    if rows:
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            column_config={
                column: localized_number_column(decimals=2)
                for column in ("kWh", "PV kWh", "Batterie kWh", "Netz kWh", "Kosten €")
            },
        )


def render_window_analysis(
    series: CostAnalysisSeries,
    *,
    window: TimeWindow,
    now: datetime,
) -> None:
    """Window charts, KPIs, and battery panel for the selected rolling period."""
    window_slots = filter_slots_window(series.slots, window)
    if not window_slots:
        st.info(f"Keine Log-Slots für {format_window_label(window)}.")
        return

    labels = series.consumer_labels
    st.plotly_chart(
        localized_figure(window_usage_vs_price_pv_chart(
            window_slots, labels=labels, window=window
        )),
        width="stretch",
    )
    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            localized_figure(window_source_mix_chart(window_slots, labels=labels, window=window)),
            width="stretch",
        )
    with right:
        st.plotly_chart(
            localized_figure(window_cost_chart(window_slots, labels=labels, window=window)),
            width="stretch",
        )

    render_period_kpis(
        series,
        window_slots=window_slots,
        window=window,
        now=now,
    )
    window_totals = aggregate_slots(window_slots)
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    battery_params = config.get_battery_params()
    batteries = house_balance_batteries(config.get_battery_params_list())
    several = len(batteries) > 1
    standby_kw = (
        sum(float(b.get("standby_power_kw") or 0.0) for b in batteries)
        if several
        else float(battery_params.get("standby_power_kw") or 0.0)
    )
    metrics = build_battery_period_metrics(
        window_totals,
        eta_nominal=float(battery_params.get("efficiency") or 0.0),
        standby_power_kw=standby_kw,
        capacity_kwh=battery_params.get("battery_capacity_kwh"),
    )
    st.plotly_chart(
        localized_figure(battery_flow_chart(
            window_totals,
            title=f"Batterie-Energieflüsse — {format_window_label(window)}",
            standby_a_kwh=metrics.standby_a_kwh,
        )),
        width="stretch",
    )
    st.caption(
        several_batteries_caption(metrics, len(batteries))
        if several
        else battery_flow_balance_caption(metrics)
    )
    from optimizer.battery import idle_drain_kw
    from runtime_store.idle_drain_learner import learned_idle_drain

    st.caption(idle_drain_learner_caption(learned_idle_drain(), idle_drain_kw(battery_params)))
