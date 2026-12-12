"""AppTest smoke of Cockpit prototype A (P5): the cards with a plan, a battery and an EV."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from streamlit.testing.v1 import AppTest

import config
from runtime_store import cockpit_inputs as store
from settings import ehal_marker_resolve
from ui.cockpit_status import NO_PLAN_MISSING, PlanSlot, StatusFacts

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_home.py"
_EV = {
    "id": "e_golf", "name": "Golf", "type": "ev",
    "charging_schedule": {"enabled": True, "target_soc_percent": 80,
                          "weekday": {"ready_by_hour": 7}, "weekend": {"ready_by_hour": 9}},
}


def _now() -> datetime:
    return datetime.now(ZoneInfo(config.get_planning_timezone()))


def _facts(now: datetime, *, plan: bool = True) -> StatusFacts:
    start = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    slots = tuple(
        PlanSlot(start=start + timedelta(minutes=15 * i), price_ct=12.0 if 8 <= i < 16 else 30.0,
                 feed_in_ct=8.0, pv_kw=2.0, load_kw=0.5, battery_kw=1.5 if i < 4 else -1.0,
                 grid_kw=0.0, battery_command="", ev_kw=7.0 if 20 <= i < 30 else 0.0, heat_kw=0.0)
        for i in range(140)
    )
    return StatusFacts(now=now, connected=True, absent=False,
                       no_plan=None if plan else NO_PLAN_MISSING, slots=slots if plan else ())


@pytest.fixture
def page(tmp_path, monkeypatch):
    from ui import cockpit_inputs_panel as inputs
    from ui.pages import page_home

    state = {"plan": True, "power": {"pv": 2.0, "grid": 0.0, "battery": -1.5, "house": 0.5},
             "ev": (True, 50.0, 40.0)}
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    monkeypatch.setattr(config, "get_ui_start_page", lambda: "cockpit")
    monkeypatch.setattr(page_home, "_read_live_power", lambda: state["power"])
    monkeypatch.setattr(
        page_home, "_plan_facts",
        lambda now, connected: (_facts(now, plan=state["plan"]), now if state["plan"] else None),
    )
    monkeypatch.setattr(page_home, "_has_house_battery", lambda: True)
    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: 64.0)
    monkeypatch.setattr(page_home, "_ev_live", lambda _ev: state["ev"])
    monkeypatch.setattr(inputs, "_ev_consumers", lambda: [dict(_EV)])
    for name in ("marker_get_evcs_ready_by_time", "marker_get_evcs_limit_soc",
                 "marker_get_evcs_soc_min_immediate"):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    monkeypatch.setattr("ui.cockpit_week_plan_panel.render_week_plan", lambda _ev: None)
    monkeypatch.setattr("optimizer.absent_mode.read_ehal_absent_mode", lambda _doc=None: (None, False))
    return state


def _texts(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    return "\n".join(parts)


def test_cards_render_in_order(page):
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    text = _texts(at)
    order = ["Die Sonne lädt gerade die Batterie", "Energie gerade", "**🔋 Batterie**",
             "**🚗 Golf**", "Als Nächstes", "Jetzt 30 ct", "🏖️ Abwesenheit"]
    positions = [text.find(item) for item in order]
    assert all(p >= 0 for p in positions), list(zip(order, positions))
    assert positions == sorted(positions)
    assert "64 % ▲ lädt" in text
    assert "angeschlossen · 50 % · ca. 110 km" in text
    assert "verbunden" in text


def test_ev_inputs_work_inside_the_card(page):
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run()
    assert not at.exception
    qid = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
    assert store.load_state()["signals"][qid]["cockpit"]["value"] == 60


def test_without_plan_and_live_values_the_cards_say_so(page):
    page.update(plan=False, power=None, ev=(None, None, None))
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception
    text = _texts(at)
    assert "Live-Werte gerade nicht lesbar." in text
    assert "keine Verbindung zur Anlage" in text
    assert "Stecker unbekannt" in text
    assert "Jetzt " not in text  # no price card without a plan
    # Review bug: the next-steps card said „ändert sich nichts“ although there is no plan.
    assert "Als Nächstes" not in text
    assert "ändert sich nichts" not in text


def test_missing_devices_have_no_card(page, monkeypatch):
    from ui import cockpit_inputs_panel as inputs
    from ui.pages import page_home

    monkeypatch.setattr(page_home, "_has_house_battery", lambda: False)
    monkeypatch.setattr(inputs, "_ev_consumers", lambda: [])
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception
    text = _texts(at)
    assert "**🔋 Batterie**" not in text and "**🚗" not in text
