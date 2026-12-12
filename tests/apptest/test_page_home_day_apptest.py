"""AppTest smoke of Cockpit prototype B „Mein Tag“ (P6): axis, tiles, inputs."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store import cockpit_inputs as store
from settings import ehal_marker_resolve
from ui.cockpit_status import NO_PLAN_MISSING, PlanSlot, StatusFacts

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_home_day.py"
_EV = {
    "id": "e_golf", "name": "Golf", "type": "ev",
    "charging_schedule": {"enabled": True, "target_soc_percent": 80,
                          "weekday": {"ready_by_hour": 7}, "weekend": {"ready_by_hour": 9}},
}


def _facts(now: datetime, plan: bool) -> StatusFacts:
    start = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    slots = tuple(
        PlanSlot(start=start + timedelta(minutes=15 * i), price_ct=12.0 if i < 8 else 30.0,
                 feed_in_ct=8.0, pv_kw=1.0, load_kw=0.5, battery_kw=1.0 if i < 4 else 0.0,
                 grid_kw=0.0, battery_command="", ev_kw=7.0 if 30 <= i < 40 else 0.0, heat_kw=0.0)
        for i in range(120)
    )
    return StatusFacts(now=now, connected=True, absent=False,
                       no_plan=None if plan else NO_PLAN_MISSING, slots=slots if plan else ())


@pytest.fixture
def page(tmp_path, monkeypatch):
    from ui import cockpit_inputs_panel as inputs
    from ui.pages import page_home, page_home_day

    state = {"plan": True}
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    monkeypatch.setattr(page_home, "_read_live_power", lambda: {"pv": 1.0, "grid": 0.0, "battery": -1.0, "house": 0.0})
    monkeypatch.setattr(page_home, "_plan_facts", lambda now, connected: (_facts(now, state["plan"]), now))
    monkeypatch.setattr(page_home, "_has_house_battery", lambda: True)
    monkeypatch.setattr(page_home, "_ev_live", lambda _ev: (True, 42.0, 40.0))
    monkeypatch.setattr(page_home_day, "_has_heat", lambda: False)
    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: 64.0)
    monkeypatch.setattr(inputs, "_ev_consumers", lambda: [dict(_EV)])
    for name in ("marker_get_evcs_ready_by_time", "marker_get_evcs_limit_soc",
                 "marker_get_evcs_soc_min_immediate"):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    monkeypatch.setattr("ui.cockpit_week_plan_panel.render_week_plan", lambda _ev: None)
    monkeypatch.setattr("optimizer.absent_mode.read_ehal_absent_mode", lambda _doc=None: (None, False))
    return state


def test_axis_tiles_and_inputs(page):
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert at.title[0].value == "🗓️ Mein Tag"
    assert len(at.get("plotly_chart")) == 1
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["🔋 Batterie"] == "64 %"
    assert metrics["🚗 Golf"] == "42 %"
    assert "Gespart" in metrics
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run()
    assert not at.exception
    qid = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
    assert store.load_state()["signals"][qid]["cockpit"]["value"] == 60


def test_without_plan_says_so(page):
    page["plan"] = False
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception
    assert not at.get("plotly_chart")
    assert any("keine Zeitachse" in i.value for i in at.info)


def test_unreadable_ledger_is_named_on_the_savings_tile(page, monkeypatch):
    """Review nit: an unreadable savings ledger was shown as „hat noch keine Zahl“."""
    from ui.ledger_kpi import NOTICE_UNREADABLE, LedgerKpiNotice

    monkeypatch.setattr(
        "ui.ledger_kpi.load_ledger_kpi", lambda: LedgerKpiNotice(NOTICE_UNREADABLE, is_warning=True)
    )
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert NOTICE_UNREADABLE in [c.value for c in at.caption]
