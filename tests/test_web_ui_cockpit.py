"""Web Cockpit: weekly plan, wallboxes, snow switch, notices, expert switch, start without Streamlit."""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from runtime_store.optimize_request import OptimizeRequestError
from scripts import container_healthcheck, run_streamlit, run_web
from ui import cockpit_hexfield as hexfield
from ui.web import panels, payload, server, shell

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def optimize_calls(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr("runtime_store.optimize_request.request_run_after_cockpit_change", lambda: calls.append(1))
    return calls


@pytest.fixture
def saved_week(monkeypatch) -> list:
    saved: list = []
    monkeypatch.setattr(panels.week, "save_to_profile", lambda ev, day, **change: saved.append((ev, day, change)))
    return saved


# --- weekly plan ---------------------------------------------------------------------------


def test_week_change_is_saved_and_asks_for_a_new_plan(saved_week, optimize_calls):
    last = {"ready_by_hour": 5, "daily_rest_soc": 40.0}
    assert panels.change_week("ev", {"day": "weekday", "ready": 6}) is None
    assert panels.change_week("ev", {"day": "weekend", "on": True, "restore": last}) is None
    assert saved_week == [
        ("ev", "weekday", {"ready_by_hour": 6}),
        ("ev", "weekend", {"enabled": True, "restore": last}),
    ]
    assert len(optimize_calls) == 2


@pytest.mark.parametrize(
    "body",
    [{}, {"day": "weekday"}, {"day": "weekday", "ready": "6"}, {"day": "weekday", "ready": True},
     {"day": "weekday", "on": "ja"}, {"day": "weekday", "on": True, "restore": 7}],
)
def test_week_change_refuses_wrong_input(saved_week, optimize_calls, body):
    with pytest.raises(ValueError):
        panels.change_week("ev", body)
    assert saved_week == [] and optimize_calls == []


def test_week_change_names_a_failed_request_and_a_read_only_configuration(saved_week, monkeypatch):
    from runtime_store.shadow.errors import ConfigReadOnlyError

    def unreachable():
        raise OptimizeRequestError("weg")

    monkeypatch.setattr("runtime_store.optimize_request.request_run_after_cockpit_change", unreachable)
    assert "nächsten Lauf" in panels.change_week("ev", {"day": "weekday", "ready": 6})

    def refused(*_args, **_change):
        raise ConfigReadOnlyError("schreibgeschützt")

    monkeypatch.setattr(panels.week, "save_to_profile", refused)
    with pytest.raises(ValueError, match="schreibgeschützt"):
        panels.change_week("ev", {"day": "weekday", "ready": 6})


def test_unreadable_week_plan_is_named(monkeypatch):
    def broken(_ev):
        raise KeyError("Unbekanntes Hausprofil")

    monkeypatch.setattr(panels.week, "read_blocks", broken)
    assert "Unbekanntes Hausprofil" in panels.week_plan("ev")["error"]


# --- wallboxes -----------------------------------------------------------------------------


@pytest.fixture
def wallbox_snapshot(monkeypatch) -> list:
    evs = [{"id": "car_a", "name": "Kombi"}, {"id": "car_c", "name": "Kleinwagen"}]
    boxes = {"lp1": {"label": "Garage"}, "lp2": {"label": "Carport", "unknown_vehicle": "immediate"}}
    rows = [
        {"wallbox_id": "lp1", "status": "free", "session": None, "candidates": ["car_a", "car_c"]},
        {"wallbox_id": "lp2", "status": "plugged_unknown", "session": "s1", "candidates": ["car_a", "car_c"]},
    ]
    monkeypatch.setattr(panels.wallbox, "dynamic_setup", lambda: (evs, boxes))
    monkeypatch.setattr(
        panels.ev_assignments, "read_assignments_snapshot", lambda: {"wallboxes": rows, "updated_at": "jetzt"}
    )
    sent: list = []
    monkeypatch.setattr(panels.wallbox, "send_pick", lambda *pick: sent.append(pick))
    return sent


def test_wallboxes_offer_a_choice_only_where_a_car_is_plugged_in(wallbox_snapshot):
    free, plugged = panels.wallboxes()["rows"]
    assert (free["text"], free["choices"]) == ("**Garage:** frei", [])
    assert "lädt sofort mit Höchststrom" in plugged["text"]
    assert plugged["choices"] == [["car_a", "Kombi"], ["car_c", "Kleinwagen"]]


def test_pick_is_sent_only_for_the_session_the_user_saw(wallbox_snapshot):
    pick = {"wallbox": "lp2", "ev": "car_a", "session": "s1"}
    for wrong in ({"session": "s0"}, {"ev": "other"}, {"wallbox": "lp1"}, {"wallbox": None}):
        with pytest.raises(ValueError):
            panels.pick_ev({**pick, **wrong})
    assert wallbox_snapshot == []
    assert panels.pick_ev(pick) is None
    assert wallbox_snapshot == [("lp2", "car_a", "s1")]


def test_no_wallbox_card_without_a_dynamic_ev(monkeypatch):
    monkeypatch.setattr(panels.wallbox, "dynamic_setup", lambda: ([], {}))
    assert panels.wallboxes() is None


# --- snow ----------------------------------------------------------------------------------


def test_snow_switch_changes_only_a_shown_plane(monkeypatch):
    changed: list = []
    view = panels.snow.SnowView(planes=(panels.snow.PlaneSwitch("roof", "Dach", False, None),))
    monkeypatch.setattr(panels.snow, "snow_view", lambda: view)
    monkeypatch.setattr(panels.snow, "set_snow", lambda *change: changed.append(change))
    with pytest.raises(ValueError):
        panels.change_snow({"plane": "other", "on": True})
    panels.change_snow({"plane": "roof", "on": True})
    assert changed == [("roof", True)]


def test_snow_card_is_missing_when_there_is_nothing_to_say(monkeypatch):
    for view in (None, panels.snow.SnowView()):
        monkeypatch.setattr(panels.snow, "snow_view", lambda view=view: view)
        assert panels.snow_panel() is None
    monkeypatch.setattr(panels.snow, "snow_view", lambda: panels.snow.SnowView(error="kaputt"))
    assert panels.snow_panel()["reset"]


def test_broken_inputs_file_can_be_reset(monkeypatch):
    done: list = []
    monkeypatch.setattr(payload.store, "reset_file", lambda: done.append(1))
    monkeypatch.setattr(payload, "cockpit_page", lambda message=None: {})
    payload.change_input({"kind": "reset_file"})
    assert done == [1]


# --- frame ---------------------------------------------------------------------------------


def test_the_grid_is_estimated_across_requests_while_its_meter_is_late(monkeypatch):
    """A car starts, the grid meter follows later: each request is its own session."""
    from ui.cockpit_status import NO_PLAN_MISSING, StatusFacts
    from ui.web.request import WebRequest, streamlit_view, web_request

    home = payload.home
    now = datetime(2026, 12, 25, 12, tzinfo=ZoneInfo("Europe/Vienna"))
    power = {"pv": 0.0, "grid": 0.5, "battery": 0.0, "house": 0.5}
    cars: list[float] = []

    def picture(_power, _lives):
        devices = tuple(hexfield.Consumer(hexfield.KIND_EV, "Auto", kw) for kw in cars)
        return hexfield.EnergyNow((0.0,), 0.5, 0.0, (), devices, dark=True)

    for module in (payload, home):
        monkeypatch.setattr(module, "st", streamlit_view)
    monkeypatch.setattr(payload, "_fitting", {})
    monkeypatch.setattr(payload.inputs, "ev_consumers", list)
    monkeypatch.setattr(home, "_now", lambda: now)
    monkeypatch.setattr(home, "_read_live_power", lambda: dict(power))
    monkeypatch.setattr(home.energy, "energy_now", picture)
    monkeypatch.setattr(home, "_plan_facts", lambda *_a, **_k: (StatusFacts(now, True, False, NO_PLAN_MISSING, ()), None))

    def captions() -> str:
        with web_request(WebRequest()):
            return " ".join(payload.cockpit_live()["flow"]["captions"])

    cars[:] = [0.0]
    assert "ca." not in captions()
    cars[:] = [3.5]
    assert "„ca.“" in captions()
    monkeypatch.setattr(payload, "_fitting", {})
    assert "„unklar“" in captions()  # nothing to estimate from


def test_monitor_only_in_the_expert_version(monkeypatch):
    monkeypatch.setattr(shell.config, "get_ui_start_page", lambda: "monitor")
    monkeypatch.delenv(server.EXPERT_ENV, raising=False)
    assert (shell.pages(), shell.meta()["start_page"]) == (["cockpit", "devices", "analysis", "setup", "house_config", "scenario_editor", "tariffs", "service", "backend", "ehal", "backup"], "cockpit")
    monkeypatch.setenv(server.EXPERT_ENV, "1")
    assert (shell.pages(), shell.meta()["start_page"]) == (["cockpit", "monitor", "devices", "analysis", "setup", "house_config", "scenario_editor", "tariffs", "service", "backend", "ehal", "backup"], "monitor")
    monkeypatch.setenv(server.EXPERT_ENV, "ja")
    with pytest.raises(ValueError, match=server.EXPERT_ENV):
        server.is_expert()


def test_analysis_needs_the_live_mode(monkeypatch):
    monkeypatch.setattr(shell, "get_enabled_ui_mode_keys", lambda: ["sunset2sunset"])
    assert "cockpit" in shell.pages() and "analysis" not in shell.pages()


def test_scenario_and_tariffs_need_the_house_configuration(monkeypatch):
    monkeypatch.setattr(shell.setup_readiness, "is_scenario_editor_unlocked", lambda: False)
    assert not {"scenario_editor", "tariffs"} & set(shell.pages())
    monkeypatch.setattr(shell.setup_readiness, "is_scenario_editor_unlocked", lambda: True)
    assert {"scenario_editor", "tariffs"} <= set(shell.pages())


@pytest.mark.parametrize(("planned", "connected", "unlocked", "live", "start"), [
    (False, False, False, True, "backend"),
    (False, False, False, False, "setup"),
    (False, True, False, True, "setup"),
    (True, True, False, True, "ehal"),
    (True, True, True, True, "cockpit"),
])
def test_a_new_installation_shows_only_the_setup_pages(monkeypatch, planned, connected, unlocked, live, start):
    monkeypatch.delenv(server.EXPERT_ENV, raising=False)
    monkeypatch.setattr(shell.config, "get_ui_start_page", lambda: "cockpit")
    monkeypatch.setattr(shell.setup_readiness, "is_setup_navigation_restricted", lambda: not planned)
    monkeypatch.setattr(shell.setup_readiness, "is_sb_configured", lambda: connected)
    monkeypatch.setattr(shell.setup_readiness, "is_betrieb_unlocked", lambda: unlocked)
    monkeypatch.setattr(shell, "get_enabled_ui_mode_keys", lambda: ["live_environment"] if live else [])
    meta = shell.meta()
    assert (meta["start_page"], meta["incomplete"]) == (start, not unlocked)
    assert ("cockpit" in meta["pages"], "setup" in meta["pages"]) == (unlocked, True)


def test_what_is_missing_stands_above_every_page(monkeypatch):
    monkeypatch.setattr(shell.setup_progress, "setup_progress_notice", lambda: ("info", "noch offen"))
    assert {"kind": "info", "text": "noch offen"} in shell.notices()


def test_downgrade_warning_stays_for_every_window(monkeypatch):
    pending = ["älter"]
    monkeypatch.setattr(shell, "_downgrade", None)
    monkeypatch.setattr(shell.version_track, "consume_downgrade_warning", lambda: pending.pop() if pending else None)
    monkeypatch.setattr(shell, "_drift_text", lambda: None)
    for _window in range(2):
        assert {"kind": "warning", "text": "älter"} in shell.notices()


# --- start and health check ----------------------------------------------------------------


def test_ui_choice_is_strict(monkeypatch):
    for raw, web in (("", False), ("streamlit", False), ("web", True)):
        monkeypatch.setenv(run_web.UI_ENV, raw)
        assert run_web.web_ui_selected() is web
    monkeypatch.setenv(run_web.UI_ENV, "app")
    with pytest.raises(ValueError, match=run_web.UI_ENV):
        run_web.web_ui_selected()


def test_container_command_starts_the_web_ui_when_chosen(monkeypatch):
    monkeypatch.setattr("runtime_store.dotenv_loader.load_app_dotenv", lambda **_kwargs: None)
    monkeypatch.setattr(run_web, "main", lambda: 7)
    monkeypatch.setenv(run_web.UI_ENV, "web")
    assert run_streamlit.main([]) == 7


def test_health_check_asks_the_chosen_ui(monkeypatch):
    asked: list = []
    monkeypatch.setattr(container_healthcheck, "check_streamlit_health", lambda url=None: bool(asked.append(url)))
    monkeypatch.setenv("EARNIE_WEB_UI_PORT", "8600")
    monkeypatch.setenv(run_web.UI_ENV, "web")
    assert container_healthcheck.run_healthcheck() == 1
    monkeypatch.setenv(run_web.UI_ENV, "streamlit")
    assert container_healthcheck.run_healthcheck() == 1
    assert asked == ["http://127.0.0.1:8600/", None]


def test_starter_loads_no_streamlit():
    code = "import sys, scripts.run_web, ui.web.server, ui.streamlit_server\nprint('streamlit' in sys.modules)"
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert proc.stdout.strip() == "False", proc.stderr
