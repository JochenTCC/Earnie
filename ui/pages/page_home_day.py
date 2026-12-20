"""Page „Mein Tag“ (``url_path`` ``mein-tag``): Cockpit prototype B (epic Cockpit, phase P6).

One time axis over the next 24 hours as backbone (``ui/cockpit_day.py``): sun, price strip,
battery, EV charging with the ready-by time, heat pump. Above it the status sentence (P2),
below it tiles (battery, EVs, savings) and the inputs of P3 / P4 in a collapsible block.
Data and inputs are the same as on the Cockpit page (prototype A, ``page_home``): the same
plan snapshot, the same live reads, the same file ``runtime/cockpit_inputs.json``. In demo
mode (P7, ``ui/cockpit_demo.py``) both pages show the same example house.
"""
from __future__ import annotations

from datetime import datetime

import streamlit as st

import config
from runtime_store import cockpit_inputs as store
from ui import cockpit_day as day
from ui import cockpit_demo as demo
from ui import cockpit_inputs_panel as inputs
from ui.cockpit_status import StatusFacts, cockpit_status
from ui.help_hint import render_page_title_with_help
from ui.pages import page_home as home

_PAGE_TITLE = "🗓️ Mein Tag"
_HELP = (
    "So plant Earnie die nächsten 24 Stunden: wann die Sonne scheint, wann Strom günstig "
    "(grün) oder teuer (rot) ist, und wann Batterie, Auto und Wärmepumpe laufen. "
    "Die Kartenansicht ist das **Cockpit**, alle Charts zeigt der **Monitor**."
)


def _has_heat() -> bool:
    if demo.active():
        return demo.day().has_heat
    from ui.cockpit_status import _is_house_heat

    return any(_is_house_heat(c) for c in config.get_flexible_consumers())


def _ready_markers(evs: list[dict], now: datetime) -> tuple[day.ReadyMarker, ...]:
    """Active ready-by time and charge limit of each EV; none while the inputs file is broken."""
    try:
        state = inputs.read_state()
    except (ValueError, OSError):
        return ()  # the inputs block below names the error
    markers = []
    for ev in evs:
        deadline, _origin = inputs.active_input(state, ev, store.KIND_READY_BY, now)
        limit, _origin = inputs.active_input(state, ev, store.KIND_LIMIT_SOC, now)
        if isinstance(deadline, datetime):
            markers.append(day.ready_marker(deadline, limit, now))
    return tuple(markers)


def _render_axis(facts: StatusFacts, evs: list[dict], now: datetime) -> None:
    axis = day.day_axis(
        facts,
        has_battery=home._has_house_battery(),
        has_ev=bool(evs),
        has_heat=_has_heat(),
        ready_markers=_ready_markers(evs, now),
    )
    if axis is None:
        st.info("Ohne aktuellen Plan gibt es keine Zeitachse.")
        return
    from ui.number_format import localized_figure

    st.plotly_chart(
        localized_figure(day.day_figure(axis, now)),
        width="stretch",
        config={"displayModeBar": False},
        key="cockpit_day_axis",
    )
    st.caption("Preis: grün günstig, gelb mittel, rot teuer · 🔋 blau lädt, rot versorgt das Haus.")


def _savings_tile() -> None:
    from ui.ledger_kpi import LedgerKpiNotice, load_ledger_kpi
    from ui.saving_text import euro_amount, saving_is_loss

    if demo.active():
        example = demo.day()
        since = f"seit {example.savings_since:%d.%m.%Y} (Beispielwert)"
        st.metric("Gespart", euro_amount(example.savings_euro), help=since)
        return
    kpi = load_ledger_kpi()
    if isinstance(kpi, LedgerKpiNotice):
        st.metric("Gespart", "–")
        st.caption(kpi.text)  # why there is no figure (not running, unreadable)
        return
    if kpi.total_euro is None:
        st.metric("Gespart", "–", help="Das Ersparnis-Buch hat noch keine Zahl.")
        return
    label = "Mehr ausgegeben" if saving_is_loss(kpi.total_euro) else "Gespart"
    st.metric(label, euro_amount(kpi.total_euro), help=f"seit {kpi.chain_start:%d.%m.%Y}")


def _render_tiles(evs: list[dict], lives: dict[str, tuple]) -> None:
    tiles = []
    if home._has_house_battery():
        tiles.append(("🔋 Batterie", home.battery_soc()))
    for ev in evs:
        _plugged, soc, _capacity = lives[str(ev["id"])]
        tiles.append((f"🚗 {inputs.ev_label(ev)}", soc))
    columns = st.columns(len(tiles) + 1)
    for column, (label, soc) in zip(columns, tiles):
        column.metric(label, "nicht lesbar" if soc is None else f"{soc:.0f} %")
    with columns[-1]:
        _savings_tile()


def _render_inputs(evs: list[dict], now: datetime) -> None:
    with st.expander("Laden und Abwesenheit einstellen"):
        state = inputs.load_inputs_state()
        if state is None:
            return
        for ev in evs:
            inputs.render_ev_inputs(state, ev, now)
        inputs.render_absence_input(state, now)


def render() -> None:
    render_page_title_with_help(_PAGE_TITLE, _HELP, key="home_day_help", page_docs_key="mein-tag")
    if demo.active():
        demo.render_playing(_render_content)
    else:
        _render_content()


def _render_content() -> None:
    now = home._now()
    if demo.active():
        demo.render_banner(now)
    power = home._read_live_power()
    facts, planned_at = home._plan_facts(now, connected=power is not None)
    evs = inputs.ev_consumers()
    lives = home.ev_lives(evs)
    facts = home.with_plugs(facts, lives)
    home._render_status_card(cockpit_status(facts), planned_at, power is not None, now)
    _render_axis(facts, evs, now)
    _render_tiles(evs, lives)
    _render_inputs(evs, now)
    from ui.navigation import nav_page

    st.page_link(nav_page("cockpit"), label="Zum Cockpit (Karten)", icon="🏡")
