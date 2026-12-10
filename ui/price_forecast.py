"""UI: Preisprognose vs. Ist vs. Spiegelung (Dev, Phase 3)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from tared.ui.number_columns import localized_number_column
from plotly.subplots import make_subplots

from data.price_forecast_model import peak_regression_metrics
from data.price_forecast_viz import (
    DEFAULT_MODEL_PATH,
    build_forecast_evaluation,
    hourly_error_summary,
    list_training_datasets,
    load_model_or_fit,
    split_train_test,
)
from ui.help_hint import render_page_title_with_help
from ui.doc_links import get_page_docs, markdown_doc_link
from ui.number_format import format_cent_kwh, format_decimal, localized_figure


@st.cache_data(ttl=120, show_spinner="Lade Preis-Dataset …")
def _load_dataset(path_str: str) -> pd.DataFrame:
    from data.price_forecast_model import (
        FEATURE_VARIANT_BASE,
        load_training_dataset,
        resolve_feature_variant,
    )

    path = Path(path_str)
    peek = load_training_dataset(path, feature_variant=FEATURE_VARIANT_BASE)
    if resolve_feature_variant(peek) == FEATURE_VARIANT_BASE:
        return peek
    return load_training_dataset(path)


def _render_controls() -> tuple[Path, float, Path | None]:
    """Dataset-/Modell-Steuerung im Seiten-Body (ersetzt die frühere Sidebar)."""
    datasets = list_training_datasets()
    if not datasets:
        st.warning(
            "Kein Dataset in data/cache/. "
            "Zuerst `python -m scripts.build_price_training_dataset` ausführen."
        )
        st.stop()

    labels = [p.name for p in datasets]
    col_dataset, col_ratio = st.columns([2, 1])
    selected_name = col_dataset.selectbox("Training-Dataset", labels, index=len(labels) - 1)
    dataset_path = next(p for p in datasets if p.name == selected_name)

    train_ratio = col_ratio.slider(
        "Train-Anteil (chronologisch)",
        min_value=0.5,
        max_value=0.95,
        value=0.8,
        step=0.05,
    )
    use_saved_model = st.checkbox(
        "Gespeichertes Modell verwenden",
        value=DEFAULT_MODEL_PATH.exists(),
    )
    model_path = DEFAULT_MODEL_PATH if use_saved_model else None
    if use_saved_model and not DEFAULT_MODEL_PATH.exists():
        st.info(f"Kein Modell unter {DEFAULT_MODEL_PATH}")
    return dataset_path, train_ratio, model_path


def _metric_columns(model_metrics: dict, mirror_metrics: dict, test: pd.DataFrame) -> None:
    actual = test["actual_cent_kwh"].to_numpy(dtype=float)
    model_peak = peak_regression_metrics(actual, test["model_cent_kwh"].to_numpy(dtype=float))
    mirror_peak = peak_regression_metrics(actual, test["mirror_cent_kwh"].to_numpy(dtype=float))
    mae_gain = mirror_metrics["mae_cent_kwh"] - model_metrics["mae_cent_kwh"]
    cols = st.columns(4)
    cols[0].metric(
        "Modell MAE",
        format_cent_kwh(model_metrics['mae_cent_kwh']),
        delta=f"{format_decimal(mae_gain, signed=True)} vs Spiegel",
        delta_color="normal",
    )
    cols[1].metric("Spiegel MAE", format_cent_kwh(mirror_metrics['mae_cent_kwh']))
    cols[2].metric(
        "Peak-MAE Modell",
        format_cent_kwh(model_peak['mae_cent_kwh']),
        help=f"Obere {model_peak['peak_percentile']:.0f} % der Ist-Preise (≥ {format_cent_kwh(model_peak['peak_threshold_cent_kwh'], 1)})",
    )
    cols[3].metric(
        "Peak-MAE Spiegel",
        format_cent_kwh(mirror_peak['mae_cent_kwh']),
    )


def _price_timeseries_chart(test: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    x = test.index
    fig.add_trace(
        go.Scatter(x=x, y=test["actual_cent_kwh"], name="Ist (AT Day-Ahead)", line={"color": "#1f77b4"})
    )
    fig.add_trace(
        go.Scatter(x=x, y=test["model_cent_kwh"], name="Prognose (OLS)", line={"color": "#2ca02c"})
    )
    fig.add_trace(
        go.Scatter(x=x, y=test["mirror_cent_kwh"], name="Spiegelung", line={"color": "#ff7f0e", "dash": "dot"})
    )
    fig.update_layout(
        title="Holdout: Preis je Stunde",
        xaxis_title="Zeit",
        yaxis_title="EPEX Cent/kWh",
        height=420,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
        margin={"t": 60, "b": 40},
    )
    return fig


def _scatter_chart(test: pd.DataFrame) -> go.Figure:
    fig = make_subplots(cols=2, subplot_titles=("Modell vs. Ist", "Spiegel vs. Ist"))
    fig.add_trace(
        go.Scatter(
            x=test["actual_cent_kwh"],
            y=test["model_cent_kwh"],
            mode="markers",
            name="Modell",
            marker={"color": "#2ca02c", "size": 6, "opacity": 0.7},
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=test["actual_cent_kwh"],
            y=test["mirror_cent_kwh"],
            mode="markers",
            name="Spiegel",
            marker={"color": "#ff7f0e", "size": 6, "opacity": 0.7},
        ),
        row=1,
        col=2,
    )
    min_val = float(test["actual_cent_kwh"].min())
    max_val = float(test["actual_cent_kwh"].max())
    for col in (1, 2):
        fig.add_trace(
            go.Scatter(
                x=[min_val, max_val],
                y=[min_val, max_val],
                mode="lines",
                line={"color": "#888", "dash": "dash"},
                showlegend=False,
            ),
            row=1,
            col=col,
        )
    fig.update_xaxes(title_text="Ist Cent/kWh")
    fig.update_yaxes(title_text="Prognose Cent/kWh")
    fig.update_layout(height=380, showlegend=False, margin={"t": 50, "b": 40})
    return fig


def _hourly_mae_chart(summary: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Bar(x=summary["hour"], y=summary["model_mae"], name="Modell MAE"))
    fig.add_trace(go.Bar(x=summary["hour"], y=summary["mirror_mae"], name="Spiegel MAE"))
    fig.update_layout(
        barmode="group",
        title="Mittlerer absoluter Fehler je Tagesstunde (Holdout)",
        xaxis_title="Stunde",
        yaxis_title="MAE Cent/kWh",
        height=360,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02},
    )
    return fig


def _render_holdout_table(evaluation) -> None:
    with st.expander("Holdout-Tabelle"):
        show = evaluation.test[
            ["actual_cent_kwh", "model_cent_kwh", "mirror_cent_kwh", "model_error", "mirror_error"]
        ].copy()
        show.index = show.index.strftime("%Y-%m-%d %H:%M")
        st.dataframe(
            show.round(3),
            width="stretch",
            column_config={column: localized_number_column(decimals=3) for column in show.columns},
        )


def _render_live_bias_expander() -> None:
    with st.expander("Live bias (green-zone correction)"):
        st.caption(
            "Rolling Day-Ahead − OLS residual on predicted slots "
            "(`market_prices.live_bias_*`). Spec §11."
        )
        from data.price_forecast_live import (
            get_live_bias_cap_cent_kwh,
            get_live_bias_enabled,
            get_live_bias_lookback_hours,
            get_live_bias_seam_decay_hours,
            get_live_bias_seam_hours,
        )

        try:
            st.write(
                {
                    "live_bias_enabled": get_live_bias_enabled(),
                    "live_bias_lookback_hours": get_live_bias_lookback_hours(),
                    "live_bias_cap_cent_kwh": get_live_bias_cap_cent_kwh(),
                    "live_bias_seam_hours": get_live_bias_seam_hours(),
                    "live_bias_seam_decay_hours": get_live_bias_seam_decay_hours(),
                }
            )
        except ValueError as exc:
            st.warning(str(exc))
        st.code(
            "python -m scripts.compare_live_price_prognosis_research --hours 12 --with-live-bias",
            language="powershell",
        )


def render_price_forecast_block() -> None:
    docs = get_page_docs("price-forecast")
    help_text = (
        "Vergleicht **Ist-Preise** (AT Day-Ahead) mit **OLS-Prognose** "
        "(EU-Wind/Solar/Wetter + optional Last/Residuallast) und **Spiegelung** "
        "auf dem Holdout-Anteil."
    )
    if docs is not None:
        help_text = f"{help_text} Spec: {markdown_doc_link(docs.primary)}."
    render_page_title_with_help(
        "💹 Preis-Prognose (Dev)",
        help_text,
        key="price_forecast_help",
        page_docs_key="price-forecast",
    )
    dataset_path, train_ratio, model_path = _render_controls()

    try:
        frame = _load_dataset(str(dataset_path.resolve()))
        train, _ = split_train_test(frame, train_ratio=train_ratio)
        model = load_model_or_fit(train, model_path)
        evaluation = build_forecast_evaluation(frame, train_ratio=train_ratio, model=model)
    except (OSError, ValueError) as exc:
        st.error(str(exc))
        return

    st.caption(
        f"Dataset: `{dataset_path.name}` · {len(frame)} h gesamt · "
        f"Holdout: {len(evaluation.test)} h · Modell: {evaluation.model.feature_variant} "
        f"({evaluation.model.training_rows} Trainingszeilen) · "
        f"Bias-Korrektur: {format_cent_kwh(evaluation.model.bias_correction_cent_kwh, 3, signed=True)} "
        f"(Nicht-Peak < P{evaluation.model.bias_correction_peak_percentile:.0f})"
    )
    _metric_columns(evaluation.model_metrics, evaluation.mirror_metrics, evaluation.test)

    st.plotly_chart(localized_figure(_price_timeseries_chart(evaluation.test)), width="stretch")
    left, right = st.columns(2)
    with left:
        st.plotly_chart(localized_figure(_scatter_chart(evaluation.test)), width="stretch")
    with right:
        st.plotly_chart(localized_figure(_hourly_mae_chart(hourly_error_summary(evaluation.test))), width="stretch")

    _render_holdout_table(evaluation)
    _render_live_bias_expander()
