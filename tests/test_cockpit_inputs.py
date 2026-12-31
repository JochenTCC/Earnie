"""Cockpit inputs: file format and „last writer wins“; internal doc cockpit-inputs."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from optimizer import cockpit_inputs_resolve as rule
from optimizer.cockpit_inputs_resolve import Reading
from runtime_store import cockpit_inputs as store

TZ = timezone(timedelta(hours=1))
T0 = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
TICK = timedelta(minutes=15)

READY = store.ev_qid("e_golf", store.KIND_READY_BY)
LIMIT = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
FLOOR = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)
DEADLINE_7 = datetime(2026, 12, 15, 7, 0, tzinfo=TZ)
DEADLINE_630 = datetime(2026, 12, 15, 6, 30, tzinfo=TZ)


@pytest.fixture
def runtime_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / store.FILENAME))
    return tmp_path


def _tick(state, now, **readings):
    keys = {"ready": READY, "limit": LIMIT, "floor": FLOOR}
    return rule.observe(state, {keys[k]: v for k, v in readings.items()}, now)[0]


def _cockpit(state, qid, value, now, expires=DEADLINE_7):
    return store.set_cockpit(state, qid, value, now=now, expires_at=expires)


# --- qualified IDs


def _trip(state, start, end, label="Skiurlaub"):
    return store.add_trip(state, label, start=start, end=end, now=T0)


def test_ev_qid_and_kinds():
    assert READY == "ev.e_golf.get_evcs_ready_by_time"
    assert store.signal_kind(LIMIT) == store.KIND_LIMIT_SOC
    with pytest.raises(ValueError):
        store.signal_kind(store.ABSENT_QID)
    with pytest.raises(ValueError):
        store.signal_kind("ev.e_golf.sens_evcs_soc_act")
    with pytest.raises(ValueError):
        store.ev_qid("e_golf", "sens_evcs_soc_act")


# --- order


def test_cockpit_then_smarthome_change_smarthome_wins():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=5))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) == 60
    state = _tick(state, T0 + TICK, limit=Reading(True, 90))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) is None


def test_smarthome_change_then_cockpit_cockpit_wins():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _tick(state, T0 + TICK, limit=Reading(True, 90))
    state = _cockpit(state, LIMIT, 60, T0 + TICK + timedelta(minutes=1))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + 2 * TICK) == 60
    state = _tick(state, T0 + 2 * TICK, limit=Reading(True, 90))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + 2 * TICK) == 60


def test_same_tick_smarthome_wins():
    """A smarthome change detected in the read after a Cockpit write wins."""
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=10))
    state = _tick(state, T0 + TICK, limit=Reading(True, 70))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) is None


def test_equal_timestamps_smarthome_wins():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _tick(state, T0 + TICK, limit=Reading(True, 70))
    state = _cockpit(state, LIMIT, 60, T0 + TICK)
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) is None


# --- restart


def test_restart_with_unchanged_value_keeps_cockpit(runtime_dir):
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=5))
    store.save_state(state)
    reloaded = store.load_state()
    after = _tick(reloaded, T0 + 4 * TICK, limit=Reading(True, 80))
    assert rule.winning_cockpit_value(after, LIMIT, T0 + 4 * TICK) == 60


def test_restart_with_value_changed_while_down_smarthome_wins(runtime_dir):
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=5))
    store.save_state(state)
    after = _tick(store.load_state(), T0 + 4 * TICK, limit=Reading(True, 90))
    assert rule.winning_cockpit_value(after, LIMIT, T0 + 4 * TICK) is None
    assert after["signals"][LIMIT]["smarthome"]["changed_at"] == (T0 + 4 * TICK).isoformat()


# --- expiry


def test_expiry_applies_up_to_and_not_at_expires_at():
    state = _cockpit(store.empty_state(), LIMIT, 60, T0, expires=T0 + 2 * TICK)
    assert rule.winning_cockpit_value(state, LIMIT, T0 + 2 * TICK - timedelta(seconds=1)) == 60
    assert rule.winning_cockpit_value(state, LIMIT, T0 + 2 * TICK) is None


def test_observe_drops_expired_entry_and_logs():
    state = _cockpit(store.empty_state(), LIMIT, 60, T0, expires=T0 + TICK)
    out, events = rule.observe(state, {}, T0 + TICK)
    assert out["signals"][LIMIT]["cockpit"] is None
    assert events == [f"{LIMIT}: Cockpit-Wert abgelaufen"]


def test_after_expiry_origin_is_smarthome_or_house_profile():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=1), expires=T0 + TICK)
    later = T0 + 2 * TICK
    assert rule.describe(state, LIMIT, later, bound=True).origin == rule.ORIGIN_SMARTHOME
    assert rule.describe(state, LIMIT, later, bound=False).origin == rule.ORIGIN_HOUSE_PROFILE


# --- read failures and first read


def test_failed_read_neither_writes_nor_overwrites():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=1))
    state = _tick(state, T0 + TICK, limit=Reading(True, None))
    assert state["signals"][LIMIT]["smarthome"]["value"] == 80
    assert state["signals"][LIMIT]["smarthome"]["read_at"] == T0.isoformat()
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) == 60
    state = _tick(state, T0 + 2 * TICK, limit=Reading(True, 80))
    assert rule.winning_cockpit_value(state, LIMIT, T0 + 2 * TICK) == 60


def test_first_read_is_no_write_and_earlier_cockpit_keeps_winning():
    state = _cockpit(store.empty_state(), LIMIT, 60, T0)
    state = _tick(state, T0 + TICK, limit=Reading(True, 80))
    assert state["signals"][LIMIT]["smarthome"]["changed_at"] is None
    assert rule.winning_cockpit_value(state, LIMIT, T0 + TICK) == 60


def test_unbound_clears_smarthome_entry():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    state = _tick(state, T0 + TICK, limit=Reading(False))
    assert state["signals"][LIMIT]["smarthome"] is None


# --- normalization


def test_e1_tna_text_across_midnight_is_no_write():
    evening = datetime(2026, 12, 14, 23, 45, tzinfo=TZ)
    after_midnight = datetime(2026, 12, 15, 0, 0, tzinfo=TZ)
    first = rule.normalize_ready_by("Morgen, 06:00", evening)
    second = rule.normalize_ready_by("Heute, 06:00", after_midnight)
    assert first == second
    state = _tick(store.empty_state(), evening, ready=Reading(True, first))
    state = _cockpit(state, READY, DEADLINE_630, evening + timedelta(minutes=5), expires=DEADLINE_630)
    state = _tick(state, after_midnight, ready=Reading(True, second))
    assert rule.winning_cockpit_value(state, READY, after_midnight) == DEADLINE_630


def test_e1_unix_and_text_backup_same_deadline_is_no_write():
    unix = DEADLINE_7.timestamp()
    a = rule.normalize_ready_by(unix, T0)
    b = rule.normalize_ready_by("Morgen, 07:00", T0)
    assert a == b == DEADLINE_7


def test_e1_roll_over_after_passed_deadline_is_no_write():
    state = _tick(store.empty_state(), T0, ready=Reading(True, DEADLINE_7))
    after = datetime(2026, 12, 15, 7, 15, tzinfo=TZ)
    next_deadline = DEADLINE_7 + timedelta(days=1)
    state = _tick(state, after, ready=Reading(True, next_deadline))
    assert state["signals"][READY]["smarthome"]["changed_at"] is None
    assert state["signals"][READY]["smarthome"]["value"] == next_deadline.isoformat()


def test_e1_change_of_a_stale_deadline_is_a_write():
    """A hand change of a passed ready-by time counts as a smarthome write."""
    morning = datetime(2026, 12, 15, 6, 0, tzinfo=TZ)
    state = _tick(store.empty_state(), morning - TICK, ready=Reading(True, morning))
    state = _tick(state, morning + TICK, ready=Reading(True, morning))
    evening = datetime(2026, 12, 15, 18, 0, tzinfo=TZ)
    tomorrow_7 = datetime(2026, 12, 16, 7, 0, tzinfo=TZ)
    state = _cockpit(state, READY, tomorrow_7, evening, expires=tomorrow_7)
    later = evening + timedelta(hours=2)
    state = _tick(state, later - TICK, ready=Reading(True, morning))
    state = _tick(state, later, ready=Reading(True, datetime(2026, 12, 16, 5, 0, tzinfo=TZ)))
    assert state["signals"][READY]["smarthome"]["changed_at"] == later.isoformat()
    assert rule.winning_cockpit_value(state, READY, later) is None


def test_e1_roll_over_a_few_ticks_late_is_no_write():
    """A roll-over a few ticks after the deadline is no smarthome write."""
    morning = datetime(2026, 12, 15, 6, 0, tzinfo=TZ)
    state = _tick(store.empty_state(), morning - TICK, ready=Reading(True, morning))
    state = _cockpit(state, READY, morning + timedelta(minutes=90), morning - TICK,
                     expires=morning + timedelta(minutes=90))
    state = _tick(state, morning + TICK, ready=Reading(True, morning))
    late = morning + 2 * TICK
    state = _tick(state, late, ready=Reading(True, morning + timedelta(days=1)))
    assert state["signals"][READY]["smarthome"]["changed_at"] is None
    assert rule.winning_cockpit_value(state, READY, late) == morning + timedelta(minutes=90)


def test_e1_same_day_change_in_the_grace_hour_is_a_write():
    """A later time on the same day, set just after the deadline, is a smarthome write."""
    morning = datetime(2026, 12, 15, 6, 0, tzinfo=TZ)
    state = _tick(store.empty_state(), morning - TICK, ready=Reading(True, morning))
    cockpit = morning + timedelta(minutes=90)
    state = _cockpit(state, READY, cockpit, morning - TICK, expires=cockpit)
    state = _tick(state, morning + TICK, ready=Reading(True, morning))
    changed = morning + timedelta(minutes=20)
    state = _tick(state, changed, ready=Reading(True, morning.replace(hour=9)))
    assert state["signals"][READY]["smarthome"]["changed_at"] == changed.isoformat()
    assert rule.winning_cockpit_value(state, READY, changed) is None


VIENNA = ZoneInfo("Europe/Vienna")


@pytest.mark.parametrize(
    "old, new, now, roll_over",
    [
        (datetime(2027, 3, 28, 0, 30, tzinfo=VIENNA), datetime(2027, 3, 29, 0, 30, tzinfo=VIENNA),
         datetime(2027, 3, 28, 0, 45, tzinfo=VIENNA), True),
        (datetime(2027, 10, 31, 1, 30, tzinfo=VIENNA), datetime(2027, 10, 31, 23, 30, tzinfo=VIENNA),
         datetime(2027, 10, 31, 1, 45, tzinfo=VIENNA), False),
    ],
)
def test_e1_day_comparison_across_dst(old, new, now, roll_over):
    """Roll-over or hand change is told apart correctly in DST nights."""
    stored = datetime.fromisoformat(old.isoformat())
    state = _tick(store.empty_state(), stored - TICK, ready=Reading(True, stored))
    state = _tick(state, now, ready=Reading(True, new))
    changed = state["signals"][READY]["smarthome"]["changed_at"]
    assert (changed is None) is roll_over


def test_e1_same_instant_in_the_repeated_autumn_hour_is_no_write():
    """An unchanged ready-by time in the repeated autumn hour is no smarthome write."""
    deadline = datetime(2027, 10, 31, 2, 30, tzinfo=VIENNA)
    evening = datetime(2027, 10, 30, 20, 0, tzinfo=VIENNA)
    state = _tick(store.empty_state(), evening, ready=Reading(True, deadline))
    state = _cockpit(state, READY, deadline - timedelta(hours=1), evening + TICK,
                     expires=deadline - timedelta(hours=1))
    later = evening + 2 * TICK
    state = _tick(state, later, ready=Reading(True, deadline))
    assert state["signals"][READY]["smarthome"]["changed_at"] is None
    assert rule.winning_cockpit_value(state, READY, later) is not None


def test_e1_changed_future_deadline_is_a_write():
    state = _tick(store.empty_state(), T0, ready=Reading(True, DEADLINE_7))
    state = _tick(state, T0 + TICK, ready=Reading(True, DEADLINE_630))
    assert state["signals"][READY]["smarthome"]["changed_at"] == (T0 + TICK).isoformat()


def test_e2_rounding_is_no_write():
    assert rule.normalize_percent(79.9999) == 80
    state = _tick(store.empty_state(), T0, limit=Reading(True, rule.normalize_percent(80)))
    state = _tick(state, T0 + TICK, limit=Reading(True, rule.normalize_percent(79.9999)))
    assert state["signals"][LIMIT]["smarthome"]["changed_at"] is None


def test_normalize_handles_unreadable():
    assert rule.normalize_percent(None) is None
    assert rule.normalize_percent("abc") is None
    assert rule.normalize_ready_by(None, T0) is None
    assert rule.normalize_ready_by("kein Datum", T0) is None


# --- overrides and origin


def test_overrides_skip_absence_and_losing_entries():
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80), floor=Reading(True, 0))
    state = _cockpit(state, LIMIT, 60, T0 + timedelta(minutes=1))
    state = _cockpit(state, READY, DEADLINE_630, T0 + timedelta(minutes=1), expires=DEADLINE_630)
    state = _trip(state, T0, T0 + timedelta(days=3))
    assert rule.overrides(state, T0 + TICK) == {LIMIT: 60, READY: DEADLINE_630}


def test_describe_cockpit_origin_carries_times():
    state = _cockpit(store.empty_state(), LIMIT, 60, T0)
    origin = rule.describe(state, LIMIT, T0 + TICK, bound=True)
    assert origin.origin == rule.ORIGIN_COCKPIT
    assert origin.cockpit_value == 60
    assert origin.set_at == T0
    assert origin.expires_at == DEADLINE_7


def test_unbound_input_origin_house_profile():
    origin = rule.describe(store.empty_state(), FLOOR, T0, bound=False)
    assert origin.origin == rule.ORIGIN_HOUSE_PROFILE


def test_absence_is_not_reconciled():
    with pytest.raises(ValueError):
        rule.observe(store.empty_state(), {store.ABSENT_QID: Reading(True, True)}, T0)


# --- absence period


def test_absence_until_active_and_expired():
    until = T0 + timedelta(days=3)
    state = _trip(store.empty_state(), T0, until)
    assert store.absence_until(state, T0 + TICK) == until
    assert store.absence_until(state, until) is None


def test_absence_needs_return_date_in_future():
    with pytest.raises(ValueError, match="nach der Abreise"):
        _trip(store.empty_state(), T0, T0)


def test_planned_trip_is_active_only_between_departure_and_return():
    start, end = T0 + timedelta(days=30), T0 + timedelta(days=37)
    state = _trip(store.empty_state(), start, end)
    assert store.absence_until(state, start - TICK) is None
    assert [t["label"] for t in store.upcoming_trips(state, T0)] == ["Skiurlaub"]
    assert store.absence_until(state, start) == end
    assert store.upcoming_trips(state, start) == []
    assert store.absence_until(state, end) is None


def test_trips_are_sorted_and_must_not_overlap():
    day = timedelta(days=1)
    state = _trip(store.empty_state(), T0 + 20 * day, T0 + 27 * day)
    state = _trip(state, T0 + 13 * day, T0 + 20 * day, "Osterurlaub")
    assert [t["label"] for t in state["trips"]] == ["Osterurlaub", "Skiurlaub"]
    with pytest.raises(ValueError, match="„Skiurlaub“ und „Andere Reise“ überschneiden"):
        _trip(state, T0 + 26 * day, T0 + 30 * day, "Andere Reise")


def test_trip_in_the_past_is_refused():
    with pytest.raises(ValueError, match="Vergangenheit"):
        _trip(store.empty_state(), T0 - TICK, T0 + timedelta(days=1))


def test_return_of_a_trip_can_be_moved_but_not_into_the_past_or_another_trip():
    day = timedelta(days=1)
    state = _trip(store.empty_state(), T0, T0 + 3 * day)
    state = _trip(state, T0 + 10 * day, T0 + 12 * day, "Osterurlaub")
    trip_id = state["trips"][0]["id"]
    moved = store.move_trip_end(state, trip_id, T0 + 5 * day, now=T0 + day)
    assert store.absence_until(moved, T0 + 4 * day) == T0 + 5 * day
    with pytest.raises(ValueError, match="Vergangenheit"):
        store.move_trip_end(state, trip_id, T0 + day, now=T0 + day)
    with pytest.raises(ValueError, match="überschneiden"):
        store.move_trip_end(state, trip_id, T0 + 11 * day, now=T0 + day)
    with pytest.raises(ValueError, match="nicht mehr"):
        store.move_trip_end(state, "weg", T0 + 5 * day, now=T0 + day)


def test_daemon_drops_only_ended_trips():
    day = timedelta(days=1)
    state = _trip(store.empty_state(), T0, T0 + day)
    state = _trip(state, T0 + 10 * day, T0 + 12 * day, "Osterurlaub")
    result, events = rule.observe(state, {}, T0 + day)
    assert [t["label"] for t in result["trips"]] == ["Osterurlaub"]
    assert events == ["Reise „Skiurlaub“ ist zu Ende"]


def test_merge_keeps_trips_the_user_changed_during_the_tick():
    day = timedelta(days=1)
    base = _trip(store.empty_state(), T0, T0 + day)
    result, _ = rule.observe(base, {}, T0 + day)
    added = _trip(base, T0 + 10 * day, T0 + 12 * day, "Osterurlaub")
    assert [t["label"] for t in store.merge_daemon_result(added, base, result)["trips"]] == ["Osterurlaub"]
    extended = store.move_trip_end(base, base["trips"][0]["id"], T0 + 2 * day, now=T0 + TICK)
    assert store.merge_daemon_result(extended, base, result)["trips"] == extended["trips"]
    removed = store.remove_trip(base, base["trips"][0]["id"])
    unchanged, _ = rule.observe(base, {}, T0 + TICK)
    assert store.merge_daemon_result(removed, base, unchanged)["trips"] == []


# --- file


def _version_1_absence() -> dict:
    return {
        "schema_version": 1,
        "signals": {
            LIMIT: {"cockpit": None, "smarthome": None},
            store.ABSENT_QID: {
                "cockpit": {
                    "value": True,
                    "set_at": T0.isoformat(),
                    "expires_at": (T0 + timedelta(days=3)).isoformat(),
                },
                "smarthome": None,
            },
        },
    }


def test_absence_of_version_1_becomes_a_trip(runtime_dir):
    _write(runtime_dir, _version_1_absence())
    state = store.load_state()
    assert state == store.load_state()
    assert set(state["signals"]) == {LIMIT}
    assert store.absence_until(state, T0 + TICK) == T0 + timedelta(days=3)
    store.save_state(state)
    raw = json.loads((runtime_dir / store.FILENAME).read_text(encoding="utf-8"))
    assert raw["schema_version"] == 2 and len(raw["trips"]) == 1
    assert store.load_state() == state


def test_version_1_without_an_absence_has_no_trips(runtime_dir):
    doc = _version_1_absence()
    doc["signals"][store.ABSENT_QID]["cockpit"] = None
    _write(runtime_dir, doc)
    assert store.load_state()["trips"] == []


_TRIP = {"id": "a", "label": "Skiurlaub", "start": T0.isoformat(), "end": (T0 + timedelta(days=2)).isoformat()}


@pytest.mark.parametrize(
    "change",
    [
        {"trips": None},
        {"trips": [{**_TRIP, "label": " "}]},
        {"trips": [{**_TRIP, "end": T0.isoformat()}]},
        {"trips": [{**_TRIP, "start": "2026-12-14T18:00:00"}]},
        {"trips": [{k: v for k, v in _TRIP.items() if k != "end"}]},
        {"trips": [_TRIP, {**_TRIP, "id": "b"}]},
        {"trips": [_TRIP, {**_TRIP, "start": _TRIP["end"], "end": (T0 + timedelta(days=4)).isoformat()}]},
        {"signals": {store.ABSENT_QID: {"cockpit": None, "smarthome": None}}},
    ],
    ids=["no-list", "label", "order", "naive", "no-end", "overlap", "same-id", "absence-signal"],
)
def test_load_errors_of_trips(runtime_dir, change):
    _write(runtime_dir, {**store.empty_state(), **change})
    with pytest.raises(ValueError):
        store.load_state()


def test_round_trip(runtime_dir):
    state = _tick(store.empty_state(), T0, limit=Reading(True, 80), ready=Reading(True, DEADLINE_7))
    state = _cockpit(state, LIMIT, 60, T0)
    store.save_state(state)
    assert store.load_state() == state


def test_missing_file_is_empty(runtime_dir):
    assert store.load_state() == store.empty_state()


def _write(runtime_dir, doc) -> None:
    text = doc if isinstance(doc, str) else json.dumps(doc)
    (runtime_dir / store.FILENAME).write_text(text, encoding="utf-8")


def _valid_doc() -> dict:
    return {
        "schema_version": 1,
        "signals": {
            LIMIT: {
                "cockpit": {"value": 60, "set_at": T0.isoformat(), "expires_at": DEADLINE_7.isoformat()},
                "smarthome": {"value": 80, "read_at": T0.isoformat(), "changed_at": None},
            }
        },
    }


def _broken(mutate):
    doc = _valid_doc()
    mutate(doc)
    return doc


@pytest.mark.parametrize(
    "doc",
    [
        "{not json",
        _broken(lambda d: d.update(schema_version=2)),
        _broken(lambda d: d["signals"].update({"ev.e_golf.sens_evcs_soc_act": {"cockpit": None, "smarthome": None}})),
        _broken(lambda d: d["signals"][LIMIT]["cockpit"].update(set_at="2026-12-14T18:00:00")),
        _broken(lambda d: d["signals"][LIMIT]["cockpit"].pop("expires_at")),
        _broken(lambda d: d["signals"][LIMIT]["cockpit"].update(expires_at=None)),
        _broken(lambda d: d["signals"][LIMIT]["cockpit"].update(value=120)),
        _broken(lambda d: d["signals"][LIMIT]["smarthome"].pop("changed_at")),
        _broken(lambda d: d["signals"].update({store.ABSENT_QID: {"cockpit": None, "smarthome": {"value": True, "read_at": T0.isoformat(), "changed_at": None}}})),
    ],
    ids=["json", "schema", "kind", "naive", "no-expiry", "null-expiry", "range", "changed_at", "absent-smarthome"],
)
def test_load_errors(runtime_dir, doc):
    _write(runtime_dir, doc)
    with pytest.raises(ValueError):
        store.load_state()


def test_reset_file_replaces_broken_file(runtime_dir):
    _write(runtime_dir, "{not json")
    store.reset_file()
    assert store.load_state() == store.empty_state()


def test_merge_keeps_cockpit_write_made_between_read_and_save():
    base = _tick(store.empty_state(), T0, limit=Reading(True, 80))
    result = _tick(base, T0 + TICK, limit=Reading(True, 80))
    fresh = _cockpit(base, LIMIT, 55, T0 + TICK)
    merged = store.merge_daemon_result(fresh, base, result)
    assert merged["signals"][LIMIT]["cockpit"]["value"] == 55
    assert merged["signals"][LIMIT]["smarthome"]["read_at"] == (T0 + TICK).isoformat()


def test_merge_applies_daemon_expiry_when_cockpit_unchanged():
    base = _cockpit(store.empty_state(), LIMIT, 60, T0, expires=T0 + TICK)
    result, _ = rule.observe(base, {}, T0 + TICK)
    merged = store.merge_daemon_result(base, base, result)
    assert merged["signals"][LIMIT]["cockpit"] is None


def test_clear_cockpit():
    state = _cockpit(store.empty_state(), LIMIT, 60, T0)
    assert store.clear_cockpit(state, LIMIT)["signals"][LIMIT]["cockpit"] is None


# --- overlay


def test_overlay_absent_outside_daemon():
    store.set_live_overlay(None)
    assert not store.overlay_installed()
    assert store.cockpit_override(LIMIT) is None


def test_overlay_values():
    try:
        store.set_live_overlay({LIMIT: 60}, absence_until=T0 + TICK)
        assert store.cockpit_override(LIMIT) == 60
        assert store.cockpit_override(FLOOR) is None
        assert store.absence_until_from_file(T0) == T0 + TICK
        assert store.absence_until_from_file(T0 + TICK) is None
    finally:
        store.set_live_overlay(None)
