"""What the web pages Cockpit and Monitor show, as JSON types (``internal doc web-ui``).

Every figure and sentence comes from the functions the Streamlit pages use; this module only
puts them together instead of rendering them. It runs in the daemon and therefore never
reloads the configuration: the planning cycle does that, and a reload in the middle of a
cycle would change its settings.

Texts are the Markdown subset the pages use (bold, code, line break); ``static/app.js``
escapes them first and then sets the format. Parts of the Streamlit pages that are missing here
are listed in ``internal doc web-ui``.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any

import config
from data import live_consumption
from integrations import ehal_live
from optimizer import cockpit_inputs_resolve as rule
from optimizer import schedule
from runtime_store import cockpit_inputs as store
from runtime_store import main_daemon, run_state
from runtime_store.ehal_setup import active_ehal_backend, backend_label
from runtime_store.live_display_loader import load_live_display_snapshot, snapshot_completed_at
from runtime_store.live_optimization_debug import snapshot_no_plan
from runtime_store.optimization_history import HistoryReadError
from ui import chart_account_render as account
from ui import cockpit_cards as cards
from ui import cockpit_day as day
from ui import cockpit_energy_now as energy
from ui import cockpit_hexfield as hexfield
from ui import cockpit_inputs_panel as inputs
from ui import ledger_kpi, live_mode, s2_navigation, sankey, sankey_produktiv
from ui.chart_account_view import ANCHOR_START, build_account_view
from ui.chart_aspect import DEFAULT_MIN_HEIGHT_PX
from ui.chart_baseline_label import chart_baseline_label_context
from ui.chart_consumer_stack import chart_flex_consumers_context
from ui.chart_context import (
    cycle_offset_for_sa0_date, live_now, max_sunrise_cycle_offset, s2_date_picker_bounds, sa0_date_for_s2_cycle,
)
from ui.chart_legend_mobile import legend_entries_from_figure
from ui.charts import build_power_soc_chart_figure
from ui.cockpit_status import cockpit_status, with_live_power
from ui.fragment_refresh import main_sync_poll_interval_sec
from ui.frontend import st
from ui.number_format import localized_figure
from ui.pages import page_home as home
from ui.pv_snow_panel import fmt_moment
from ui.s2_viewport import is_phone_request, resolve_s2_span
from ui.simulation_display_bundle import build_optimization_display_bundle_from_snapshot
from ui.simulation_results import chart1_arguments
from ui.web import backup, devices, ehal_com, panels, service

logger = logging.getLogger(__name__)


def _chart(figure, chart_id: str | None, *, min_height_px: int = DEFAULT_MIN_HEIGHT_PX,
           height_fraction: float = 1.0, legend: bool = True) -> dict[str, Any]:
    """Figure JSON plus the box rule of ``ui/chart_aspect.py`` (phones: the figure's height)."""
    out: dict[str, Any] = {"legend": legend_entries_from_figure(figure) if legend else []}
    if chart_id is not None and not is_phone_request():
        out["ratio"] = config.get_ui_chart_aspect_ratio(chart_id) / height_fraction
        out["min_height"] = round(min_height_px * height_fraction)
        figure.update_layout(height=None)
    return {**out, **localized_figure(figure).to_plotly_json()}


# --- Cockpit -------------------------------------------------------------------------------


def _flow_card(power: dict | None, picture: hexfield.EnergyNow | None, facts) -> dict[str, Any]:
    if power is None:
        lines = ["Live-Werte gerade nicht lesbar."]
        if home._has_house_battery():
            soc = home.battery_soc()
            level = "Ladestand nicht lesbar" if soc is None else f"{soc:.0f} % voll"
            lines.append(f"🔋 Batterie · {level}")
        return {"captions": lines}
    if picture is None:
        return {"warning": sankey.dead_telemetry_warning_text(), "captions": []}
    now = replace(picture, prices=cards.grid_prices(facts), cloud_pct=facts.cloud_pct)
    captions = [text for text in (hexfield.name_legend(now), hexfield.money_text(now)) if text]
    captions += home.flow_hints(now)
    return {"svg": hexfield.field_svg(now), "captions": captions}


# The last picture whose readings fitted together. Streamlit keeps it per session; a request has
# none, and every browser shows the same house.
_fitting: dict[str, Any] = {}


def cockpit_live() -> dict[str, Any]:
    """Status sentence, picture and EV lines from the same reads (``page_home._render_live``)."""
    evs = inputs.ev_consumers()
    st.session_state.update(_fitting)
    now, power, lives, picture, status, planned_at, facts = home.live_state(evs)
    if home._FITTING_KEY in st.session_state:
        _fitting[home._FITTING_KEY] = st.session_state[home._FITTING_KEY]
    return {
        "status": {
            "icon": status.icon,
            "sentence": status.sentence,
            "reason": status.reason,
            "link": home.link_text(planned_at, power is not None),
        },
        "flow": _flow_card(power, picture, facts),
        "evs": {cid: home._ev_line(live) for cid, live in lives.items()},
        "at": now.isoformat(),
    }


def _ev_inputs(state: dict, ev: dict, now: datetime) -> dict[str, Any]:
    deadline, ready_origin = inputs.active_input(state, ev, store.KIND_READY_BY, now)
    limit, limit_origin = inputs.active_input(state, ev, store.KIND_LIMIT_SOC, now)
    floor, floor_origin = inputs.active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
    known = isinstance(deadline, datetime)
    on = inputs.charge_now_on(floor, floor_origin, limit)
    return {
        "ready": f"{deadline.astimezone(now.tzinfo):%H:%M}" if known else None,
        "ready_origin": inputs.ready_caption(known, ready_origin, now),
        "limit": None if limit is None else int(limit),
        "limit_options": [] if limit is None else inputs.limit_options(int(limit), limit_origin),
        "limit_origin": inputs.origin_label(limit_origin, now),
        "charge_now": on,
        "charge_now_disabled": limit is None and not on,
        "charge_now_origin": inputs.charge_now_caption(floor, floor_origin, on, now),
        "exceptions": any(
            o.origin == rule.ORIGIN_COCKPIT for o in (ready_origin, limit_origin, floor_origin)
        ),
    }


def _absence(state: dict, now: datetime) -> dict[str, Any]:
    from optimizer.absent_mode import resolve_absent_status

    until = store.absence_until(state, now)
    return {
        "on": until is not None,
        "until": (until.date() if until is not None else now.date() + timedelta(days=7)).isoformat(),
        "min": (now.date() + timedelta(days=1)).isoformat(),
        "caption": until and f"im Cockpit eingeschaltet · gilt bis {fmt_moment(until, now, is_end=False)}",
        "smarthome": bool(resolve_absent_status().get("ehal_live")),
    }


def _day_axis(facts, state: dict | None, evs: list[dict], now: datetime) -> dict[str, Any] | None:
    axis = day.day_axis(
        facts,
        has_battery=home._has_house_battery(),
        has_ev=bool(evs),
        has_heat=home._has_heat(),
        ready_markers=home._ready_markers(state, evs, now),
    )
    return None if axis is None else _chart(day.day_figure(axis, now), None, legend=False)


def cockpit_page(message: str | None = None) -> dict[str, Any]:
    """Title, inputs and plan card: what changes with the plan or an input."""
    now = home._now()
    evs = inputs.ev_consumers()
    title, savings_line = home._savings_title()
    out: dict[str, Any] = {"title": title, "savings_line": savings_line, "error": None, "message": message}
    state: dict | None = None
    try:
        state = inputs.read_state()
    except (ValueError, OSError) as exc:
        out["error"] = f"Die Cockpit-Eingaben sind nicht lesbar: {str(exc).rstrip('.')}. Earnie plant ohne sie weiter."
    out["wallboxes"], out["snow"] = panels.wallboxes(), panels.snow_panel()
    out["evs"] = [
        {"id": str(ev["id"]), "label": inputs.ev_label(ev),
         "inputs": None if state is None else _ev_inputs(state, ev, now),
         "week": panels.week_plan(str(ev["id"]))}
        for ev in evs
    ]
    out["absence"] = None if state is None else _absence(state, now)
    facts, _planned_at = home._plan_facts(now, connected=True)
    out["plan"] = None
    if not facts.no_plan:
        out["plan"] = {"lines": home.plan_lines(facts, now), "axis": _day_axis(facts, state, evs, now)}
    return out


def _ev_change(kind: Any, ev: dict, body: dict[str, Any]):
    if kind == "ready":
        return inputs.ready_change(ev, time.fromisoformat(str(body.get("value"))))
    if kind == "limit":
        value = body.get("value")
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError(f"Ladeziel muss eine ganze Zahl von 0 bis 100 sein (ist {value!r}).")
        return inputs.limit_change(ev, value)
    raise ValueError(f"Unbekannte Eingabe: {kind!r}.")


def _change_ev(body: dict[str, Any]) -> str | None:
    ev = next((ev for ev in inputs.ev_consumers() if str(ev["id"]) == body.get("ev")), None)
    if ev is None:
        raise ValueError(f"Unbekanntes E-Auto: {body.get('ev')!r}.")
    if body.get("kind") == "week":
        return panels.change_week(str(ev["id"]), body)
    if body.get("kind") == "charge_now":
        on = panels.flag(body)
        inputs.apply_change(inputs.charge_now_change(ev, on))
        return None if on else inputs.run_after_charge_now_off()
    if body.get("kind") == "reset":
        return inputs.run_after_charge_now_off() if inputs.end_exceptions(ev, inputs.apply_change) else None
    inputs.apply_change(_ev_change(body.get("kind"), ev, body))
    return None


def _change_absence(body: dict[str, Any]) -> None:
    until = body.get("until")
    inputs.apply_change(
        inputs.absence_change(panels.flag(body), date.fromisoformat(until) if until else None)
    )


# Inputs that belong to no EV; everything else is one of an EV.
_HOUSE_INPUTS = {
    "absence": _change_absence,
    "wallbox": panels.pick_ev,
    "snow": panels.change_snow,
    "snow_reset": lambda _body: panels.snow.reset_state(),
    "reset_file": lambda _body: store.reset_file(),
}


def change_input(body: dict[str, Any]) -> dict[str, Any]:
    """One input; the answer is its page as it is now. The rules are those of the Streamlit widgets."""
    for page in (devices, service, backup, ehal_com):
        if str(body.get("kind")) in page.INPUTS:
            return page.change(body)
    return cockpit_page(_HOUSE_INPUTS.get(str(body.get("kind")), _change_ev)(body))


# --- Monitor -------------------------------------------------------------------------------


def monitor_live() -> dict[str, Any]:
    """Live power flow and the countdown."""
    main_state = run_state.load_run_state()
    out: dict[str, Any] = {
        "caption": sankey_produktiv.produktiv_caption(main_state),
        "countdown": _countdown(main_state),
        "chart": None,
        "warning": None,
        "scale": None,
    }
    data = ehal_live.read_live_power_kw()
    if data is None:
        label = backend_label(active_ehal_backend())
        out["warning"] = f"⚠️ Live-Leistungswerte konnten nicht von {label} geladen werden."
        return out
    flex_kw = live_consumption.fetch_live_flex_kw_for_ui(main_state)
    breakdown = live_consumption.build_consumption_snapshot(data, flex_kw)
    if live_consumption.is_dead_telemetry_snapshot(breakdown):
        out["warning"] = sankey.dead_telemetry_warning_text()
        return out
    figure = sankey._create_live_flow_sankey(
        data, current_soc=ehal_live.read_ess_soc(), breakdown=breakdown, main_state=main_state
    )
    box_min_height = int(figure.layout.height)
    fraction = 1.0
    try:
        out["scale"], fraction = sankey._apply_flow_scale(
            figure,
            data,
            reference_kw=sankey._flow_reference_kw(),
            consumer_count=len(sankey._sankey_breakdown_consumers()) if breakdown else 0,
            phone=is_phone_request(),
        )
    except HistoryReadError as exc:
        out["warning"] = f"Höhe des Energiefluss-Diagramms: {exc}"
    out["chart"] = _chart(
        figure, "sankey", min_height_px=box_min_height, height_fraction=fraction, legend=False
    )
    return out


def _countdown(main_state: dict | None) -> dict[str, Any]:
    epoch = run_state.completed_at_epoch(main_state)
    return {
        "last": None if epoch is None else f"{datetime.fromtimestamp(epoch):%H:%M:%S}",
        "next": f"{schedule.next_quarter_hour_datetime():%H:%M}",
        "seconds": max(0, int(schedule.seconds_until_next_quarter_hour())),
    }


def _sync_notices(main_state: dict | None, snapshot: dict | None) -> list[dict[str, str]]:
    """The notices above Chart 1 (``live_mode._live_optimization_prepare_fragment``)."""
    from ui.main_py_sync import main_py_sync_status_message

    warnings = [live_mode.pv_source_notice_text(main_state), live_mode.ess_limit_echo_notice_text(main_state)]
    notices = [{"kind": "warning", "text": text} for text in warnings if text]
    _ready, reason, retry_sec, wait_sec, fresh = schedule.live_simulation_readiness(
        (main_state or {}).get("completed_at"),
        poll_sec=main_sync_poll_interval_sec(),
        persisted_completed_at=snapshot_completed_at(snapshot),
        daemon_alive=main_daemon.status().state == "running",
    )
    if reason == "wait_main":
        notices.append({"kind": "info", "text": main_py_sync_status_message(retry_sec, wait_sec, reason)})
    elif reason == "main_down" and (text := live_mode.main_down_notice_text(snapshot, persisted_fresh=fresh)):
        notices.append({"kind": "info" if fresh else "warning", "text": text})
    if snapshot is None:
        notices.append({"kind": "info", "text": "Warte auf ersten main.py-Durchlauf für diesen Slot …"})
    return notices


def _navigate(params: dict[str, str], span: str, now: datetime) -> tuple[int, int]:
    """Window to show: ``cycle`` / ``segment`` moved by ``go``, or the window of ``date``."""
    cycle, segment = int(params.get("cycle", 0)), int(params.get("segment", 0))
    if cycle < 0 or segment not in (0, 1):
        raise ValueError(f"Unbekanntes Fenster: cycle={cycle}, segment={segment}.")
    if span == "full":
        segment = 0
    if "date" in params:
        offset = cycle_offset_for_sa0_date(date.fromisoformat(params["date"]), now=now)
        if offset is None:
            raise ValueError(f"Für {params['date']} gibt es keine Log-Daten.")
        return offset, 0
    go_to = params.get("go")
    if go_to == "back":
        return s2_navigation.apply_s2_nav_back(cycle, segment, max_sunrise_cycle_offset(now), span=span)
    if go_to == "forward":
        return s2_navigation.apply_s2_nav_forward(cycle, segment, span=span)
    if go_to is not None:
        raise ValueError(f"Unbekannte Navigation: {go_to!r}.")
    return cycle, segment


def _navigation(cycle: int, segment: int, span: str, now: datetime) -> dict[str, Any]:
    bounds = s2_date_picker_bounds(now)
    shown = 0 if segment == 1 else cycle
    return {
        "cycle": cycle,
        "segment": segment,
        "back": not s2_navigation.s2_back_disabled(cycle, segment, max_sunrise_cycle_offset(now), span=span),
        "forward": not s2_navigation.s2_forward_disabled(cycle, segment, span=span),
        "today": not s2_navigation.s2_heute_disabled(cycle, segment, span=span),
        "date": sa0_date_for_s2_cycle(shown, now=now).isoformat(),
        "min": bounds and bounds[0].isoformat(),
        "max": bounds and bounds[1].isoformat(),
    }


def _chart1(bundle) -> dict[str, Any]:
    flex = list(bundle.flex_consumers) if bundle.flex_consumers else None
    with chart_flex_consumers_context(flex), chart_baseline_label_context(bundle.baseline_label):
        figure = build_power_soc_chart_figure(
            bundle.display_df, bundle.baseline_df, bundle.display_matched, **chart1_arguments(bundle)
        )
    return {
        **_chart(figure, "chart1"),
        "title": bundle.chart_header_label,
        "captions": [bundle.baseline_soc_hint] if bundle.baseline_soc_hint else [],
    }


def _chart2(bundle, anchor: str) -> dict[str, Any]:
    if anchor not in account.ANCHOR_LABELS:
        raise ValueError(f"Unbekannte Verankerung: {anchor!r}.")
    view_data = bundle.savings_view
    ledger = view_data.get("ledger_savings")
    try:
        with chart_baseline_label_context(bundle.baseline_label):
            slots = account.account_slots(
                view_data, history_slot_count=int(bundle.history_slot_count or 0), slot_count=len(bundle.display_df)
            )
            view = build_account_view(slots, anchor if slots.anchor > 0 else ANCHOR_START)
            figure = account.build_account_figure(
                bundle.display_df, slots, view,
                ledger=ledger,
                chart_window=bundle.chart_context.chart_window if bundle.chart_context else None,
                chart_zones=bundle.chart_zones,
                slot_qualities=bundle.chart_qualities,
                sun_markers=bundle.sun_markers,
                plan_soc_correction=account.plan_soc_correction_eur(view_data, anchor=slots.anchor),
            )
    except ValueError as exc:
        logger.warning("Chart 2 cannot be drawn: %s", exc)
        return {"error": f"Chart 2 kann nicht gezeichnet werden: {exc}"}
    hints = [account.energy_difference_hint(view), (ledger or {}).get("hint")]
    return {
        **_chart(figure, "chart2"),
        "title": account.CHART2_TITLE,
        "anchors": account.ANCHOR_LABELS if slots.anchor > 0 else {},
        "anchor": anchor,
        "captions": [hint for hint in hints if hint],
    }


def _savings_tile(bundle, now: datetime) -> dict[str, Any]:
    ledger = bundle.savings_view.get("ledger_savings") if bundle is not None else None
    kpi = ledger_kpi.load_ledger_kpi()
    if isinstance(kpi, ledger_kpi.LedgerKpiNotice):
        return {"warning": kpi.text} if kpi.is_warning else {"captions": [kpi.text]}
    label, amount, caption = ledger_kpi.figure_texts(kpi)
    extra = [ledger_kpi.chain_switch_text(kpi), ledger_kpi.today_text(ledger, now)]
    return {
        "label": label,
        "amount": amount,
        "help": ledger_kpi.tile_help(kpi),
        "captions": [text for text in (caption, *extra) if text],
    }


def _bundle(snapshot: dict | None, cycle: int, segment: int, span: str, now: datetime):
    if snapshot is None or snapshot_no_plan(snapshot):
        return None
    return build_optimization_display_bundle_from_snapshot(
        snapshot, cycle_offset=cycle, segment_index=segment, now=now, span=span
    )


def charts_key(params: dict[str, str]) -> tuple:
    """What the charts depend on; the server keeps the answer while this stays the same."""
    snapshot = load_live_display_snapshot()
    slot = schedule.quarter_hour_slot_key()
    state = run_state.load_run_state() or {}
    return (
        live_mode._snapshot_cache_key(slot, snapshot, 0, 0, resolve_s2_span()),
        state.get("completed_at"),
        tuple(sorted(params.items())),
    )


def monitor_charts(params: dict[str, str]) -> dict[str, Any]:
    now, span = live_now(), resolve_s2_span()
    cycle, segment = _navigate(params, span, now)
    snapshot = load_live_display_snapshot()
    bundle = _bundle(snapshot, cycle, segment, span, now)
    no_plan = snapshot_no_plan(snapshot) if snapshot is not None else None
    return {
        "notices": _sync_notices(run_state.load_run_state(), snapshot),
        "no_plan": live_mode._no_plan_notice(str(no_plan)) if no_plan else None,
        "nav": _navigation(cycle, segment, span, now),
        "chart1": None if bundle is None else _chart1(bundle),
        "savings": _savings_tile(bundle, now),
        "chart2": None if bundle is None else _chart2(bundle, params.get("anchor", ANCHOR_START)),
    }


def cockpit_savings(params: dict[str, str]) -> dict[str, Any]:
    """Savings tile and Chart 2 of the current window (``live_mode.render_savings_chart``)."""
    now = live_now()
    bundle = _bundle(load_live_display_snapshot(), 0, 0, resolve_s2_span(), now)
    return {
        "savings": _savings_tile(bundle, now),
        "chart2": None if bundle is None else _chart2(bundle, params.get("anchor", ANCHOR_START)),
    }
