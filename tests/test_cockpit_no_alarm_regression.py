"""Regression: the Cockpit when the smarthome reports that no alarm is set."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from integrations import cockpit_inputs_live
from optimizer import charging_schedule
from optimizer import cockpit_inputs_resolve as rule
from runtime_store import cockpit_inputs as store
from runtime_store import ehal_push_inbox as inbox
from settings import ehal_marker_resolve
from ui import cockpit_inputs_panel as panel

TZ = ZoneInfo("Europe/Vienna")
TICK = timedelta(minutes=15)
T0 = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
ALARM = datetime(2026, 12, 15, 7, 0, tzinfo=TZ)
PROFILE = datetime(2026, 12, 15, 9, 0, tzinfo=TZ)
EV = {
    "id": "e_golf",
    "type": "ev",
    "charging_schedule": {"enabled": True, "weekday": {"ready_by_hour": 9}},
}
READY = store.ev_qid("e_golf", store.KIND_READY_BY)
LIMIT = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)


@pytest.fixture(autouse=True)
def _house(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_ready_by_time", lambda _c: READY)
    monkeypatch.setattr(charging_schedule, "marker_get_evcs_ready_by_time", lambda _c: READY)
    for name in ("marker_get_evcs_limit_soc", "marker_get_evcs_soc_min_immediate"):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()
    store.set_live_overlay(None)


def _tick(monkeypatch, now: datetime, push: str | None) -> dict:
    if push is not None:
        inbox.record_push(READY, push, now=now)
    read = inbox.read_push_ready_by_time
    monkeypatch.setattr(inbox, "read_push_ready_by_time", lambda eid: read(eid, now=now))
    try:
        cockpit_inputs_live.run_daemon_tick([EV], now)
    finally:
        monkeypatch.setattr(inbox, "read_push_ready_by_time", read)
    return store.load_state()


def _alarm() -> str:
    return str(int(ALARM.timestamp()))


def _shown(state: dict, now: datetime) -> datetime | None:
    return panel.active_input(state, EV, store.KIND_READY_BY, now)[0]


@pytest.mark.parametrize("off", ["", "0", "-"])
def test_cockpit_shows_the_house_profile_time_once_no_alarm_is_set(monkeypatch, off):
    assert _shown(_tick(monkeypatch, T0, _alarm()), T0) == ALARM
    now = T0 + TICK
    state = _tick(monkeypatch, now, off)
    shown, origin = panel.active_input(state, EV, store.KIND_READY_BY, now)
    planned, from_smarthome = charging_schedule.resolve_charging_deadline(EV, now, now)
    assert not from_smarthome
    assert shown == planned == PROFILE
    label = panel.origin_label(origin, now)
    assert "kein Wecker" in label and "Hausprofil" in label


def test_limit_ends_with_the_house_profile_time(monkeypatch):
    state = _tick(monkeypatch, T0, _alarm())
    store.save_state(store.set_cockpit(state, LIMIT, 60, now=T0, expires_at=ALARM))
    state = _tick(monkeypatch, T0 + TICK, "")
    end = store.parse_ts(state["signals"][LIMIT]["cockpit"]["expires_at"], what="expires_at")
    assert end == PROFILE


def test_no_alarm_at_the_first_read(monkeypatch):
    state = _tick(monkeypatch, T0, "")
    assert _shown(state, T0) == PROFILE
    assert _shown(_tick(monkeypatch, T0 + TICK, _alarm()), T0 + TICK) == ALARM


def test_the_first_alarm_after_none_was_set_is_a_smarthome_write(monkeypatch):
    """The first alarm after none was set is a smarthome write and replaces the Cockpit time."""
    state = _tick(monkeypatch, T0, "")
    own = ALARM + timedelta(hours=1)
    set_at = T0 + timedelta(minutes=5)
    store.save_state(store.set_cockpit(state, READY, own, now=set_at, expires_at=own))
    now = T0 + TICK
    state = _tick(monkeypatch, now, _alarm())
    assert rule.winning_cockpit_value(state, READY, now) is None
    assert _shown(state, now) == ALARM


def test_a_failed_read_keeps_the_stored_alarm(monkeypatch):
    state = _tick(monkeypatch, T0, _alarm())
    inbox.reset_memory_for_tests()
    monkeypatch.setattr(inbox, "load_inbox", dict)
    assert _shown(_tick(monkeypatch, T0 + TICK, None), T0 + TICK) == ALARM
    assert state["signals"][READY]["smarthome"]["value"] == ALARM.isoformat()


def test_no_alarm_leaves_a_cockpit_time_in_force_and_the_next_alarm_replaces_it(monkeypatch):
    """No alarm keeps the Cockpit time, as does the same alarm again; a different alarm replaces it."""
    state = _tick(monkeypatch, T0, _alarm())
    own = ALARM - timedelta(minutes=30)
    set_at = T0 + timedelta(minutes=5)
    store.save_state(store.set_cockpit(state, READY, own, now=set_at, expires_at=own))
    state = _tick(monkeypatch, T0 + TICK, "")
    assert rule.winning_cockpit_value(state, READY, T0 + TICK) == own
    state = _tick(monkeypatch, T0 + 2 * TICK, _alarm())
    assert rule.winning_cockpit_value(state, READY, T0 + 2 * TICK) == own
    later = str(int((ALARM + timedelta(hours=1)).timestamp()))
    state = _tick(monkeypatch, T0 + 3 * TICK, "")
    state = _tick(monkeypatch, T0 + 4 * TICK, later)
    now = T0 + 4 * TICK
    assert rule.winning_cockpit_value(state, READY, now) is None
    assert _shown(state, now) == ALARM + timedelta(hours=1)


@pytest.mark.parametrize("off", ["", "0", "-"])
@pytest.mark.parametrize("age", [timedelta(seconds=5), timedelta(minutes=2), timedelta(hours=1)])
def test_an_alarm_switched_off_does_not_come_back_when_the_push_ages(off, age):
    """An alarm switched off does not come back when the push ages."""
    inbox.record_push(READY, _alarm(), now=T0)
    inbox.record_push(READY, off, now=T0 + timedelta(seconds=10))
    now = T0 + timedelta(seconds=10) + age
    assert rule.normalize_ready_by(inbox.read_push_ready_by_time(READY, now=now), now) is None
    assert inbox.push_says_no_alarm(READY)


def test_an_alarm_set_after_a_day_without_one_is_a_smarthome_write(monkeypatch):
    """An alarm set after one was switched off before its deadline is a smarthome write."""
    _tick(monkeypatch, T0, _alarm())
    state = _tick(monkeypatch, T0 + timedelta(hours=1), "")
    morning = ALARM + timedelta(hours=2)
    own = ALARM + timedelta(hours=10)
    store.save_state(store.set_cockpit(state, READY, own, now=morning, expires_at=own))
    now = morning + timedelta(hours=1)
    next_alarm = ALARM + timedelta(hours=23)
    state = _tick(monkeypatch, now, str(int(next_alarm.timestamp())))
    assert rule.winning_cockpit_value(state, READY, now) is None
    assert _shown(state, now) == next_alarm


def test_an_alarm_that_goes_off_at_its_deadline_still_rolls_over(monkeypatch):
    """An alarm output emptied at its deadline, then naming the next day, keeps the Cockpit time."""
    state = _tick(monkeypatch, ALARM - TICK, _alarm())
    own = ALARM + timedelta(hours=6)
    set_at = ALARM - timedelta(minutes=5)
    store.save_state(store.set_cockpit(state, READY, own, now=set_at, expires_at=own))
    _tick(monkeypatch, ALARM, "")
    now = ALARM + TICK
    state = _tick(monkeypatch, now, str(int((ALARM + timedelta(days=1)).timestamp())))
    assert rule.winning_cockpit_value(state, READY, now) == own


@pytest.mark.parametrize(
    ("pause", "is_write"), [(timedelta(hours=1), False), (timedelta(hours=1) + TICK, True)]
)
def test_an_alarm_set_long_after_the_last_one_rang_is_a_smarthome_write(
    monkeypatch, pause, is_write
):
    """After a given pause since the last alarm rang, a new one is a write or a roll-over."""
    _tick(monkeypatch, ALARM - TICK, _alarm())
    state = _tick(monkeypatch, ALARM, "")
    own = ALARM + timedelta(hours=25)
    set_at = ALARM + timedelta(minutes=5)
    store.save_state(store.set_cockpit(state, READY, own, now=set_at, expires_at=own))
    now = ALARM + pause
    next_alarm = ALARM + timedelta(hours=23)
    state = _tick(monkeypatch, now, str(int(next_alarm.timestamp())))
    assert rule.winning_cockpit_value(state, READY, now) == (None if is_write else own)
    assert _shown(state, now) == (next_alarm if is_write else own)


def test_a_stored_entry_without_value_needs_the_no_alarm_mark():
    entry = {"value": None, "read_at": T0.isoformat(), "changed_at": None}
    state = {"schema_version": 1, "signals": {READY: {"cockpit": None, "smarthome": entry}}}
    with pytest.raises(ValueError):
        store.validate_state(state)


def _ha_tick(monkeypatch, now: datetime, push: str | None, *, link: bool = True) -> dict:
    backend = {"EHAL_BACKEND": "ha"}
    monkeypatch.setattr("config.get", lambda key, default=None: backend.get(key, default))
    if link:
        inbox.record_push("ess.house.sens_ess_soc", "50", now=now)
    says_no_alarm = inbox.push_says_no_alarm
    monkeypatch.setattr(inbox, "push_says_no_alarm", lambda eid: says_no_alarm(eid, now=now))
    try:
        return _tick(monkeypatch, now, push)
    finally:
        monkeypatch.setattr(inbox, "push_says_no_alarm", says_no_alarm)


def test_on_home_assistant_an_alarm_without_a_value_leaves_the_cockpit(monkeypatch):
    assert _shown(_ha_tick(monkeypatch, T0, _alarm()), T0) == ALARM
    now = T0 + timedelta(minutes=2)
    assert _shown(_ha_tick(monkeypatch, now, None), now) == ALARM
    now = T0 + TICK
    assert _shown(_ha_tick(monkeypatch, now, None), now) == PROFILE
    now = T0 + 2 * TICK
    assert _shown(_ha_tick(monkeypatch, now, _alarm()), now) == ALARM


def test_on_home_assistant_a_lost_link_keeps_the_stored_alarm(monkeypatch):
    _ha_tick(monkeypatch, T0, _alarm())
    now = T0 + TICK
    assert _shown(_ha_tick(monkeypatch, now, None, link=False), now) == ALARM
