"""Live-Sankey-Diagramm für den Echtzeit-Leistungsfluss."""
from __future__ import annotations

from dataclasses import dataclass

import streamlit as st
import plotly.graph_objects as go

import config
from data import live_consumption
from integrations import ehal_live
from runtime_store import run_state
from runtime_store.ehal_setup import active_ehal_backend, backend_label
from ui.number_format import format_decimal
from ui.fragment_refresh import STATUS_FRAGMENT_RUN_EVERY
from ui.runtime_config import reload_runtime_config
from ui import sankey_produktiv as produktiv
from ui.chart_colors import (
    SANKEY_BATTERY_CHARGE_COLOR,
    SANKEY_BATTERY_DISCHARGE_COLOR,
    SANKEY_BATTERY_IDLE_COLOR,
    SANKEY_DEFAULT_LINK_COLOR,
    SANKEY_GRID_EXPORT_COLOR,
    SANKEY_GRID_IMPORT_COLOR,
    SANKEY_NODE_BASELOAD,
    SANKEY_NODE_HOUSE,
    SANKEY_NODE_PV,
    SANKEY_NODE_SYSTEM,
    SANKEY_SOLL_PLACEHOLDER_LINK_COLOR,
    consumer_chart_color,
)

_MIN_FLOW_KW = produktiv.MIN_REAL_FLOW_KW


def _flex_kw_for_consumer(flex_kw: dict, consumer: dict) -> float:
    """Lookup live kW by canonical consumer id."""
    from settings.flexible_consumers import flex_kw_lookup

    return flex_kw_lookup(flex_kw, consumer)


def _grid_label(grid_kw: float) -> str:
    if grid_kw >= 0:
        return f"🔌 Stromnetz (Bezug: {format_decimal(grid_kw)} kW)"
    return f"🔌 Stromnetz (Einspeisung: {format_decimal(abs(grid_kw))} kW)"


def _grid_color(grid_kw: float) -> str:
    return SANKEY_GRID_IMPORT_COLOR if grid_kw >= 0 else SANKEY_GRID_EXPORT_COLOR


def _battery_color(battery_kw: float) -> str:
    """Node colour; ``battery_kw`` uses the Live sign (``+`` = discharge)."""
    if battery_kw > 0:
        return SANKEY_BATTERY_DISCHARGE_COLOR
    if battery_kw < 0:
        return SANKEY_BATTERY_CHARGE_COLOR
    return SANKEY_BATTERY_IDLE_COLOR


def _live_battery_label(current_soc: float | None, battery_kw: float) -> str:
    soc_txt = f"{format_decimal(float(current_soc), 1)} %" if current_soc is not None else "SoC —"
    if battery_kw >= 0:
        return f"🔋 Batterie ({soc_txt} - Entladen: {format_decimal(battery_kw)} kW)"
    return f"🔋 Batterie ({soc_txt} - Laden: {format_decimal(abs(battery_kw))} kW)"


def _battery_label(
    current_soc: float | None, battery_kw: float, main_state: dict | None
) -> str:
    if produktiv.has_produktiv_run(main_state):
        return produktiv.battery_node_label(current_soc, battery_kw, main_state)
    return _live_battery_label(current_soc, battery_kw)


def _flex_label(consumer: dict, live_kw: float, main_state: dict | None) -> str:
    ev_soc = _ev_soc_while_charging(consumer, live_kw)
    if produktiv.has_produktiv_run(main_state):
        return produktiv.flex_node_label(
            consumer["name"],
            live_kw,
            consumer["id"],
            main_state,
            ev_soc_percent=ev_soc,
        )
    return (
        f"⚡ {consumer['name']} ({format_decimal(live_kw)} kW"
        f"{produktiv.ev_soc_label_suffix(ev_soc)})"
    )


def _consumer_is_ev(consumer: dict) -> bool:
    if consumer.get("type") == "ev":
        return True
    sched = consumer.get("charging_schedule")
    return bool(sched and sched.get("enabled"))


def _ev_soc_while_charging(consumer: dict, live_kw: float) -> float | None:
    """Live EV SoC for the Sankey node label while that EV is charging."""
    if not _consumer_is_ev(consumer) or float(live_kw or 0.0) <= _MIN_FLOW_KW:
        return None
    from optimizer.ev_soc_tracking import fetch_loxone_actual_soc_percent

    return fetch_loxone_actual_soc_percent(consumer)


class _SankeyLinks:
    def __init__(self) -> None:
        self.sources: list[int] = []
        self.targets: list[int] = []
        self.values: list[float] = []
        self.colors: list[str] = []
        self.hover: list[str] = []

    def add(
        self,
        source: int,
        target: int,
        value: float,
        *,
        color: str | None = None,
        hover: str | None = None,
    ) -> None:
        self.sources.append(source)
        self.targets.append(target)
        self.values.append(value)
        self.colors.append(color or SANKEY_DEFAULT_LINK_COLOR)
        self.hover.append(hover if hover is not None else f"{format_decimal(value)} kW")


def _append_sources_to_system(links: _SankeyLinks, data: dict, system_idx: int) -> None:
    if data["pv"] > _MIN_FLOW_KW:
        links.add(0, system_idx, data["pv"], hover=f"PV: {format_decimal(data['pv'])} kW")
    if data["grid"] > _MIN_FLOW_KW:
        links.add(1, system_idx, data["grid"], hover=f"Netz Bezug: {format_decimal(data['grid'])} kW")
    if data["battery"] > _MIN_FLOW_KW:
        links.add(2, system_idx, data["battery"], hover=f"Batterie Entladen: {format_decimal(data['battery'])} kW")


def _append_return_flows(links: _SankeyLinks, data: dict, system_idx: int) -> None:
    if data["grid"] < -_MIN_FLOW_KW:
        links.add(
            system_idx,
            1,
            abs(data["grid"]),
            hover=f"Netz Einspeisung: {format_decimal(abs(data['grid']))} kW",
        )
    if data["battery"] < -_MIN_FLOW_KW:
        links.add(
            system_idx,
            2,
            abs(data["battery"]),
            hover=f"Batterie Laden: {format_decimal(abs(data['battery']))} kW",
        )


def _real_sink_sum_kw(
    data: dict,
    breakdown: dict,
    consumers: list[dict],
) -> float:
    """Sum of real Sankey sinks (no Soll-placeholders)."""
    total = 0.0
    baseload = float(breakdown.get("baseload_kw") or 0.0)
    if baseload > _MIN_FLOW_KW:
        total += baseload
    flex_kw = breakdown.get("flex_kw") or {}
    for consumer in consumers:
        live_kw = _flex_kw_for_consumer(flex_kw, consumer)
        if live_kw > _MIN_FLOW_KW:
            total += live_kw
    if data["grid"] < -_MIN_FLOW_KW:
        total += abs(data["grid"])
    if data["battery"] < -_MIN_FLOW_KW:
        total += abs(data["battery"])
    return total


def _sankey_breakdown_consumers() -> list[dict]:
    """Flex MILP consumers plus known/manual house loads with live power Merker."""
    from house_config.known_chart_display import chart_known_generics
    from integrations.ehal_live import house_profile_power_consumers as _house_profile_power_consumers
    from simulation.engine import resolved_flexible_consumers

    consumers = list(
        resolved_flexible_consumers(
            config.get_resolved_runtime_settings(),
            optimizer_only=False,
        )
    )
    flex_ids = {str(c.get("id") or "") for c in consumers}
    meter_ids = {
        str(c.get("id") or "")
        for c in _house_profile_power_consumers()
        if str(c.get("id") or "")
    }
    used = {
        int(c["chart_color_index"])
        for c in consumers
        if c.get("chart_color_index") is not None
    }
    for known in chart_known_generics(used_color_indices=used):
        cid = str(known.get("id") or "")
        if not cid or cid in flex_ids or cid not in meter_ids:
            continue
        consumers.append(known)
        flex_ids.add(cid)
        raw = known.get("chart_color_index")
        if raw is not None:
            try:
                used.add(int(raw))
            except (TypeError, ValueError):
                pass
    return consumers


@dataclass(frozen=True)
class _SankeyHead:
    """Labels und Farben der drei Quellknoten (PV, Netz, Batterie)."""

    lbl_pv: str
    lbl_grid: str
    lbl_bat: str
    color_grid: str
    color_bat: str


def _breakdown_node_labels_colors(
    breakdown: dict,
    consumers: list[dict],
    main_state: dict | None,
    head: _SankeyHead,
) -> tuple[list[str], list[str]]:
    """Knotenbeschriftungen und -farben für die aufgelöste Haus-Darstellung."""
    flex_kw = breakdown.get("flex_kw") or {}
    lbl_baseload = f"🏠 Grundlast ({format_decimal(breakdown['baseload_kw'])} kW)"
    flex_labels = [
        _flex_label(
            consumer,
            _flex_kw_for_consumer(flex_kw, consumer),
            main_state,
        )
        for consumer in consumers
    ]
    labels = [
        head.lbl_pv,
        head.lbl_grid,
        head.lbl_bat,
        "⚙️ System-Knoten",
        lbl_baseload,
        *flex_labels,
    ]
    node_colors = [
        SANKEY_NODE_PV,
        head.color_grid,
        head.color_bat,
        SANKEY_NODE_SYSTEM,
        SANKEY_NODE_BASELOAD,
    ]
    overlay = produktiv.has_produktiv_run(main_state)
    for consumer in consumers:
        node_color = consumer_chart_color(consumer)
        if overlay:
            node_color = produktiv.flex_node_color(
                node_color,
                _flex_kw_for_consumer(flex_kw, consumer),
                consumer["id"],
                main_state,
            )
        node_colors.append(node_color)
    return labels, node_colors


def _append_breakdown_links(
    links: _SankeyLinks,
    data: dict,
    breakdown: dict,
    consumers: list[dict],
    main_state: dict | None,
) -> None:
    """Quellen → System → Grundlast/Flex → Rückflüsse (Indizes wie in den Labels)."""
    system_idx = 3
    baseload_idx = 4
    flex_start = 5
    _append_sources_to_system(links, data, system_idx)
    if breakdown["baseload_kw"] > _MIN_FLOW_KW:
        links.add(
            system_idx,
            baseload_idx,
            breakdown["baseload_kw"],
            hover=f"Grundlast: {format_decimal(breakdown['baseload_kw'])} kW",
        )
    sink_sum_kw = _real_sink_sum_kw(data, breakdown, consumers)
    for i, consumer in enumerate(consumers):
        live_kw = _flex_kw_for_consumer(breakdown.get("flex_kw") or {}, consumer)
        link_kw, is_placeholder = produktiv.flex_sankey_link(
            live_kw,
            consumer["id"],
            main_state,
            sink_sum_kw,
        )
        if link_kw is None:
            continue
        links.add(
            system_idx,
            flex_start + i,
            link_kw,
            color=(
                SANKEY_SOLL_PLACEHOLDER_LINK_COLOR
                if is_placeholder
                else SANKEY_DEFAULT_LINK_COLOR
            ),
            hover=produktiv.flex_link_hover(
                live_kw,
                consumer["id"],
                main_state,
                is_placeholder,
            ),
        )
    _append_return_flows(links, data, system_idx)


def _breakdown_with_drawn_baseload(breakdown: dict, consumers: list[dict]) -> dict:
    """Copy of ``breakdown`` whose ``baseload_kw`` is house minus the drawn consumers.

    The snapshot's ``baseload_kw`` subtracts every metered ``flex_kw`` entry. A metered
    consumer without a Sankey node (e.g. a known consumer hidden by the absence mode)
    stays in the house load, so it is part of *Grundlast* here instead of vanishing.
    """
    flex_kw = breakdown.get("flex_kw") or {}
    drawn_kw = sum(_flex_kw_for_consumer(flex_kw, consumer) for consumer in consumers)
    baseload = round(max(0.0, float(breakdown["house_kw"]) - drawn_kw), 3)
    return {**breakdown, "baseload_kw": baseload}


def _breakdown_sankey_data(
    data: dict,
    breakdown: dict,
    main_state: dict | None,
    head: _SankeyHead,
) -> tuple[list[str], _SankeyLinks, list[str]]:
    consumers = _sankey_breakdown_consumers()
    breakdown = _breakdown_with_drawn_baseload(breakdown, consumers)
    links = _SankeyLinks()
    labels, node_colors = _breakdown_node_labels_colors(
        breakdown, consumers, main_state, head
    )
    _append_breakdown_links(links, data, breakdown, consumers, main_state)
    return labels, links, node_colors


def _house_sankey_data(
    data: dict,
    head: _SankeyHead,
) -> tuple[list[str], _SankeyLinks, list[str]]:
    """Kompakte Darstellung ohne Auflösung des Hausverbrauchs."""
    links = _SankeyLinks()
    lbl_house = f"🏠 Wohnhaus ({format_decimal(data['house'])} kW)"
    labels = [head.lbl_pv, head.lbl_grid, head.lbl_bat, lbl_house, "⚙️ System-Knoten"]

    if data["pv"] > _MIN_FLOW_KW:
        links.add(0, 4, data["pv"])
    if data["grid"] > _MIN_FLOW_KW:
        links.add(1, 4, data["grid"])
    if data["battery"] > _MIN_FLOW_KW:
        links.add(2, 4, data["battery"])
    if data["house"] > _MIN_FLOW_KW:
        links.add(4, 3, data["house"], hover=f"Wohnhaus: {format_decimal(data['house'])} kW")
    _append_return_flows(links, data, 4)

    colors = [
        SANKEY_NODE_PV,
        head.color_grid,
        head.color_bat,
        SANKEY_NODE_HOUSE,
        SANKEY_NODE_SYSTEM,
    ]
    return labels, links, colors


def _prepare_sankey_data(
    data: dict,
    current_soc: float | None,
    breakdown: dict | None = None,
    main_state: dict | None = None,
) -> tuple[list[str], _SankeyLinks, list[str]]:
    """Sankey: Energiebilanz; optional Auflösung Haus → Grundlast + flexible Verbraucher."""
    head = _SankeyHead(
        lbl_pv=f"☀️ PV-Felder ({format_decimal(data['pv'])} kW)",
        lbl_grid=_grid_label(data["grid"]),
        lbl_bat=_battery_label(current_soc, data["battery"], main_state),
        color_grid=_grid_color(data["grid"]),
        color_bat=_battery_color(data["battery"]),
    )
    if breakdown:
        return _breakdown_sankey_data(data, breakdown, main_state, head)
    return _house_sankey_data(data, head)


def _sankey_height(breakdown: dict | None, main_state: dict | None) -> int:
    if not breakdown:
        return 280
    overlay = produktiv.has_produktiv_run(main_state)
    per_consumer = 40 if overlay else 25
    return 300 + len(_sankey_breakdown_consumers()) * per_consumer


def _create_live_flow_sankey(
    data: dict,
    current_soc: float | None,
    breakdown: dict | None = None,
    main_state: dict | None = None,
) -> go.Figure:
    """Erstellt ein dynamisches Energiefluss-Diagramm."""
    labels, links, colors = _prepare_sankey_data(
        data,
        current_soc=current_soc,
        breakdown=breakdown,
        main_state=main_state,
    )
    overlay = produktiv.has_produktiv_run(main_state)
    font_size = 11 if overlay and breakdown else 12

    fig = go.Figure(
        data=[
            go.Sankey(
                node={
                    "pad": 18 if overlay else 15,
                    "thickness": 20,
                    "label": labels,
                    "color": colors,
                },
                link={
                    "source": links.sources,
                    "target": links.targets,
                    "value": links.values,
                    "color": links.colors,
                    "customdata": links.hover,
                    "hovertemplate": "%{customdata}<extra></extra>",
                },
                valueformat=".2f",
                valuesuffix=" kW",
            )
        ]
    )

    fig.update_layout(
        height=_sankey_height(breakdown, main_state),
        margin={"l": 10, "r": 10, "t": 10, "b": 10},
        font={"color": "black", "size": font_size},
    )
    return fig


@st.cache_data(ttl=600, show_spinner=False)
def _flow_reference_kw() -> float | None:
    """Peak of the total flow in the last 7 days (re-read every 10 min, not on each refresh)."""
    from runtime_store.power_flow_peak import peak_source_flow_kw

    return peak_source_flow_kw()


def _apply_flow_scale(
    fig: go.Figure,
    data: dict,
    *,
    reference_kw: float | None,
    consumer_count: int,
    phone: bool,
) -> tuple[str, float]:
    """Height share of the Sankey from the total flow vs. ``reference_kw``; returns (caption, share).

    Without a reference the share is 1 (full height) and the caption says so. Phones: the
    figure height is scaled here; desktop and tablet: the caller shrinks the aspect box by the
    share (``render_plotly_with_aspect(height_fraction=...)``), so no empty space stays below.
    """
    from runtime_store.power_flow_peak import source_flow_kw
    from ui import sankey_scale

    total_kw = source_flow_kw(data["pv"], data["grid"], data["battery"])
    if reference_kw is None:
        return sankey_scale.scale_caption(total_kw, None), 1.0
    full_height = int(fig.layout.height)
    floor = sankey_scale.floor_fraction(full_height, consumer_count=consumer_count)
    fraction = sankey_scale.flow_fraction(total_kw, reference_kw, floor=floor)
    if phone:
        fig.update_layout(height=int(round(full_height * fraction)))
    return sankey_scale.scale_caption(total_kw, reference_kw), fraction


def _scale_live_flow_sankey(
    fig: go.Figure, data: dict, snapshot: dict | None
) -> tuple[str | None, float]:
    """Flow scale with the log's 7-day peak; ``(None, 1.0)`` (error shown) if the log is unreadable."""
    from runtime_store.optimization_history import HistoryReadError
    from ui.history_read_error import show_history_read_error
    from ui.s2_viewport import is_phone_request

    try:
        reference_kw = _flow_reference_kw()
    except HistoryReadError as exc:
        show_history_read_error(exc, what="Höhe des Energiefluss-Diagramms")
        return None, 1.0
    return _apply_flow_scale(
        fig,
        data,
        reference_kw=reference_kw,
        consumer_count=len(_sankey_breakdown_consumers()) if snapshot else 0,
        phone=is_phone_request(),
    )


def dead_telemetry_warning_text() -> str:
    """Warning when PV, grid, battery and house all read exactly 0 kW."""
    label = backend_label(active_ehal_backend())
    text = (
        f"⚠️ Alle Live-Leistungswerte von {label} sind 0 kW (PV, Netz, Batterie, Haus) "
        "– der Energiefluss kann nicht gezeichnet werden."
    )
    if not (ehal_live.is_loxone_backend() or ehal_live.is_ha_backend()):
        return text
    from runtime_store.ehal_push_inbox import expected_repeat_s

    repeat_s = expected_repeat_s()
    return (
        f"{text} Earnie nimmt für einen Leistungswert 0 an, wenn er länger als "
        f"{3 * repeat_s:.0f} s nicht neu gesendet wurde (Status „0 angenommen "
        f"(verstummt)“). Bitte prüfen, ob {label} die Leistungswerte mindestens "
        f"alle {repeat_s:.0f} s sendet – den Push-Status je Signal zeigt "
        "EHAL-Com → Live-Lesen."
    )


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def render_live_power_flow() -> None:
    """Rendert die Live-Leistungsfluss-Ansicht mit CSS-Fix gegen den Text-Glow.

    The SoC is read here, with the powers: a value from the page run stays until the next one.
    """
    _render_live_power_flow_body(ehal_live.read_ess_soc())


def _render_live_power_flow_body(current_soc: float | None) -> None:
    reload_runtime_config()
    st.write("### ⚡ Energiefluss (Live)")

    main_state = run_state.load_run_state()
    st.caption(produktiv.produktiv_caption(main_state))

    st.markdown(
        """
        <style>
        .js-plotly-plot .sankey-node text {
            text-shadow: none !important;
            stroke: none !important;
            fill: black !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    data = ehal_live.read_live_power_kw()
    if data is None:
        label = backend_label(active_ehal_backend())
        st.warning(
            f"⚠️ Live-Leistungswerte konnten nicht von {label} geladen werden."
        )
        return

    # Always resolve live flex (incl. known Merker) so Sankey is not stuck on a
    # fresh optimizer snapshot that still omits house-profile known loads.
    flex_kw = live_consumption.fetch_live_flex_kw_for_ui(main_state)
    snapshot = live_consumption.build_consumption_snapshot(data, flex_kw)
    if live_consumption.is_dead_telemetry_snapshot(snapshot):
        # All meters 0 → no Sankey link; warn instead of drawing an empty figure (#89).
        st.warning(dead_telemetry_warning_text())
        return

    fig = _create_live_flow_sankey(
        data,
        current_soc=current_soc,
        breakdown=snapshot,
        main_state=main_state,
    )
    from ui.chart_aspect import render_plotly_with_aspect

    # Box: width:height from ui.chart_aspect_ratios.sankey, never lower than the height the
    # consumers need; the whole box shrinks to the share of the 7-day peak that flows now.
    box_min_height = int(fig.layout.height)
    caption, fraction = _scale_live_flow_sankey(fig, data, snapshot)
    render_plotly_with_aspect(
        fig,
        chart_id="sankey",
        min_height_px=box_min_height,
        height_fraction=fraction,
        width="stretch",
        key="live_power_flow_sankey",
    )
    if caption:
        st.caption(caption)
