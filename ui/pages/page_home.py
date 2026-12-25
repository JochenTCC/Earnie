"""Cockpit page (``url_path`` ``cockpit``): everyday view for households.

Epic Cockpit, the merge of prototype A „Auf einen Blick“ (P5) and B „Mein Tag“ (P6): the total
saving in the title, then cards in one column, mobile first: status sentence (P2), power flow
as a hexagon field (``ui/cockpit_hexfield.py``), each EV with its inputs (P3 / P4), absence, „So plant Earnie“ (next
steps, price and sun, the time axis of ``ui/cockpit_day.py`` to open), savings with the chart
of the Monitor to open. A part is missing when its device is missing (no battery, no EV).
Plan data come from the last live snapshot of the daemon; the battery and EV states and the
power flow are read live. A failed read is named on its card, never replaced.

An open page follows the house without a click: the live part (status sentence, picture, plug
and charge level of each EV) is one fragment on the interval of the Monitor's power flow, the
plan card one on the interval of the charts. The inputs stand outside, a refresh leaves them alone.

Demo mode (P7, ``EARNIE_COCKPIT_DEMO=1``, ``ui/cockpit_demo.py``): every figure comes from
the example house at the clock of its time lapse instead; the page shows the banner „Beispielhaus“ and leaves out the links
to the Monitor and the start page setting.
"""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import config
from runtime_store import cockpit_inputs as store
from ui import cockpit_balance as balance
from ui import cockpit_cards as cards
from ui import cockpit_day as day
from ui import cockpit_demo as demo
from ui import cockpit_energy_now as energy
from ui import cockpit_hexfield as hexfield
from ui import cockpit_inputs_panel as inputs
from ui.cockpit_status import (
    CockpitStatus, StatusFacts, cockpit_status, status_facts_from_snapshot, with_live_power,
)
from ui.fragment_refresh import CHARTS_FRAGMENT_RUN_EVERY, STATUS_FRAGMENT_RUN_EVERY
from ui.frontend import st
from ui.help_hint import render_page_title_with_help
from ui.runtime_config import reload_runtime_config
from ui.start_page_control import render_start_page_control

_PAGE_TITLE = "🏡 Cockpit"
SAVINGS_OPEN_KEY = "cockpit_savings_open"
_FITTING_KEY = "cockpit_last_fitting_picture"
_HELP = (
    "Das Cockpit zeigt in einfachen Worten, was Earnie gerade tut und was es plant, und "
    "nimmt deine Wünsche fürs Laden und für die Abwesenheit an. Die ausführliche Ansicht "
    "mit allen Charts ist der **Monitor**."
)
logger = logging.getLogger(__name__)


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


def link_text(planned_at: datetime | None, connected: bool) -> str:
    plan = f"Plan {planned_at:%H:%M}" if planned_at else "kein Plan"
    link = "● verbunden" if connected else "○ keine Verbindung zur Anlage"
    return f"{plan} · {link}"


def _render_status_card(status: CockpitStatus, planned_at: datetime | None, connected: bool, now: datetime) -> None:
    with _card():
        st.markdown(f"### {status.icon} {status.sentence}")
        if status.reason:
            st.write(status.reason)
        st.caption(link_text(planned_at, connected))


def _plain_markdown(text: str) -> str:
    """The user's names as they are, not read as Markdown."""
    return re.sub(r"([\\`*_\[\]$~<>|:#])", r"\\\1", text)


def flow_hints(now: hexfield.EnergyNow) -> list[str]:
    """Lines below the picture that explain values which may look wrong."""
    hints = []
    if any(c.kw is None for c in now.consumers):
        hints.append("„kein Wert“: nicht gemessen, der Verbrauch steckt beim Haus.")
    if now.grid_estimated:
        hints.append(
            "„ca.“: Der Netzzähler hinkt den Geräten gerade hinterher. Earnie berechnet das "
            "Netz deshalb aus den Geräten und dem letzten passenden Wert fürs Haus."
        )
    elif not now.house_known:
        hints.append(
            "Haus „unklar“: Die Geräte melden gerade mehr, als im Haus ankommt. Die Messwerte "
            "passen noch nicht zusammen."
        )
    return hints


def _render_flow_card(
    power: dict[str, float] | None, picture: hexfield.EnergyNow | None, facts: StatusFacts
) -> None:
    """„Energie gerade“: the hexagon field with every device and its live power."""
    with _card():
        st.markdown("**Energie gerade**")
        if power is None:
            st.caption("Live-Werte gerade nicht lesbar.")
            _render_battery_level()
            return
        if picture is None:
            from ui.sankey import dead_telemetry_warning_text

            st.warning(dead_telemetry_warning_text())
            return
        from ui.hexfield_component import hexfield as show_hexfield

        now = replace(picture, prices=cards.grid_prices(facts), cloud_pct=facts.cloud_pct)
        show_hexfield(hexfield.field_svg(now), key="cockpit_energy_now")
        if legend := hexfield.name_legend(now):
            st.caption(_plain_markdown(legend))
        if money := hexfield.money_text(now):
            st.caption(money)
        for hint in flow_hints(now):
            st.caption(hint)


def _render_battery_level() -> None:
    if not _has_house_battery():
        return
    soc = battery_soc()
    level = "Ladestand nicht lesbar" if soc is None else f"{soc:.0f} % voll"
    st.markdown(f"🔋 Batterie · {level}")


def ev_lives(evs: list[dict]) -> dict[str, tuple[bool | None, float | None, float | None]]:
    """One live read per EV and refresh, shared by the status sentence and the cards."""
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


def _render_ev_card(state: dict | None, ev: dict, now: datetime):
    """The card with its inputs; returns the place of its live line (``_render_live``)."""
    with _card():
        line = st.empty()
        if state is not None:
            inputs.render_ev_inputs(state, ev, now, heading=False)
    return line


def _has_heat() -> bool:
    if demo.active():
        return demo.day().has_heat
    from ui.cockpit_status import _is_house_heat

    return any(_is_house_heat(c) for c in config.get_flexible_consumers())


def _ready_markers(state: dict | None, evs: list[dict], now: datetime) -> tuple[day.ReadyMarker, ...]:
    """Active ready-by time and charge limit of each EV; none while the inputs file is broken."""
    if state is None:
        return ()  # ``load_inputs_state`` has named the error
    markers = []
    for ev in evs:
        deadline, _origin = inputs.active_input(state, ev, store.KIND_READY_BY, now)
        limit, _origin = inputs.active_input(state, ev, store.KIND_LIMIT_SOC, now)
        if isinstance(deadline, datetime):
            markers.append(day.ready_marker(deadline, limit, now))
    return tuple(markers)


def _render_axis(facts: StatusFacts, state: dict | None, evs: list[dict], now: datetime) -> None:
    from ui.number_format import localized_figure

    axis = day.day_axis(
        facts,
        has_battery=_has_house_battery(),
        has_ev=bool(evs),
        has_heat=_has_heat(),
        ready_markers=_ready_markers(state, evs, now),
    )
    if axis is None:
        return
    st.plotly_chart(
        localized_figure(day.day_figure(axis, now)),
        width="stretch",
        config={"displayModeBar": False},
        key="cockpit_day_axis",
    )
    st.caption("Preis: grün günstig, gelb mittel, rot teuer · 🔋 blau lädt, rot versorgt das Haus.")


def plan_lines(facts: StatusFacts, now: datetime) -> list[str]:
    """Next steps, price and sun of the plan card, one paragraph each."""
    steps = cards.next_steps(facts)
    lines = ["  \n".join(cards.step_label(step, now) for step in steps)] if steps else []
    if not steps:
        lines.append("Im Plan der nächsten 24 Stunden ändert sich nichts.")
    if (view := cards.price_view(facts)) is not None:
        lines.append(cards.price_line(view, now))
    if (sun := cards.pv_days(facts)) is not None:
        tomorrow = "noch offen" if sun.tomorrow_kwh is None else f"{sun.tomorrow_kwh:.0f} kWh"
        lines.append(f"☀️ Sonne heute noch {sun.today_rest_kwh:.0f} kWh · morgen {tomorrow}")
    return lines


def _render_plan_card(facts: StatusFacts, state: dict | None, evs: list[dict], now: datetime) -> None:
    """„So plant Earnie“: next steps, price and sun, the time axis of the day to open."""
    if facts.no_plan:
        return  # the status card says there is no plan
    steps, *rest = plan_lines(facts, now)
    with _card():
        st.markdown("**So plant Earnie**")
        (st.markdown if cards.next_steps(facts) else st.caption)(steps)
        for line in rest:
            st.write(line)
        with st.expander("Die nächsten 24 Stunden im Bild", key="cockpit_day_open"):
            _render_axis(facts, state, evs, now)


def _render_absence_card(state: dict | None, now: datetime) -> None:
    if state is None:
        return
    with _card():
        st.markdown("**🏖️ Abwesenheit**")
        inputs.render_absence_input(state, now, heading=False)


def _savings_title() -> tuple[str, str]:
    """(page title with the total saving, line below it: since when, or why there is no figure)."""
    from ui.ledger_kpi import LedgerKpiNotice, load_ledger_kpi
    from ui.saving_text import saving_text

    if demo.active():
        example = demo.day()
        title = f"{_PAGE_TITLE} · :small[{saving_text(example.savings_euro)}]"
        return title, f"Mit Earnie gespart seit {example.savings_since:%d.%m.%Y} (Beispielwert)"
    kpi = load_ledger_kpi()
    if isinstance(kpi, LedgerKpiNotice):
        return _PAGE_TITLE, kpi.text
    since = f"{kpi.chain_start:%d.%m.%Y}"
    if kpi.days == 0:
        return _PAGE_TITLE, f"Mit Earnie gespart: noch kein abgeschlossener Tag, Zählung seit {since}."
    if kpi.total_euro is None:
        return _PAGE_TITLE, f"Mit Earnie gespart: nicht auswertbar, Zählung seit {since}."
    return f"{_PAGE_TITLE} · :small[{saving_text(kpi.total_euro)}]", f"Vergleich mit und ohne Earnie seit {since}"


def _render_savings_card() -> None:
    """The savings chart of the Monitor; built only while the card is open."""
    card = st.expander("**💶 Mit Earnie gespart**", key=SAVINGS_OPEN_KEY, on_change="rerun")
    if not card.open:
        return
    with card:
        if demo.active():
            demo.render_savings(demo.day())
            st.caption("Den Verlauf als Chart gibt es nur mit einer echten Anlage.")
            return
        from runtime_store.optimization_history import HistoryReadError
        from ui.history_read_error import show_history_read_error
        from ui.live_mode import render_savings_chart

        try:
            render_savings_chart(chart_key="cockpit_savings_chart")
        except HistoryReadError as exc:
            show_history_read_error(exc, what="Ersparnis")


def render() -> None:
    title, savings_line = _savings_title()
    render_page_title_with_help(title, _HELP, key="home_scope_help", page_docs_key="cockpit")
    st.caption(savings_line)
    if demo.active():
        demo.render_playing(_render_content)
    else:
        _render_content()


def _settled(
    power: dict[str, float], picture: hexfield.EnergyNow, now: datetime
) -> tuple[dict[str, float], hexfield.EnergyNow]:
    """Power and picture with the grid estimated while its meter is late (``ui/cockpit_balance.py``)."""
    picture, st.session_state[_FITTING_KEY] = balance.settle(
        picture, st.session_state.get(_FITTING_KEY), now
    )
    if picture.grid_estimated:
        house = power["pv"] + picture.grid_kw + power["battery"]
        power = {**power, "grid": picture.grid_kw, "house": house}
    return power, picture


def live_state(evs: list[dict]) -> tuple:
    """(now, power, EV lives, picture, status, plan time, facts), all from the same reads."""
    now = _now()
    # The reads of one picture follow each other directly; loading the plan comes after them.
    power = _read_live_power()
    lives = ev_lives(evs)
    picture = energy.energy_now(power, lives) if power is not None and any(power.values()) else None
    facts, planned_at = _plan_facts(now, connected=power is not None)
    facts = with_plugs(facts, lives)
    if not demo.active():
        facts = replace(facts, silent=config.is_silent_mode())
    if picture is not None:
        if not demo.active():  # its figures always fit, and its clock jumps
            power, picture = _settled(power, picture, now)
        facts = with_live_power(
            facts, power,
            ev_kw=energy.kind_kw(picture.consumers, hexfield.KIND_EV, hexfield.KIND_WALLBOX),
            heat_kw=energy.kind_kw(picture.consumers, hexfield.KIND_HEAT),
        )
    return now, power, lives, picture, cockpit_status(facts), planned_at, facts


def _render_live(evs: list[dict], ev_lines: dict) -> None:
    """Status sentence, picture and the live line of each EV card."""
    now, power, lives, picture, status, planned_at, facts = live_state(evs)
    _render_status_card(status, planned_at, power is not None, now)
    _render_flow_card(power, picture, facts)
    for ev in evs:
        cid = str(ev["id"])
        ev_lines[cid].markdown(f"**🚗 {inputs.ev_label(ev)}** · {_ev_line(lives[cid])}")


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def _live_fragment(evs: list[dict], ev_lines: dict) -> None:
    reload_runtime_config()
    _render_live(evs, ev_lines)


def _render_plan(state: dict | None, evs: list[dict]) -> None:
    now = _now()
    facts, _planned_at = _plan_facts(now, connected=True)  # the plan card does not use the link
    _render_plan_card(facts, state, evs, now)


@st.fragment(run_every=CHARTS_FRAGMENT_RUN_EVERY)
def _plan_fragment(state: dict | None, evs: list[dict]) -> None:
    reload_runtime_config()
    _render_plan(state, evs)


def _render_content() -> None:
    now = _now()
    in_demo = demo.active()  # the time lapse draws the whole content again (``render_playing``)
    if in_demo:
        demo.render_banner(now)
    evs = inputs.ev_consumers()
    live_area = st.container()
    state = inputs.load_inputs_state()
    ev_lines = {str(ev["id"]): _render_ev_card(state, ev, now) for ev in evs}
    with live_area:
        (_render_live if in_demo else _live_fragment)(evs, ev_lines)
    _render_absence_card(state, now)
    (_render_plan if in_demo else _plan_fragment)(state, evs)
    _render_savings_card()
    if in_demo:
        return
    from ui.navigation import nav_page

    st.page_link(nav_page("monitor"), label="Zum Monitor (alle Charts)", icon="🔋")
    render_start_page_control("cockpit")
