"""Plotly-Charts für die gemeinsame Verbrauchs-UI."""
from __future__ import annotations

import plotly.graph_objects as go

from ui.chart_colors import COLOR_BASELOAD, CONSUMER_PALETTE, PV_YELLOW_PALETTE
from ui.consumption_display.aggregation import (
    MonthlyCoverage,
    monthly_kwh_by_consumer,
    monthly_kwh_from_series,
    monthly_kwh_with_coverage,
    monthly_pv_kwh,
    monthly_total_kwh,
    parse_timestamp,
)
from ui.consumption_display.types import (
    BaselineOptimizedOverlay,
    ConsumptionSeriesBundle,
    ScenarioConsumerOverlayBundle,
)
from ui.consumption_validation_charts import format_iso_week_label
from ui.number_format import format_decimal
from ui.consumption_display.charts_heat_content import (  # noqa: F401  (re-exported)
    _HC_FAN_ALPHA_MAX,
    _HC_FAN_ALPHA_MIN,
    _HC_MEAS_COLOR,
    _HC_SIM_COLOR,
    _add_heat_content_forecast_fan,
    live_heat_content_chart,
)
from ui.consumption_display.charts_color import (  # noqa: F401  (re-exported)
    _color_with_alpha,
)

_PV_COLOR = PV_YELLOW_PALETTE[0]
_BASELOAD_KEY = "baseload"
_SCENARIO_LINE_DASHES = ("solid", "dash", "dot", "dashdot", "longdash", "longdashdot")
_SCENARIO_LINE_ALPHA = 0.5  # 50% transparency




def _pv_yellow(index: int) -> str:
    return PV_YELLOW_PALETTE[index % len(PV_YELLOW_PALETTE)]


def _config_has_multiple_pvs(config_key: str) -> bool:
    return "+" in config_key


def _consumer_color(consumer_id: str, index: int) -> str:
    if consumer_id == _BASELOAD_KEY:
        return COLOR_BASELOAD
    return CONSUMER_PALETTE[index % len(CONSUMER_PALETTE)]


def _consumer_label(bundle: ConsumptionSeriesBundle, consumer_id: str) -> str:
    if consumer_id == _BASELOAD_KEY:
        return bundle.consumer_labels.get(_BASELOAD_KEY, "Basislast")
    return bundle.consumer_labels.get(consumer_id, consumer_id)


def _stack_keys(bundle: ConsumptionSeriesBundle) -> list[str]:
    return [*bundle.consumer_ids(), _BASELOAD_KEY]


def _add_monthly_consumer_bars(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    *,
    months: list[str],
    by_month: dict[str, dict[str, float]],
) -> None:
    for index, key in enumerate(_stack_keys(bundle)):
        if key == _BASELOAD_KEY:
            values = [by_month.get(month, {}).get(_BASELOAD_KEY, 0.0) for month in months]
            label = _consumer_label(bundle, _BASELOAD_KEY)
            color = COLOR_BASELOAD
        else:
            values = [by_month.get(month, {}).get(key, 0.0) for month in months]
            label = _consumer_label(bundle, key)
            color = _consumer_color(key, index)
        fig.add_bar(name=label, x=months, y=values, marker_color=color)


def _monthly_pv_months(
    bundle: ConsumptionSeriesBundle,
    months: list[str],
) -> list[str]:
    """PV-Config-Monate als Rückfall, wenn der Verbraucher-Stack leer ist."""
    if months or not bundle.pv_by_config:
        return months
    month_keys: set[str] = set()
    for series in bundle.pv_by_config.values():
        month_keys.update(monthly_kwh_from_series(series, bundle.timestamps))
    return sorted(month_keys)


def _add_monthly_pv_traces(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    months: list[str],
) -> None:
    if bundle.pv_by_config:
        for index, (config_id, series) in enumerate(bundle.pv_by_config.items()):
            pv_monthly = monthly_kwh_from_series(series, bundle.timestamps)
            label = bundle.pv_config_labels.get(config_id) or config_id
            fig.add_scatter(
                name=label,
                x=months,
                y=[pv_monthly.get(month, 0.0) for month in months],
                mode="lines+markers",
                line={"color": _pv_yellow(index), "width": 2},
                yaxis="y",
            )
        return
    pv_monthly = monthly_pv_kwh(bundle)
    if pv_monthly:
        fig.add_scatter(
            name="PV-Erzeugung",
            x=months,
            y=[pv_monthly.get(month, 0.0) for month in months],
            mode="lines+markers",
            line={"color": _PV_COLOR, "width": 2},
            yaxis="y",
        )


def _add_monthly_imported_pv(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    months: list[str],
) -> None:
    if bundle.pv_imported is None:
        return
    coverage = monthly_kwh_with_coverage(bundle.pv_imported, bundle.timestamps)
    if not coverage:
        return
    _add_imported_pv_monthly_scatter(fig, coverage, months or sorted(coverage.keys()))


def _add_imported_pv_monthly_scatter(
    fig: go.Figure,
    coverage: dict[str, MonthlyCoverage],
    x_months: list[str],
) -> None:
    """Monthly "PV importiert": gap for uncovered months, hollow marker for partial ones."""
    y_values: list[float | None] = []
    symbols: list[str] = []
    hover: list[str] = []
    for month in x_months:
        entry = coverage.get(month)
        if entry is None or entry.covered_hours == 0:
            y_values.append(None)
            symbols.append("circle")
            hover.append(f"{month}: keine Daten in der PV-CSV")
            continue
        y_values.append(entry.kwh)
        text = f"{month}: {format_decimal(entry.kwh, 0)} kWh"
        if entry.is_partial:
            symbols.append("circle-open")
            text += (
                f"<br>Teilmonat: {entry.covered_hours} von {entry.total_hours}"
                " Stunden aus der CSV"
            )
        else:
            symbols.append("circle")
        hover.append(text)
    fig.add_scatter(
        name="PV importiert",
        x=x_months,
        y=y_values,
        mode="lines+markers",
        line={"color": _PV_COLOR, "width": 2, "dash": "dot"},
        marker={"symbol": symbols, "size": 8},
        text=hover,
        hovertemplate="%{text}<extra>PV importiert</extra>",
        yaxis="y",
    )


def stacked_monthly_chart(
    bundle: ConsumptionSeriesBundle,
    *,
    title: str = "Monatsverbrauch (kWh)",
) -> go.Figure:
    """Gestapelte Monatsbalken je Verbraucher + Basislast; PV als Config-Summen."""
    months = sorted(monthly_total_kwh(bundle).keys())
    by_month = monthly_kwh_by_consumer(bundle)
    fig = go.Figure()
    _add_monthly_consumer_bars(fig, bundle, months=months, by_month=by_month)

    months = _monthly_pv_months(bundle, months)
    _add_monthly_pv_traces(fig, bundle, months)
    _add_monthly_imported_pv(fig, bundle, months)

    fig.update_layout(
        barmode="stack",
        title=title,
        xaxis_title="Monat",
        yaxis_title="kWh",
        height=380,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
    )
    return fig


def csv_validation_monthly_chart(
    bundle: ConsumptionSeriesBundle,
    actual_monthly: dict[str, float],
) -> go.Figure:
    """Gruppiert: Ist-Gesamt vs. Modell gestapelt (je Verbraucher + Basislast)."""
    months = sorted(set(actual_monthly) | set(monthly_total_kwh(bundle).keys()))
    by_month = monthly_kwh_by_consumer(bundle)
    fig = go.Figure()
    fig.add_bar(
        name="Ist-Verbrauch",
        x=months,
        y=[actual_monthly.get(month, 0.0) for month in months],
        marker_color="#6b8cae",
        offsetgroup="ist",
    )
    for index, key in enumerate(_stack_keys(bundle)):
        if key == _BASELOAD_KEY:
            values = [by_month.get(month, {}).get(_BASELOAD_KEY, 0.0) for month in months]
            label = f"Modell — {_consumer_label(bundle, _BASELOAD_KEY)}"
            color = COLOR_BASELOAD
        else:
            values = [by_month.get(month, {}).get(key, 0.0) for month in months]
            label = f"Modell — {_consumer_label(bundle, key)}"
            color = _consumer_color(key, index)
        fig.add_bar(
            name=label,
            x=months,
            y=values,
            marker_color=color,
            offsetgroup="model",
        )
    if bundle.pv_imported is not None:
        coverage = monthly_kwh_with_coverage(bundle.pv_imported, bundle.timestamps)
        if coverage:
            _add_imported_pv_monthly_scatter(fig, coverage, months)
    fig.update_layout(
        barmode="stack",
        title="Monatsverbrauch: Ist vs. Modell (kWh)",
        xaxis_title="Monat",
        yaxis_title="kWh",
        height=380,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
    )
    return fig


def _add_consumer_timeseries(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    x_values: list,
) -> None:
    for index, key in enumerate(_stack_keys(bundle)):
        if key == _BASELOAD_KEY:
            values = bundle.baseload
            label = _consumer_label(bundle, _BASELOAD_KEY)
            color = COLOR_BASELOAD
        else:
            values = bundle.consumer_series[key]
            label = _consumer_label(bundle, key)
            color = _consumer_color(key, index)
        fig.add_scatter(
            name=label,
            x=x_values,
            y=values,
            mode="lines",
            line={"width": 1.5, "color": color},
        )


def _add_pv_timeseries(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    x_values: list,
) -> None:
    """Per-Anlage/Config-Linien oder PV-Summe, plus importierte PV."""
    pv_color_index = 0
    if bundle.pv_by_system:
        for system_id, values in bundle.pv_by_system.items():
            label = bundle.pv_system_labels.get(system_id) or system_id
            fig.add_scatter(
                name=label,
                x=x_values,
                y=values,
                mode="lines",
                line={"color": _pv_yellow(pv_color_index), "width": 2},
            )
            pv_color_index += 1
        for config_id, values in bundle.pv_by_config.items():
            if not _config_has_multiple_pvs(config_id):
                continue
            label = bundle.pv_config_labels.get(config_id) or config_id
            fig.add_scatter(
                name=label,
                x=x_values,
                y=values,
                mode="lines",
                line={"color": _pv_yellow(pv_color_index), "width": 2.5, "dash": "dash"},
            )
            pv_color_index += 1
    elif bundle.pv is not None:
        fig.add_scatter(
            name="PV-Erzeugung",
            x=x_values,
            y=bundle.pv,
            mode="lines",
            line={"color": _PV_COLOR, "width": 2},
        )
    if bundle.pv_imported is not None:
        fig.add_scatter(
            name="PV importiert",
            x=x_values,
            y=bundle.pv_imported,
            mode="lines",
            line={"color": _PV_COLOR, "width": 2, "dash": "dot"},
        )


def _temp_trace_style(series_key: str) -> dict:
    from data.modeled_temperatures import (
        TEMP_AMBIENT,
        TEMP_HEAT_STORAGE,
        TEMP_HOUSE,
        TEMP_HOUSE_SETPOINT,
    )

    if series_key == TEMP_AMBIENT:
        return {"color": "#1f77b4", "width": 2, "dash": "solid"}
    if series_key == TEMP_HOUSE_SETPOINT:
        return {"color": "#2ca02c", "width": 2, "dash": "dash"}
    if series_key == TEMP_HOUSE:
        return {"color": "#17becf", "width": 2, "dash": "solid"}
    if series_key == TEMP_HEAT_STORAGE:
        return {"color": "#d62728", "width": 2, "dash": "solid"}
    return {"color": "#ff7f0e", "width": 2, "dash": "dot"}


def _temp_series_order(keys: list[str]) -> list[str]:
    from data.modeled_temperatures import (
        TEMP_AMBIENT,
        TEMP_HEAT_STORAGE,
        TEMP_HOUSE,
        TEMP_HOUSE_SETPOINT,
    )

    preferred = [TEMP_AMBIENT, TEMP_HOUSE_SETPOINT, TEMP_HOUSE, TEMP_HEAT_STORAGE]
    ordered = [key for key in preferred if key in keys]
    ordered.extend(sorted(key for key in keys if key not in preferred))
    return ordered


def _add_temp_timeseries(
    fig: go.Figure,
    bundle: ConsumptionSeriesBundle,
    x_values: list,
) -> None:
    if not bundle.temp_series:
        return
    for key in _temp_series_order(list(bundle.temp_series)):
        values = bundle.temp_series.get(key) or []
        if not values:
            continue
        label = bundle.temp_labels.get(key, key)
        fig.add_scatter(
            name=label,
            x=x_values,
            y=values,
            mode="lines",
            line=_temp_trace_style(key),
            yaxis="y2",
        )


def timeseries_chart(
    bundle: ConsumptionSeriesBundle,
    *,
    title: str,
) -> go.Figure:
    """Stündlicher Verlauf: Linien je Verbraucher + Basislast; PV und Ist separat."""
    if not bundle.timestamps:
        raise ValueError("Keine Daten für den gewählten Zeitraum.")
    x_values = [parse_timestamp(ts_raw) for ts_raw in bundle.timestamps]
    fig = go.Figure()
    _add_consumer_timeseries(fig, bundle, x_values)
    _add_pv_timeseries(fig, bundle, x_values)
    if bundle.actual_total is not None:
        fig.add_scatter(
            name="Ist-Verbrauch",
            x=x_values,
            y=bundle.actual_total,
            mode="lines",
            line={"color": "#6b8cae", "width": 2, "dash": "dash"},
        )
    _add_temp_timeseries(fig, bundle, x_values)
    has_temps = bool(bundle.temp_series)
    layout: dict = {
        "title": title,
        "xaxis_title": "Zeit",
        "yaxis_title": "kW",
        "height": 360,
        "margin": {"l": 40, "r": 56 if has_temps else 20, "t": 50, "b": 40},
        "xaxis": {
            "type": "date",
            "tickformat": "%a %d.%m.",
            "dtick": 86_400_000,
        },
    }
    if has_temps:
        layout["yaxis"] = {"title": "kW", "side": "left"}
        layout["yaxis2"] = {
            "title": "°C",
            "overlaying": "y",
            "side": "right",
            "showgrid": False,
        }
    fig.update_layout(**layout)
    return fig


def _slice_baseline_optimized_overlay(
    overlay: BaselineOptimizedOverlay,
    indices: list[int],
) -> BaselineOptimizedOverlay:
    if not indices:
        empty = {consumer_id: [] for consumer_id in overlay.consumer_ids}
        return BaselineOptimizedOverlay(
            scenario_label=overlay.scenario_label,
            consumer_ids=list(overlay.consumer_ids),
            consumer_labels=dict(overlay.consumer_labels),
            baseline_kw=empty,
            optimized_kw=dict(empty),
        )
    return BaselineOptimizedOverlay(
        scenario_label=overlay.scenario_label,
        consumer_ids=list(overlay.consumer_ids),
        consumer_labels=dict(overlay.consumer_labels),
        baseline_kw={
            consumer_id: [overlay.baseline_kw[consumer_id][index] for index in indices]
            for consumer_id in overlay.consumer_ids
        },
        optimized_kw={
            consumer_id: [overlay.optimized_kw[consumer_id][index] for index in indices]
            for consumer_id in overlay.consumer_ids
        },
    )


def week_baseline_optimized_timeseries_chart(
    timestamps: list[str],
    overlay: BaselineOptimizedOverlay,
    *,
    iso_year: int,
    iso_week: int,
) -> go.Figure:
    """Stündlicher Verlauf: Profil-Baseline (gestrichelt) vs. optimiert (durchgezogen)."""
    indices = [
        index
        for index, ts_raw in enumerate(timestamps)
        if parse_timestamp(ts_raw).isocalendar()[:2] == (iso_year, iso_week)
    ]
    if not indices:
        raise ValueError(f"Keine Daten für {format_iso_week_label(iso_year, iso_week)}.")
    sliced = _slice_baseline_optimized_overlay(overlay, indices)
    x_values = [parse_timestamp(timestamps[index]) for index in indices]
    fig = go.Figure()
    for consumer_index, consumer_id in enumerate(sliced.consumer_ids):
        color = _consumer_color(consumer_id, consumer_index)
        consumer_label = sliced.consumer_labels.get(consumer_id, consumer_id)
        fig.add_scatter(
            name=f"{consumer_label} — Baseline",
            x=x_values,
            y=sliced.baseline_kw[consumer_id],
            mode="lines",
            line={"width": 2, "color": color, "dash": "dash"},
        )
        fig.add_scatter(
            name=f"{consumer_label} — Optimiert",
            x=x_values,
            y=sliced.optimized_kw[consumer_id],
            mode="lines",
            line={"width": 2, "color": color, "dash": "solid"},
        )
    fig.update_layout(
        title=(
            f"Baseline vs. optimiert — {sliced.scenario_label} — "
            f"{format_iso_week_label(iso_year, iso_week)}"
        ),
        xaxis_title="Zeit",
        yaxis_title="kW",
        height=380,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        xaxis={
            "type": "date",
            "tickformat": "%a %d.%m.",
            "dtick": 86_400_000,
        },
    )
    return fig


def week_timeseries_chart(
    bundle: ConsumptionSeriesBundle,
    *,
    iso_year: int,
    iso_week: int,
) -> go.Figure:
    from ui.consumption_display.aggregation import slice_bundle_for_iso_week

    sliced = slice_bundle_for_iso_week(bundle, iso_year=iso_year, iso_week=iso_week)
    return timeseries_chart(
        sliced,
        title=f"Stündlicher Verlauf — {format_iso_week_label(iso_year, iso_week)}",
    )


def week_scenario_consumer_timeseries_chart(
    timestamps: list[str],
    overlay_bundle: ScenarioConsumerOverlayBundle,
    *,
    iso_year: int,
    iso_week: int,
) -> go.Figure:
    """Stündlicher Verlauf je Verbraucher × Szenario (Farbe=Verbraucher, Strich=Szenario)."""
    from ui.consumption_display.aggregation import (
        slice_scenario_consumer_overlay_bundle,
    )

    indices = [
        index
        for index, ts_raw in enumerate(timestamps)
        if parse_timestamp(ts_raw).isocalendar()[:2] == (iso_year, iso_week)
    ]
    if not indices:
        raise ValueError(f"Keine Daten für {format_iso_week_label(iso_year, iso_week)}.")
    sliced = slice_scenario_consumer_overlay_bundle(overlay_bundle, indices)
    x_values = [parse_timestamp(timestamps[index]) for index in indices]
    fig = go.Figure()
    for scenario_index, scenario in enumerate(sliced.scenarios):
        dash = _SCENARIO_LINE_DASHES[scenario_index % len(_SCENARIO_LINE_DASHES)]
        for consumer_index, consumer_id in enumerate(sliced.consumer_ids):
            color = _color_with_alpha(
                _consumer_color(consumer_id, consumer_index),
                _SCENARIO_LINE_ALPHA,
            )
            consumer_label = sliced.consumer_labels.get(consumer_id, consumer_id)
            fig.add_scatter(
                name=f"{scenario.label} — {consumer_label}",
                x=x_values,
                y=scenario.consumer_kw[consumer_id],
                mode="lines",
                line={"width": 2, "color": color, "dash": dash},
            )
    fig.update_layout(
        title=f"Stündlicher Verlauf — {format_iso_week_label(iso_year, iso_week)}",
        xaxis_title="Zeit",
        yaxis_title="kW",
        height=360,
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        xaxis={
            "type": "date",
            "tickformat": "%a %d.%m.",
            "dtick": 86_400_000,
        },
    )
    return fig


def stack_monthly_sum_matches_total(
    bundle: ConsumptionSeriesBundle,
    *,
    tolerance: float = 1e-6,
) -> bool:
    """Prüft, ob gestapelte Monatswerte ≈ Gesamtverbrauch sind."""
    totals = monthly_total_kwh(bundle)
    by_month = monthly_kwh_by_consumer(bundle)
    for month, total in totals.items():
        stack_sum = sum(by_month.get(month, {}).values())
        if abs(stack_sum - total) > tolerance:
            return False
    return True






