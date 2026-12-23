"""Regression: „Morgen, 07:00“ pushed before midnight, read by the cycle that plans for 00:00.

Live 2026-12-21 23:59:27: the text was taken as the day after next. That looked like a change in
the smarthome, so the Cockpit's ready-by time (06:30) lost and the charge limit ran on to the
smarthome's 07:00 instead of ending with the departure it was set for.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ehal import loxone_push_source as src
from integrations import cockpit_inputs_live, loxone_client
from optimizer import charging_schedule
from runtime_store import cockpit_inputs as store
from runtime_store import ehal_push_inbox as inbox
from runtime_store.planning_clock import planning_anchor, planning_now
from settings import ehal_marker_resolve

TZ = ZoneInfo("Europe/Vienna")
READY_QID = "ev.e_auto.get_evcs_ready_by_time"
LIMIT_QID = "ev.e_auto.get_evcs_limit_soc"
EV = {"id": "e_auto", "type": "ev", "charging_schedule": {"enabled": True}}


@pytest.fixture
def pushed(tmp_path, monkeypatch):
    """Real push inbox and reader; returns a function that pushes a ready-by text now."""
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    monkeypatch.setattr(src, "resolve_push_binding", lambda _name: None)
    for module in (ehal_marker_resolve, charging_schedule):
        monkeypatch.setattr(module, "marker_get_evcs_ready_by_time", lambda _c: READY_QID)
    for name in ("marker_get_evcs_limit_soc", "marker_get_evcs_soc_min_immediate"):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    inbox.reset_memory_for_tests()

    def _push(text: str) -> None:
        now = datetime.now(timezone.utc)
        inbox.record_push("heartbeat_smarthome", "1", now=now)
        inbox.record_push(READY_QID, text, now=now)

    yield _push
    store.set_live_overlay({}, absence_until=None)
    inbox.reset_memory_for_tests()


def _tomorrow(hour: int, minute: int = 0) -> datetime:
    day = datetime.now(TZ).date() + timedelta(days=1)
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def _deadline_planned_for(tick: datetime) -> datetime | None:
    with planning_anchor(tick):
        return charging_schedule._loxone_ready_deadline(EV, planning_now(TZ))


def test_text_from_before_midnight_keeps_its_day(pushed):
    pushed("Morgen, 07:00")
    assert _deadline_planned_for(_tomorrow(0)) == _tomorrow(7)


def test_passed_alarm_still_moves_on_to_its_next_day(pushed):
    pushed("Heute, 00:00")  # already over: the next one is tomorrow 00:00, the planned tick
    assert _deadline_planned_for(_tomorrow(0)) == _tomorrow(0) + timedelta(days=1)


def test_text_of_the_same_day_is_unchanged(pushed):
    pushed("Morgen, 07:00")
    assert loxone_client.fetch_loxone_ready_by_time(READY_QID) == "Morgen, 07:00"


def test_cockpit_ready_by_and_limit_survive_midnight_and_end_together(pushed):
    departure = _tomorrow(6, 30)
    pushed("Morgen, 07:00")
    cockpit_inputs_live.run_daemon_tick([EV], datetime.now(TZ))
    state = store.load_state()
    for qid, value in ((READY_QID, departure), (LIMIT_QID, 80)):
        state = store.set_cockpit(state, qid, value, now=datetime.now(TZ), expires_at=departure)
    store.save_state(state)

    with planning_anchor(_tomorrow(0)):
        winning = cockpit_inputs_live.run_daemon_tick([EV], planning_now(TZ))
    assert winning == {READY_QID: departure, LIMIT_QID: 80}
    end = store.load_state()["signals"][LIMIT_QID]["cockpit"]["expires_at"]
    assert datetime.fromisoformat(end).timestamp() == departure.timestamp()

    pushed("Morgen, 07:00")  # the next alarm, still ahead at the departure
    with planning_anchor(departure):
        assert cockpit_inputs_live.run_daemon_tick([EV], planning_now(TZ)) == {}
