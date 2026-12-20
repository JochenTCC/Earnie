"""Cockpit page (``url_path`` ``cockpit``): everyday view for households.

Epic Cockpit. P5 = prototype A „Auf einen Blick“: cards in one column, mobile first, in the
order of the household's questions: what does Earnie do now (status sentence, P2), where does
the power flow, what did it save, battery, each EV with its inputs (P3 / P4), what comes
next, price and sun, absence. A card is missing when its device is missing (no battery,
no EV). Plan data come from the last live snapshot of the daemon; the battery and EV states
and the power flow are read live. A failed read is named on its card, never replaced.

Demo mode (P7, ``EARNIE_COCKPIT_DEMO=1``, ``ui/cockpit_demo.py``): every figure comes from
the example house at the clock of its time lapse instead; the page shows the banner „Beispielhaus“ and leaves out the links
to the Monitor and the start page setting.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

import config
from ui import cockpit_cards as cards
from ui import cockpit_demo as demo
from ui import cockpit_inputs_panel as inputs
from ui.cockpit_status import CockpitStatus, StatusFacts, cockpit_status, status_facts_from_snapshot
from ui.help_hint import render_page_title_with_help
from ui.start_page_control import render_start_page_control

_PAGE_TITLE = "🏡 Cockpit"
_HELP = (
    "Das Cockpit zeigt in einfachen Worten, was Earnie gerade tut und was es plant, und "
    "nimmt deine Wünsche fürs Laden und für die Abwesenheit an. Die ausführliche Ansicht "
    "mit allen Charts ist der **Monitor**."
)
logger = logging.getLogger(__name__)
_PRICE_COLORS = {
    cards.PRICE_LOW: "COCKPIT_PRICE_LOW",
    cards.PRICE_MID: "COCKPIT_PRICE_MID",
    cards.PRICE_HIGH: "COCKPIT_PRICE_HIGH",
}


def _now() -> datetime:
    if demo.active():
        return demo.day().now
    return datetime.now(ZoneInfo(config.get_planning_timezone()))


# --- data ----------------------------------------------------------------------------------


def _read_live_power() -> dict[str, float] | None:
    if demo.active():
        return dict(demo.day().power)
    from integrations import ehal_live

    return ehal_live.read_live_power_kw()


def _absent() -> bool:
    from optimizer.absent_mode import resolve_absent_status

    return bool(resolve_absent_status()["effective"])


def _plan_facts(now: datetime, *, connected: bool) -> tuple[StatusFacts, datetime | None]:
    """Facts from the last live snapshot and its completion time (``None`` without one)."""
    if demo.active():
        example = demo.day()
        return example.facts(absent=demo.absent(now)), example.planned_at
    from runtime_store.live_display_loader import (
        is_persisted_display_fresh,
        load_live_display_snapshot,
        snapshot_completed_at,
    )

    snapshot = load_live_display_snapshot()
    completed = snapshot_completed_at(snapshot)
    facts = status_facts_from_snapshot(
        snapshot,
        config.get_flexible_consumers(),
        now=now,
        connected=connected,
        absent=_absent(),
        fresh=is_persisted_display_fresh(completed),
    )
    planned_at = datetime.fromisoformat(completed).astimezone(now.tzinfo) if completed else None
    return facts, planned_at


def _has_house_battery() -> bool:
    """A battery the live scenario plans with (not every battery in the component list)."""
    if demo.active():
        return demo.day().battery_soc is not None
    return bool(config.get_resolved_runtime_settings().get("_planning_batteries"))


def battery_soc() -> float | None:
    """SoC % of the battery the live scenario plans with (the first one), read live;
    ``None`` when it has no SoC reading. The example value in demo mode."""
    if demo.active():
        return demo.day().battery_soc
    from integrations import ehal_live

    planning = config.get_resolved_runtime_settings().get("_planning_batteries") or []
    if not planning:
        return None
    try:
        by_id = ehal_live.read_ess_soc_by_id()
    except Exception as exc:  # noqa: BLE001 - a failed read is named on the card
        logger.warning("Cockpit: Batterie-Ladestand nicht lesbar: %s", exc)
        return None
    soc = by_id.get(str(planning[0].get("id") or ""))
    return None if soc is None else float(soc)


def _safe_read(what: str, ev: dict, read):
    """One live read for an EV card; a backend error shows as „unbekannt“ and is logged."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - one failed read must not break the page
        logger.warning("Cockpit: %s von '%s' nicht lesbar: %s", what, ev.get("id"), exc)
        return None


def _plugged(ev: dict) -> bool | None:
    from integrations import ehal_live
    from settings.ehal_marker_resolve import marker_sens_evcs_connected

    plug_name = marker_sens_evcs_connected(ev)
    raw = ehal_live.read_generic_value(plug_name) if plug_name else None
    return None if raw is None else int(round(float(raw))) == 1


def _ev_live(ev: dict) -> tuple[bool | None, float | None, float | None]:
    """(plugged in, SoC %, capacity kWh) read live; ``None`` without binding or on a failed read."""
    if demo.active():
        live = demo.ev_live(str(ev["id"]))
        return live.plugged, live.soc_percent, live.capacity_kwh
    from integrations import ehal_live
    from optimizer.ev_soc_tracking import fetch_loxone_actual_soc_percent

    return (
        _safe_read("Stecker", ev, lambda: _plugged(ev)),
        _safe_read("Ladestand", ev, lambda: fetch_loxone_actual_soc_percent(ev)),
        _safe_read("Akkukapazität", ev, lambda: ehal_live.resolve_consumer_battery_capacity_kwh(ev)),
    )


# --- cards ---------------------------------------------------------------------------------


def _card():
    return st.container(border=True)


def _render_status_card(status: CockpitStatus, planned_at: datetime | None, connected: bool, now: datetime) -> None:
    with _card():
        st.markdown(f"### {status.icon} {status.sentence}")
        if status.reason:
            st.write(status.reason)
        plan = f"Plan {planned_at:%H:%M}" if planned_at else "kein Plan"
        link = "● verbunden" if connected else "○ keine Verbindung zur Anlage"
        st.caption(f"{plan} · {link}")


def _render_flow_card(power: dict[str, float] | None) -> None:
    with _card():
        st.markdown("**Energie gerade**")
        if power is None:
            st.caption("Live-Werte gerade nicht lesbar.")
            return
        st.markdown("  \n".join(cards.flow_lines(power)))


def _render_savings_card(now: datetime) -> None:
    from ui.ledger_kpi import render_ledger_kpi

    with _card():
        if demo.active():
            demo.render_savings(demo.day())
        else:
            render_ledger_kpi(now, None)


def _render_battery_card(facts: StatusFacts) -> None:
    soc = battery_soc()
    with _card():
        mode = cards.battery_mode(facts.slots[0]) if facts.slots and not facts.no_plan else None
        state = {
            cards.BATTERY_CHARGE: "▲ lädt",
            cards.BATTERY_DISCHARGE: "▼ versorgt das Haus",
            cards.BATTERY_IDLE: "■ wartet",
        }.get(mode, "")
        level = "Ladestand nicht lesbar" if soc is None else f"{soc:.0f} %"
        st.markdown(f"**🔋 Batterie** · {level} {state}".rstrip())


def ev_lives(evs: list[dict]) -> dict[str, tuple[bool | None, float | None, float | None]]:
    """One live read per EV and page run, shared by the status sentence and the cards."""
    return {str(ev["id"]): _ev_live(ev) for ev in evs}


def with_plugs(facts: StatusFacts, lives: dict[str, tuple]) -> StatusFacts:
    """Mark the facts when every EV reads „not plugged in“ (unknown counts as not known)."""
    unplugged = bool(lives) and all(live[0] is False for live in lives.values())
    return replace(facts, ev_unplugged=unplugged)


def _ev_line(live: tuple[bool | None, float | None, float | None]) -> str:
    plugged, soc, capacity = live
    parts = [{True: "angeschlossen", False: "nicht angeschlossen"}.get(plugged, "Stecker unbekannt")]
    if soc is not None:
        parts.append(f"{soc:.0f} %")
    reach = cards.ev_reach_km(soc, capacity)
    if reach is not None:
        parts.append(f"ca. {reach} km")
    return " · ".join(parts)


def _render_ev_card(state: dict | None, ev: dict, now: datetime, live: tuple) -> None:
    with _card():
        st.markdown(f"**🚗 {inputs.ev_label(ev)}** · {_ev_line(live)}")
        if state is not None:
            inputs.render_ev_inputs(state, ev, now, heading=False)


def _render_next_card(facts: StatusFacts, now: datetime) -> None:
    if facts.no_plan:
        return  # the status card says there is no plan
    steps = cards.next_steps(facts)
    with _card():
        st.markdown("**Als Nächstes**")
        if not steps:
            st.caption("Im Plan der nächsten 24 Stunden ändert sich nichts.")
        if steps:
            st.markdown("  \n".join(cards.step_label(step, now) for step in steps))


def _price_strip_html(view: cards.PriceView) -> str:
    from ui import chart_colors

    cells = "".join(
        f'<div title="{start:%H:%M} {price:.0f} ct" style="flex:1;height:14px;'
        f'background:{getattr(chart_colors, _PRICE_COLORS[band])}"></div>'
        for start, price, band in view.strip
    )
    return f'<div style="display:flex;gap:1px;border-radius:4px;overflow:hidden">{cells}</div>'


def _render_price_card(facts: StatusFacts, now: datetime) -> None:
    view = cards.price_view(facts)
    sun = cards.pv_days(facts)
    if view is None:
        return
    with _card():
        st.markdown(f"**{cards.price_line(view, now)}**")
        st.markdown(_price_strip_html(view), unsafe_allow_html=True)
        st.caption("Nächste 24 Stunden: grün günstig, gelb mittel, rot teuer.")
        if sun is not None:
            tomorrow = "noch offen" if sun.tomorrow_kwh is None else f"{sun.tomorrow_kwh:.0f} kWh"
            st.write(f"☀️ Sonne heute noch {sun.today_rest_kwh:.0f} kWh · morgen {tomorrow}")


def _render_absence_card(state: dict | None, now: datetime) -> None:
    if state is None:
        return
    with _card():
        st.markdown("**🏖️ Abwesenheit**")
        inputs.render_absence_input(state, now, heading=False)


def render() -> None:
    render_page_title_with_help(_PAGE_TITLE, _HELP, key="home_scope_help", page_docs_key="cockpit")
    if demo.active():
        demo.render_playing(_render_content)
    else:
        _render_content()


def _render_content() -> None:
    now = _now()
    if demo.active():
        demo.render_banner(now)
    power = _read_live_power()
    facts, planned_at = _plan_facts(now, connected=power is not None)
    evs = inputs.ev_consumers()
    lives = ev_lives(evs)
    facts = with_plugs(facts, lives)
    _render_status_card(cockpit_status(facts), planned_at, power is not None, now)
    _render_flow_card(power)
    _render_savings_card(now)
    if _has_house_battery():
        _render_battery_card(facts)
    state = inputs.load_inputs_state()
    for ev in evs:
        _render_ev_card(state, ev, now, lives[str(ev["id"])])
    _render_next_card(facts, now)
    _render_price_card(facts, now)
    _render_absence_card(state, now)
    if demo.active():
        return
    from ui.navigation import nav_page

    st.page_link(nav_page("monitor"), label="Zum Monitor (alle Charts)", icon="🔋")
    render_start_page_control("cockpit")
