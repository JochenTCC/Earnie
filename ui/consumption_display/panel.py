"""Streamlit-Orchestrierung für die gemeinsame Verbrauchs-UI."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from ui.number_format import localized_figure
from ui.consumption_display.adapters import (
    actual_monthly_from_csv,
    bundle_from_cons_data,
    bundle_from_csv_validation,
    bundle_from_modeled_profile,
    with_imported_pv_overlay,
    with_modeled_pv_from_all_scenarios,
)
from ui.consumption_display.aggregation import (
    HOURS_PER_YEAR,
    annual_kwh_actual,
    annual_kwh_from_bundle,
    short_period_label,
    trailing_year_period_label,
)
from ui.consumption_display.bundle_cache import (
    get_or_build_consumption_bundle,
    modeled_profile_cache_key,
)
from ui.consumption_display.charts import (
    csv_validation_monthly_chart,
    stacked_monthly_chart,
    week_scenario_consumer_timeseries_chart,
    week_timeseries_chart,
)
from ui.consumption_display.navigation import render_iso_week_navigation
from ui.consumption_display.types import (
    ConsumptionDisplayMode,
    ConsumptionSeriesBundle,
    ScenarioConsumerOverlayBundle,
)


def render_consumption_display(
    mode: ConsumptionDisplayMode,
    *,
    key_prefix: str,
    profile: dict | None = None,
    csv_series: list[tuple[str, float]] | None = None,
    cons_data: pd.DataFrame | None = None,
    reset_token: str | None = None,
    nav_bounds: tuple[datetime, datetime] | None = None,
    annual_kwh: float | None = None,
    actual_total_label: str = "Ist-Jahresverbrauch (CSV)",
    scenario_consumer_overlays: ScenarioConsumerOverlayBundle | None = None,
    scenarios_for_pv: dict[str, dict] | None = None,
    live_scenario_id: str | None = None,
    bundle: ConsumptionSeriesBundle | None = None,
) -> None:
    """Einheitliche Verbrauchsvisualisierung für drei Modi."""
    if bundle is None:
        bundle = _build_bundle(
            mode,
            profile=profile,
            csv_series=csv_series,
            cons_data=cons_data,
        )
    if scenarios_for_pv is not None:
        bundle = with_modeled_pv_from_all_scenarios(
            bundle,
            scenarios_for_pv,
            live_scenario_id=live_scenario_id,
        )
    bundle = _with_imported_pv(bundle, profile=profile, scenarios=scenarios_for_pv)
    token = reset_token if reset_token is not None else str(bundle.hour_count())
    _render_metrics(mode, bundle, annual_kwh=annual_kwh, actual_total_label=actual_total_label)
    _render_monthly_chart(mode, bundle, csv_series=csv_series)
    # Rolling 7/28 kinds are Analyse-first; SE/HK keep ISO-week browsing here.
    week = render_iso_week_navigation(
        bundle.timestamps,
        key_prefix=key_prefix,
        reset_token=token,
        nav_bounds=nav_bounds,
    )
    if week is not None:
        iso_year, iso_week = week
        if scenario_consumer_overlays is not None:
            st.plotly_chart(
                localized_figure(week_scenario_consumer_timeseries_chart(
                    bundle.timestamps,
                    scenario_consumer_overlays,
                    iso_year=iso_year,
                    iso_week=iso_week,
                )),
                width="stretch",
            )
        else:
            st.plotly_chart(
                localized_figure(week_timeseries_chart(bundle, iso_year=iso_year, iso_week=iso_week)),
                width="stretch",
            )


def _with_imported_pv(
    bundle: ConsumptionSeriesBundle,
    *,
    profile: dict | None,
    scenarios: dict[str, dict] | None,
) -> ConsumptionSeriesBundle:
    """Imported PV overlay; a configured but missing CSV is named, the charts still show."""
    try:
        return with_imported_pv_overlay(bundle, profile=profile, scenarios=scenarios)
    except FileNotFoundError as exc:
        st.warning(f"{exc} — die importierte PV-Linie fehlt im Diagramm.")
        return bundle


def _build_bundle(
    mode: ConsumptionDisplayMode,
    *,
    profile: dict | None,
    csv_series: list[tuple[str, float]] | None,
    cons_data: pd.DataFrame | None,
) -> ConsumptionSeriesBundle:
    if mode == ConsumptionDisplayMode.CSV_VALIDATION:
        if profile is None or csv_series is None:
            raise ValueError("csv_validation erfordert profile und csv_series.")
        return bundle_from_csv_validation(csv_series, profile)
    if mode == ConsumptionDisplayMode.CONS_DATA:
        if cons_data is None:
            raise ValueError("cons_data erfordert cons_data DataFrame.")
        return bundle_from_cons_data(cons_data)
    if mode == ConsumptionDisplayMode.MODELED_PROFILE:
        if profile is None:
            raise ValueError("modeled_profile erfordert profile.")
        key = modeled_profile_cache_key(profile)
        return get_or_build_consumption_bundle(
            key,
            lambda: bundle_from_modeled_profile(profile),
        )
    raise ValueError(f"Unbekannter Modus: {mode}")


# Relative deviation from which the metrics name it.
_DEVIATION_HINT_SHARE = 0.15


def _render_short_period_metrics(period: str, actual_kwh: float, model_kwh: float) -> None:
    """Metrics of a CSV shorter than a year: measured and model over the same period."""
    col_a, col_b = st.columns(2)
    col_a.metric(f"Ist-Verbrauch {period}", f"{actual_kwh:.0f} kWh")
    col_b.metric(f"Modell-Verbrauch {period}", f"{model_kwh:.0f} kWh")
    st.caption(
        "Die CSV umfasst weniger als ein Jahr. Beide Werte gelten für diesen Zeitraum, "
        "nicht für ein ganzes Jahr."
    )
    if model_kwh > 0 and abs(actual_kwh - model_kwh) / model_kwh > _DEVIATION_HINT_SHARE:
        st.info(
            f"Hinweis: Im Zeitraum {period} weicht das Modell ({model_kwh:.0f} kWh) "
            f"vom Ist ({actual_kwh:.0f} kWh) ab."
        )


def _render_metrics(
    mode: ConsumptionDisplayMode,
    bundle: ConsumptionSeriesBundle,
    *,
    annual_kwh: float | None,
    actual_total_label: str,
) -> None:
    if mode == ConsumptionDisplayMode.CSV_VALIDATION:
        actual_total = annual_kwh_actual(bundle)
        model_total = annual_kwh_from_bundle(bundle)
        short_period = short_period_label(bundle)
        if short_period is not None:
            _render_short_period_metrics(short_period, actual_total, model_total)
            return
        col_a, col_b = st.columns(2)
        col_a.metric(actual_total_label, f"{actual_total:.0f} kWh")
        col_b.metric("Modell-Jahresverbrauch", f"{model_total:.0f} kWh")
        period = trailing_year_period_label(bundle)
        if period and bundle.hour_count() > HOURS_PER_YEAR:
            st.caption(
                f"Jahreskennzahlen: letzte 8760 Stunden ({period}). "
                "Monats-/Wochencharts nutzen weiterhin die gesamte CSV."
            )
        if annual_kwh is not None and annual_kwh > 0:
            if abs(actual_total - annual_kwh) / annual_kwh > _DEVIATION_HINT_SHARE:
                st.info(
                    f"Hinweis: Konfigurierter Jahresverbrauch ({annual_kwh:.0f} kWh) "
                    f"weicht vom Ist ({actual_total:.0f} kWh) ab."
                )
        return
    if mode == ConsumptionDisplayMode.MODELED_PROFILE:
        st.metric("Modell-Jahresverbrauch", f"{annual_kwh_from_bundle(bundle):.0f} kWh")


def _render_monthly_chart(
    mode: ConsumptionDisplayMode,
    bundle: ConsumptionSeriesBundle,
    *,
    csv_series: list[tuple[str, float]] | None,
) -> None:
    if mode == ConsumptionDisplayMode.CSV_VALIDATION:
        if csv_series is None:
            return
        actual_monthly = actual_monthly_from_csv(csv_series)
        st.plotly_chart(
            localized_figure(csv_validation_monthly_chart(bundle, actual_monthly)),
            width="stretch",
        )
        return
    title = (
        "Monatsverbrauch: cons_data (kWh)"
        if mode == ConsumptionDisplayMode.CONS_DATA
        else "Monatsverbrauch: Modell (kWh)"
    )
    st.plotly_chart(localized_figure(stacked_monthly_chart(bundle, title=title)), width="stretch")
