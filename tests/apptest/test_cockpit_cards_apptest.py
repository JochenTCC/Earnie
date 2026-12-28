"""AppTest smoke of the Cockpit: the cards with a plan, a battery and an EV."""
from __future__ import annotations

import json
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
    from ui import cockpit_energy_now as energy
    from ui import cockpit_inputs_panel as inputs
    from ui.pages import page_home

    state = {"silent": False, "plan": True, "power": {"pv": 2.0, "grid": 0.0, "battery": -1.5, "house": 0.5},
             "ev": (True, 50.0, 40.0), "outdoor_c": None}
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    monkeypatch.setattr(config, "get_ui_start_page", lambda: "cockpit")
    monkeypatch.setattr(config, "is_silent_mode", lambda: state["silent"])
    monkeypatch.setattr(page_home, "_read_live_power", lambda: state["power"])
    monkeypatch.setattr(
        page_home, "_plan_facts",
        lambda now, connected: (_facts(now, plan=state["plan"]), now if state["plan"] else None),
    )
    monkeypatch.setattr(page_home, "_has_house_battery", lambda: True)
    monkeypatch.setattr(page_home, "battery_soc", lambda: 64.0)
    monkeypatch.setattr(page_home, "_ev_live", lambda _ev: state["ev"])
    monkeypatch.setattr(inputs, "_ev_consumers", lambda: [dict(_EV)])
    monkeypatch.setattr("ui.sankey._sankey_breakdown_consumers", lambda: [dict(_EV)])
    monkeypatch.setattr(energy, "_measured_kw", lambda: {"e_golf": 0.0})
    monkeypatch.setattr(energy, "_pv_fields", lambda: None)
    monkeypatch.setattr(energy, "_measured_outdoor_c", lambda: state["outdoor_c"])
    monkeypatch.setattr(energy, "_battery_socs", lambda: (64.0,))
    monkeypatch.setattr(energy, "_battery_names", lambda: ("Speicher",))
    monkeypatch.setattr(energy, "_dynamic_ev_ids", lambda: set())
    for name in ("marker_get_evcs_ready_by_time", "marker_get_evcs_limit_soc",
                 "marker_get_evcs_soc_min_immediate"):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    monkeypatch.setattr("ui.cockpit_week_plan_panel.render_week_plan", lambda _ev: None)
    monkeypatch.setattr("optimizer.absent_mode.read_ehal_absent_mode", lambda _doc=None: (None, False))
    return state


def _texts(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    return "\n".join(parts)


def _picture(at: AppTest) -> str:
    return "".join(json.loads(c.proto.json)["markup"] for c in at.get("bidi_component"))


def test_an_unplugged_car_leaves_a_free_wallbox(page):
    page["ev"] = (False, 50.0, 40.0)
    picture = _picture(AppTest.from_file(str(_SCRIPT)).run(timeout=30))
    assert "Wallbox" in picture and "frei" in picture and "Golf" not in picture


def test_the_grid_names_its_price_and_what_it_costs(page):
    page["power"] = {"pv": 0.0, "grid": 2.0, "battery": 0.0, "house": 2.0}
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert "→ 30,0 ct" in _picture(at) and "−60 ct/h" in _picture(at)
    assert any(c.value.startswith("Bezug kostet gerade 60 ct pro Stunde") for c in at.caption)


def test_the_sentence_agrees_with_the_picture(page):
    """The Cockpit sentence does not contradict the live power values shown in the picture."""
    page["power"] = {"pv": 0.4, "grid": 0.2, "battery": 0.0, "house": 0.6}
    page["ev"] = (True, 100.0, 40.0)
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    text = _texts(at)
    assert "Die Sonne lädt gerade die Batterie" not in text
    assert "Das Auto lädt ab" in text
    assert ">200 W<" in _picture(at) and ">600 W<" in _picture(at)


def _car_at(page, monkeypatch, *, grid: float, car_kw: float) -> None:
    page["power"] = {"pv": 0.0, "grid": grid, "battery": 0.0, "house": grid}
    monkeypatch.setattr("ui.cockpit_energy_now._measured_kw", lambda: {"e_golf": car_kw})


def test_the_grid_is_estimated_while_its_meter_is_late(page, monkeypatch):
    """A grid value lagging behind the car is shown as an estimate marked „ca.“."""
    _car_at(page, monkeypatch, grid=0.66, car_kw=0.0)
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    _car_at(page, monkeypatch, grid=0.66, car_kw=1.49)
    at.run(timeout=30)
    assert not at.exception, at.exception
    picture = _picture(at)
    assert "ca. 2,15 kW" in picture
    assert ">660 W<" in picture
    assert any(c.value.startswith("„ca.“") for c in at.caption)
    assert "Das Auto lädt gerade" in _texts(at)
    _car_at(page, monkeypatch, grid=2.21, car_kw=1.49)
    at.run(timeout=30)
    assert "ca. " not in _picture(at) and "2,21 kW" in _picture(at)


def test_without_an_earlier_picture_the_house_is_unclear(page, monkeypatch):
    _car_at(page, monkeypatch, grid=0.66, car_kw=1.49)
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert "unklar" in _picture(at)
    assert any(c.value.startswith("Haus „unklar“") for c in at.caption)


def test_long_names_are_spelled_out_below_the_picture(page, monkeypatch):
    fields = [("PV-Anlage Dach_Süd_1", 1.5), ("PV-Anlage Nord", 0.5)]
    monkeypatch.setattr("ui.cockpit_energy_now._pv_fields", lambda: fields)
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert ">Dach_Süd_1<" in _picture(at) and ">Nord<" in _picture(at)
    legend = r"Dach\_Süd\_1 = PV-Anlage Dach\_Süd\_1 · Nord = PV-Anlage Nord"
    assert legend in [c.value for c in at.caption]


def test_the_picture_shows_the_outdoor_sensor(page):
    assert "°C" not in _picture(AppTest.from_file(str(_SCRIPT)).run(timeout=30))
    page["outdoor_c"] = -3.2
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert ">−3 °C<" in _picture(at) and "Außentemperatur gemessen" in _picture(at)


def test_without_a_plan_the_grid_shows_no_price(page):
    page["plan"] = False
    page["power"] = {"pv": 0.0, "grid": 2.0, "battery": 0.0, "house": 2.0}
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert "2,00 kW" in _picture(at) and " ct" not in _picture(at)


def test_dead_meters_show_a_warning_instead_of_the_picture(page):
    page["power"] = {"pv": 0.0, "grid": 0.0, "battery": 0.0, "house": 0.0}
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert not at.get("bidi_component")
    assert any("0 kW" in w.value for w in at.warning)


def test_cards_render_in_order(page):
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    text = _texts(at)
    order = ["Die Sonne lädt gerade die Batterie", "Energie gerade", "**🚗 Golf**",
             "🏖️ Abwesenheit", "So plant Earnie", "Jetzt 30 ct"]
    positions = [text.find(item) for item in order]
    assert all(p >= 0 for p in positions), list(zip(order, positions))
    assert positions == sorted(positions)
    picture = _picture(at)
    assert "<svg" in picture and not at.get("html")
    assert "lädt 64%" in picture and "Golf 50%" in picture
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
    assert "Jetzt " not in text
    assert "So plant Earnie" not in text
    assert not at.get("plotly_chart")
    assert "🔋 Batterie · 64 % voll" in text
    assert "ändert sich nichts" not in text


def test_missing_devices_have_no_card(page, monkeypatch):
    from ui import cockpit_inputs_panel as inputs
    from ui.pages import page_home

    monkeypatch.setattr(page_home, "_has_house_battery", lambda: False)
    monkeypatch.setattr(inputs, "_ev_consumers", lambda: [])
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception
    text = _texts(at)
    assert "% voll" not in text and "**🚗" not in text


def test_the_time_axis_is_part_of_the_plan_card(page):
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert len(at.get("plotly_chart")) == 1


def _kpi(**change):
    from ui.ledger_kpi import LedgerKpi

    figures = dict(chain_start=datetime(2026, 11, 1), days=50, incomplete_days=0, total_euro=81.5,
                   chain_start_reason="", no_meter_names=(), openems=False)
    return LedgerKpi(**{**figures, **change})


@pytest.mark.parametrize("change, title, line", [
    ({}, "🏡 Cockpit · :small[81,50 € gespart]", "seit 01.11.2026"),
    ({"total_euro": -2.0}, "🏡 Cockpit · :small[2,00 € mehr ausgegeben]", "seit 01.11.2026"),
    ({"days": 0, "total_euro": None}, "🏡 Cockpit", "noch kein abgeschlossener Tag"),
    ({"total_euro": None}, "🏡 Cockpit", "nicht auswertbar"),
])
def test_the_title_names_the_saving(page, monkeypatch, change, title, line):
    monkeypatch.setattr("ui.ledger_kpi.load_ledger_kpi", lambda: _kpi(**change))
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert at.title[0].value == title
    assert any(line in c.value for c in at.caption)


def test_an_unreadable_ledger_is_named_below_the_title(page, monkeypatch):
    """An unreadable savings ledger is named in a caption below the title."""
    from ui.ledger_kpi import NOTICE_UNREADABLE, LedgerKpiNotice

    monkeypatch.setattr(
        "ui.ledger_kpi.load_ledger_kpi", lambda: LedgerKpiNotice(NOTICE_UNREADABLE, is_warning=True)
    )
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert at.title[0].value == "🏡 Cockpit"
    assert NOTICE_UNREADABLE in [c.value for c in at.caption]


def test_the_savings_chart_is_built_only_when_the_card_is_open(page, monkeypatch):
    drawn = []
    monkeypatch.setattr("ui.live_mode.render_savings_chart", lambda *, chart_key: drawn.append(chart_key))
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert drawn == []
    at.session_state["cockpit_savings_open"] = True
    at.run(timeout=30)
    assert not at.exception, at.exception
    assert drawn == ["cockpit_savings_chart"]


def test_silent_mode_replaces_the_sentence_about_the_plan(page):
    page["silent"] = True
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    text = _texts(at)
    assert "beobachtet nur" in text and "Die Sonne lädt gerade die Batterie" not in text
