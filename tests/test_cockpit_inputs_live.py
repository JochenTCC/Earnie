"""Cockpit inputs in the daemon and the resolvers (Cockpit P3): overlay, tick, absence."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from integrations import cockpit_inputs_live, ehal_live
from optimizer import charging_schedule
from runtime_store import cockpit_inputs as store
from settings import ehal_marker_resolve

TZ = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
DEADLINE_7 = datetime(2026, 12, 15, 7, 0, tzinfo=TZ)
DEADLINE_630 = datetime(2026, 12, 15, 6, 30, tzinfo=TZ)

EV = {"id": "e_golf", "type": "ev", "charging_schedule": {"enabled": True, "target_soc_percent": 90}}
READY = store.ev_qid("e_golf", store.KIND_READY_BY)
LIMIT = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
FLOOR = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)


@pytest.fixture
def runtime_file(tmp_path, monkeypatch):
    path = tmp_path / store.FILENAME
    monkeypatch.setattr(store, "_path", lambda: str(path))
    return path


@pytest.fixture
def smarthome(monkeypatch):
    """A bound EV: ready-by, limit and charge-now floor read from a dict."""
    values = {"ready": DEADLINE_7.timestamp(), "limit": 80.0, "floor": 0.0}
    markers = {
        "marker_get_evcs_ready_by_time": "ready",
        "marker_get_evcs_limit_soc": "limit",
        "marker_get_evcs_soc_min_immediate": "floor",
    }
    for name, io in markers.items():
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c, io=io: io)
    monkeypatch.setattr(charging_schedule, "marker_get_evcs_ready_by_time", lambda _c: "ready")
    monkeypatch.setattr(ehal_live, "fetch_ready_by_time", lambda io: values[io])
    monkeypatch.setattr(ehal_live, "read_generic_value", lambda io: values[io])
    return values


# --- resolvers with the overlay --------------------------------------------------------------


def test_limit_soc_override_wins_over_marker(smarthome):
    assert ehal_marker_resolve.resolve_get_evcs_limit_soc(EV) == 80.0
    store.set_live_overlay({LIMIT: 60})
    assert ehal_marker_resolve.resolve_get_evcs_limit_soc(EV) == 60.0


def test_limit_soc_override_also_without_binding(monkeypatch):
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "")
    assert ehal_marker_resolve.resolve_get_evcs_limit_soc(EV) == 90.0  # house profile
    store.set_live_overlay({LIMIT: 70})
    assert ehal_marker_resolve.resolve_get_evcs_limit_soc(EV) == 70.0


def test_floor_override_on_off_and_clamped(smarthome):
    assert ehal_marker_resolve.resolve_get_evcs_soc_min_immediate(EV) is None
    store.set_live_overlay({FLOOR: 50})
    assert ehal_marker_resolve.resolve_get_evcs_soc_min_immediate(EV) == 50.0
    store.set_live_overlay({FLOOR: 95})
    assert ehal_marker_resolve.resolve_get_evcs_soc_min_immediate(EV) == 80.0  # limit
    smarthome["floor"] = 40.0
    store.set_live_overlay({FLOOR: 0})
    assert ehal_marker_resolve.resolve_get_evcs_soc_min_immediate(EV) is None


def test_ready_by_override_reaches_the_deadline(smarthome):
    horizon = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
    assert charging_schedule.resolve_charging_deadline(EV, horizon, horizon) == (DEADLINE_7, True)
    store.set_live_overlay({READY: DEADLINE_630})
    assert charging_schedule.resolve_charging_deadline(EV, horizon, horizon) == (DEADLINE_630, True)


def test_override_ignores_non_ev_consumers():
    store.set_live_overlay({LIMIT: 60})
    assert store.ev_override({"id": "e_golf", "type": "generic"}, store.KIND_LIMIT_SOC) is None


# --- daemon tick ------------------------------------------------------------------------------


def test_tick_stores_readings_and_installs_overlay(runtime_file, smarthome):
    winning = cockpit_inputs_live.run_daemon_tick([EV], T0)
    assert winning == {}
    assert store.overlay_installed()
    saved = json.loads(runtime_file.read_text(encoding="utf-8"))
    assert saved["signals"][LIMIT]["smarthome"]["value"] == 80
    assert saved["signals"][READY]["smarthome"]["value"] == DEADLINE_7.isoformat()


def test_tick_with_broken_file_plans_without_cockpit_values(runtime_file, smarthome, caplog):
    runtime_file.write_text("{kaputt", encoding="utf-8")
    store.set_live_overlay({LIMIT: 60})
    with caplog.at_level(logging.ERROR, logger="main"):
        assert cockpit_inputs_live.run_daemon_tick([EV], T0) == {}
    assert "Cockpit-Eingaben nicht lesbar" in caplog.text
    assert store.overlay_installed() and store.cockpit_override(LIMIT) is None
    assert runtime_file.read_text(encoding="utf-8") == "{kaputt"  # left for the Cockpit


def test_tick_read_error_is_a_failed_read(runtime_file, smarthome, monkeypatch, caplog):
    cockpit_inputs_live.run_daemon_tick([EV], T0)

    def _boom(io):
        raise RuntimeError("Miniserver weg")

    monkeypatch.setattr(ehal_live, "read_generic_value", _boom)
    with caplog.at_level(logging.WARNING, logger="main"):
        cockpit_inputs_live.run_daemon_tick([EV], T0 + timedelta(minutes=15))
    saved = store.load_state()
    assert saved["signals"][LIMIT]["smarthome"]["read_at"] == T0.isoformat()
    assert "nicht lesbar" in caplog.text


def test_cockpit_write_between_two_ticks_changes_the_planned_deadline(runtime_file, smarthome):
    """Integration: tick → Cockpit „Fertig um 6:30“ → tick → the deadline the planner uses."""
    horizon = T0 + timedelta(minutes=15)
    cockpit_inputs_live.run_daemon_tick([EV], T0)
    assert charging_schedule.resolve_charging_deadline(EV, horizon, horizon)[0] == DEADLINE_7

    state = store.set_cockpit(
        store.load_state(), READY, DEADLINE_630, now=T0 + timedelta(minutes=5), expires_at=DEADLINE_630
    )
    store.save_state(state)

    cockpit_inputs_live.run_daemon_tick([EV], horizon)
    assert charging_schedule.resolve_charging_deadline(EV, horizon, horizon)[0] == DEADLINE_630

    # The smarthome alarm is moved later: the smarthome wrote last, it wins again.
    smarthome["ready"] = (DEADLINE_7 + timedelta(minutes=30)).timestamp()
    cockpit_inputs_live.run_daemon_tick([EV], horizon + timedelta(minutes=15))
    assert charging_schedule.resolve_charging_deadline(EV, horizon, horizon)[0] == (
        DEADLINE_7 + timedelta(minutes=30)
    )


def test_exception_expires_at_its_deadline(runtime_file, smarthome):
    state = store.set_cockpit(store.empty_state(), LIMIT, 60, now=T0, expires_at=T0 + timedelta(hours=1))
    store.save_state(state)
    assert cockpit_inputs_live.run_daemon_tick([EV], T0 + timedelta(minutes=15)) == {LIMIT: 60}
    assert cockpit_inputs_live.run_daemon_tick([EV], T0 + timedelta(hours=1)) == {}
    assert store.load_state()["signals"][LIMIT]["cockpit"] is None


# --- absence ---------------------------------------------------------------------------------


@pytest.fixture
def ehal_absent(monkeypatch):
    from optimizer import absent_mode

    state = {"value": None, "bound": False}
    monkeypatch.setattr(absent_mode, "read_ehal_absent_mode", lambda _doc=None: (state["value"], state["bound"]))
    return state


def _now_local():
    return datetime.now().astimezone()


def test_absence_from_cockpit_period(runtime_file, ehal_absent):
    from optimizer.absent_mode import resolve_absent_status

    assert resolve_absent_status()["effective"] is False
    until = _now_local() + timedelta(days=3)
    store.save_state(
        store.set_cockpit(store.empty_state(), store.ABSENT_QID, True, now=_now_local(), expires_at=until)
    )
    status = resolve_absent_status()
    assert status["effective"] is True
    assert status["source"] == "Cockpit"
    assert status["cockpit_until"] == until


def test_cockpit_cannot_cancel_smarthome_absence(runtime_file, ehal_absent):
    from optimizer.absent_mode import resolve_absent_status

    ehal_absent.update(value=True, bound=True)
    status = resolve_absent_status()
    assert status["effective"] is True
    assert status["source"] == "Smarthome"


def test_absence_period_ends_at_return_date(runtime_file, ehal_absent):
    from optimizer.absent_mode import resolve_absent_status

    now = _now_local()
    state = store.set_cockpit(
        store.empty_state(), store.ABSENT_QID, True, now=now - timedelta(days=2),
        expires_at=now - timedelta(minutes=1),
    )
    store.save_state(state)
    assert resolve_absent_status()["effective"] is False


def test_broken_file_is_reported_outside_the_daemon(runtime_file, ehal_absent):
    from optimizer.absent_mode import resolve_absent_status

    runtime_file.write_text("[]", encoding="utf-8")
    status = resolve_absent_status()
    assert status["effective"] is False
    assert "cockpit_inputs.json" in status["cockpit_error"]


def test_daemon_overlay_answers_absence(runtime_file, ehal_absent):
    from optimizer.absent_mode import resolve_absent_status

    runtime_file.write_text("[]", encoding="utf-8")  # broken, but the overlay was installed
    store.set_live_overlay({}, absence_until=_now_local() + timedelta(hours=2))
    status = resolve_absent_status()
    assert status["effective"] is True and status["cockpit_error"] is None


@pytest.mark.parametrize("floor, limit", [(-1.0, 80.0), (0.0, 120.0), (0.0, -5.0)])
def test_tick_with_out_of_range_smarthome_value_keeps_cockpit_values(
    runtime_file, smarthome, caplog, floor, limit
):
    """Review bug: one smarthome value outside 0–100 made the save fail and dropped every
    Cockpit exception and the absence. E3 ≤ 0 means off; other values out of range are a
    failed read."""
    state = store.set_cockpit(store.empty_state(), LIMIT, 60, now=T0, expires_at=T0 + timedelta(hours=1))
    state = store.set_cockpit(state, store.ABSENT_QID, True, now=T0, expires_at=T0 + timedelta(days=3))
    store.save_state(state)
    smarthome["floor"], smarthome["limit"] = floor, limit
    with caplog.at_level(logging.WARNING, logger="main"):
        winning = cockpit_inputs_live.run_daemon_tick([EV], T0 + timedelta(minutes=15))
    assert winning == {LIMIT: 60}
    assert store.overlay_absence_until() == T0 + timedelta(days=3)
    saved = store.load_state()
    assert saved["signals"][FLOOR]["smarthome"]["value"] == 0
    if not 0 <= limit <= 100:
        assert saved["signals"][LIMIT]["smarthome"] is None
        assert "außerhalb 0–100" in caplog.text


def test_dst_switch_is_no_smarthome_write(runtime_file, smarthome, monkeypatch):
    """Review risk: the daemon passed a fixed-offset ``now``; a text ready-by time read
    before and after the switch to summer time parsed to two instants and counted as a
    smarthome write, which dropped an evening Cockpit exception."""
    import config

    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    smarthome["ready"] = "Morgen, 06:00"
    cockpit_inputs_live.run_daemon_tick([EV], datetime(2027, 3, 27, 22, 0, tzinfo=TZ))
    smarthome["ready"] = "Heute, 06:00"
    summer = timezone(timedelta(hours=2))
    cockpit_inputs_live.run_daemon_tick([EV], datetime(2027, 3, 28, 4, 0, tzinfo=summer))
    entry = store.load_state()["signals"][READY]["smarthome"]
    assert entry["changed_at"] is None
    assert datetime.fromisoformat(entry["value"]) == datetime(2027, 3, 28, 6, 0, tzinfo=summer)
