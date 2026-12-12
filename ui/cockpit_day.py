"""Day axis of the Cockpit prototype B „Mein Tag“ (epic Cockpit, phase P6).

One time axis over the next ``DAY`` from the current slot: the planned sun power, the price
strip in thirds (as on the Cockpit cards), and one band per device that shows when it runs:
the battery (charges / gives power to the house), the EVs (charging, with the ready-by time
as a marker) and the heat pump. The picture explains Earnie without text: expensive hours
red, the battery gives power there, the car charges in the green.

``day_axis`` is pure (plan slots of ``StatusFacts`` in, ``DayAxis`` out); ``day_figure``
builds the Plotly figure from it, no Streamlit.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ui import chart_colors
from ui import cockpit_cards as cards
from ui.cockpit_status import SLOT, StatusFacts

DAY = timedelta(hours=24)
_ACTIVE_KW = 0.1

ROW_SUN = "sun"
ROW_PRICE = "price"
ROW_BATTERY = "battery"
ROW_EV = "ev"
ROW_HEAT = "heat"
_ROW_LABELS = {
    ROW_SUN: "☀️",
    ROW_PRICE: "ct",
    ROW_BATTERY: "🔋",
    ROW_EV: "🚗",
    ROW_HEAT: "♨️",
}
_PRICE_COLORS = {
    cards.PRICE_LOW: chart_colors.COCKPIT_PRICE_LOW,
    cards.PRICE_MID: chart_colors.COCKPIT_PRICE_MID,
    cards.PRICE_HIGH: chart_colors.COCKPIT_PRICE_HIGH,
}


@dataclass(frozen=True)
class ReadyMarker:
    when: datetime
    label: str  # „⏰ 7:00 · 80 %“


@dataclass(frozen=True)
class DayAxis:
    starts: tuple[datetime, ...]
    pv_kw: tuple[float, ...]
    price_ct: tuple[float, ...]
    price_band: tuple[str, ...]
    battery: tuple[str, ...]  # cards.BATTERY_* per slot
    ev_on: tuple[bool, ...]
    heat_on: tuple[bool, ...]
    rows: tuple[str, ...]  # rows to draw, top to bottom
    ready_markers: tuple[ReadyMarker, ...]


def ready_marker(deadline: datetime, limit_percent: float | None, now: datetime) -> ReadyMarker:
    clock = deadline.astimezone(now.tzinfo)
    text = f"⏰ {clock.hour}:{clock.minute:02d}"
    if limit_percent is not None:
        text += f" · {limit_percent:.0f} %"
    return ReadyMarker(when=deadline, label=text)


def day_axis(
    facts: StatusFacts,
    *,
    has_battery: bool,
    has_ev: bool,
    has_heat: bool,
    ready_markers: tuple[ReadyMarker, ...] = (),
) -> DayAxis | None:
    """The next ``DAY`` of the plan; ``None`` without a plan.

    A device row is drawn when the device exists (``has_*``) or the plan uses it anyway.
    """
    if facts.no_plan or not facts.slots:
        return None
    end = facts.slots[0].start + DAY
    day = [s for s in facts.slots if s.start < end]
    low_cut, high_cut = cards.price_thirds([s.price_ct for s in day])
    ev_on = tuple(s.ev_kw > _ACTIVE_KW for s in day)
    heat_on = tuple(s.heat_kw > _ACTIVE_KW for s in day)
    battery = tuple(cards.battery_mode(s) for s in day)
    rows = [ROW_SUN, ROW_PRICE]
    if has_battery or any(b != cards.BATTERY_IDLE for b in battery):
        rows.append(ROW_BATTERY)
    if has_ev or any(ev_on):
        rows.append(ROW_EV)
    if has_heat or any(heat_on):
        rows.append(ROW_HEAT)
    return DayAxis(
        starts=tuple(s.start for s in day),
        pv_kw=tuple(s.pv_kw for s in day),
        price_ct=tuple(s.price_ct for s in day),
        price_band=tuple(cards.price_band(s.price_ct, low_cut, high_cut) for s in day),
        battery=battery,
        ev_on=ev_on,
        heat_on=heat_on,
        rows=tuple(rows),
        ready_markers=tuple(m for m in ready_markers if day[0].start <= m.when <= end),
    )


# --- figure -----------------------------------------------------------------------------------


def _centers(axis: DayAxis) -> list[datetime]:
    return [s + SLOT / 2 for s in axis.starts]


def _band_trace(axis: DayAxis, colors: list[str | None], name: str, hover: list[str]) -> go.Bar:
    """One bar per slot of height 1; ``None`` colour = nothing runs (transparent)."""
    return go.Bar(
        x=_centers(axis),
        y=[1.0] * len(axis.starts),
        width=[SLOT.total_seconds() * 1000.0] * len(axis.starts),
        marker={"color": [c or "rgba(0,0,0,0)" for c in colors], "line": {"width": 0}},
        name=name,
        hovertext=hover,
        hoverinfo="text",
        showlegend=False,
    )


def _sun_trace(axis: DayAxis) -> go.Scatter:
    return go.Scatter(
        x=_centers(axis),
        y=list(axis.pv_kw),
        mode="lines",
        line={"color": chart_colors.CHART_PV_LINE_COLOR, "width": 2},
        fill="tozeroy",
        fillcolor=chart_colors.CHART_PV_FILL_COLOR,
        name="Sonne",
        hovertemplate="%{x|%H:%M} Sonne %{y:.1f} kW<extra></extra>",
        showlegend=False,
    )


def _price_trace(axis: DayAxis) -> go.Bar:
    return _band_trace(
        axis,
        [_PRICE_COLORS[b] for b in axis.price_band],
        "Preis",
        [f"{s:%H:%M} {p:.0f} ct" for s, p in zip(axis.starts, axis.price_ct)],
    )


def _battery_trace(axis: DayAxis) -> go.Bar:
    colors = {
        cards.BATTERY_CHARGE: chart_colors.COCKPIT_DAY_BATTERY_CHARGE,
        cards.BATTERY_DISCHARGE: chart_colors.COCKPIT_DAY_BATTERY_DISCHARGE,
        cards.BATTERY_IDLE: None,
    }
    words = {
        cards.BATTERY_CHARGE: "lädt",
        cards.BATTERY_DISCHARGE: "versorgt das Haus",
        cards.BATTERY_IDLE: "wartet",
    }
    return _band_trace(
        axis,
        [colors[b] for b in axis.battery],
        "Batterie",
        [f"{s:%H:%M} Batterie {words[b]}" for s, b in zip(axis.starts, axis.battery)],
    )


def _on_trace(axis: DayAxis, on: tuple[bool, ...], color: str, name: str) -> go.Bar:
    return _band_trace(
        axis,
        [color if o else None for o in on],
        name,
        [f"{s:%H:%M} {name} {'läuft' if o else 'aus'}" for s, o in zip(axis.starts, on)],
    )


def _row_trace(axis: DayAxis, row: str):
    if row == ROW_SUN:
        return _sun_trace(axis)
    if row == ROW_PRICE:
        return _price_trace(axis)
    if row == ROW_BATTERY:
        return _battery_trace(axis)
    if row == ROW_EV:
        return _on_trace(axis, axis.ev_on, chart_colors.COCKPIT_DAY_EV, "Auto lädt")
    return _on_trace(axis, axis.heat_on, chart_colors.COCKPIT_DAY_HEAT, "Wärmepumpe")


def day_figure(axis: DayAxis, now: datetime) -> go.Figure:
    """Rows top to bottom on one time axis, a „jetzt“ line and the ready-by markers."""
    heights = [0.4 if r == ROW_SUN else 0.6 / (len(axis.rows) - 1) for r in axis.rows]
    fig = make_subplots(
        rows=len(axis.rows), cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=heights
    )
    for index, row in enumerate(axis.rows, start=1):
        fig.add_trace(_row_trace(axis, row), row=index, col=1)
        # The row label as the one tick in the middle of the row: horizontal, unlike a title.
        middle = max(axis.pv_kw, default=0.0) / 2 if row == ROW_SUN else 0.5
        fig.update_yaxes(
            tickvals=[middle or 0.5], ticktext=[_ROW_LABELS[row]], showgrid=False,
            zeroline=False, fixedrange=True, row=index, col=1,
        )
    fig.add_vline(x=now, line_width=2, line_color=chart_colors.CHART_MARKER_NOW_COLOR)
    if ROW_EV in axis.rows:
        ev_row = axis.rows.index(ROW_EV) + 1
        for marker in axis.ready_markers:
            fig.add_vline(x=marker.when, line_dash="dot", line_color=chart_colors.COCKPIT_DAY_EV,
                          row=ev_row, col=1)
            fig.add_annotation(x=marker.when, y=1.0, text=marker.label, showarrow=False,
                               xanchor="right", yanchor="bottom", row=ev_row, col=1)
    fig.update_xaxes(tickformat="%H:%M", dtick=3 * 3600 * 1000, fixedrange=True)
    fig.update_layout(
        height=120 + 70 * len(axis.rows), margin={"l": 40, "r": 10, "t": 10, "b": 30},
        bargap=0, barmode="overlay", showlegend=False,
    )
    return fig
