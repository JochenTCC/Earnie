"""Store setpoint of the controller: readings per quarter hour, forecast, recording and replay."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from live_cycle import heat_setpoint
from optimizer import heat_setpoint_profile as profile
from optimizer.live_cycle_scope import live_cycle_scope
from optimizer.thermal_live_store import build_heat_storage_observability
from runtime_store import cycle_recorder, recorder_replay
from runtime_store import heat_setpoint_learner as learner
from runtime_store.planning_clock import planning_anchor, planning_freeze
from tests.test_recorder_replay import _cfg_with_battery, _sample_matrix

VIENNA = ZoneInfo("Europe/Vienna")
WP = "wp"
MONDAY = date(2026, 11, 2)
LOW, HIGH = 33.0, 45.0
EVENING = range(77, 85)  # 19:15 to 21:15
SETPOINT = "get_temperature_heat_storage_setpoint"
TOLERANCE = "get_temperature_heat_storage_tolerance"
MODE = "sens_operating_mode"


def _weekend(day: date) -> str:
    return profile.CLASS_FREE if day.weekday() >= 5 else profile.CLASS_WORKDAY


def _sample(setpoint=LOW, *, tolerance=2.0, mode=0.0, absent=False) -> dict:
    return {
        "setpoint_c": setpoint,
        "tolerance_c": tolerance,
        "operating_mode": mode,
        "absent": absent,
    }


def _observe(sample: dict, now: datetime, path: str) -> dict:
    reading = learner.SetpointSample(read_at=now, **sample)
    return learner.observe(WP, reading, now, _weekend, state_path=path)


def _record(raised=EVENING, *, unknown=(), absent=False, high=HIGH) -> dict:
    values = [None if s in unknown else high if s in raised else LOW for s in range(96)]
    return {"setpoint_c": values, "tolerance_c": 2.0, "absent": absent}


def _days(count: int, start: date = MONDAY, **kwargs) -> dict:
    return {(start + timedelta(days=n)).isoformat(): _record(**kwargs) for n in range(count)}


def _forecast(days: dict, today: date, *, absent=False, class_of=_weekend) -> dict:
    now = datetime(today.year, today.month, today.day, 12, tzinfo=VIENNA)
    return profile.build_forecast(days, now, class_of, absent=absent)


def _raised_slots(forecast: dict, day_class=profile.CLASS_WORKDAY) -> list[int]:
    return [s for s, flag in enumerate(forecast["profiles"][day_class]["raised"]) if flag]


def _feed_day(path: str, day: date, *, raised=EVENING, slots=range(96), **sample) -> dict:
    out = {}
    for slot in slots:
        now = datetime(day.year, day.month, day.day, slot // 4, slot % 4 * 15, tzinfo=VIENNA)
        reading = _sample(HIGH if slot in raised else LOW, **sample)
        out = _observe(reading, now, path)
    return out


@pytest.fixture
def path(tmp_path) -> str:
    return str(tmp_path / "heat_setpoint_learner.json")


# --- forecast


def test_forecast_needs_three_days_of_the_class():
    two = _forecast(_days(2), MONDAY + timedelta(days=2))
    assert two["status"] == profile.STATUS_LEARNING
    assert two["profiles"][profile.CLASS_WORKDAY]["raised"] is None
    three = _forecast(_days(3), MONDAY + timedelta(days=3))
    assert three["status"] == profile.STATUS_ACTIVE
    assert _raised_slots(three) == list(EVENING)
    assert three["profiles"][profile.CLASS_FREE]["raised"] is None
    assert (three["base_c"], three["tolerance_c"]) == (LOW, 2.0)


def test_today_is_not_part_of_the_forecast():
    assert _forecast(_days(3), MONDAY + timedelta(days=2))["status"] == profile.STATUS_LEARNING


def test_day_classes_are_kept_apart():
    days = _days(14)
    for key in days:
        if date.fromisoformat(key).weekday() >= 5:
            days[key] = _record(range(30, 41))
    forecast = _forecast(days, MONDAY + timedelta(days=14))
    assert _raised_slots(forecast) == list(EVENING)
    assert _raised_slots(forecast, profile.CLASS_FREE) == list(range(30, 41))
    friday = _forecast(days, date(2026, 11, 13))
    assert list(friday["day_classes"].values()) == ["workday", "free", "free"]


def test_unknown_slots_do_not_count_as_low():
    days = _days(4)
    for key in list(days)[:3]:
        days[key] = _record(unknown=(78, 79))
    assert _raised_slots(_forecast(days, MONDAY + timedelta(days=4))) == list(EVENING)
    never = _forecast(_days(3, unknown=(78,)), MONDAY + timedelta(days=3))
    assert never["profiles"][profile.CLASS_WORKDAY]["raised"][78] is None


def test_raised_means_more_than_two_tolerances_above_the_base():
    at_limit = _forecast(_days(3, high=LOW + 4.0), MONDAY + timedelta(days=3))
    above = _forecast(_days(3, high=LOW + 4.1), MONDAY + timedelta(days=3))
    assert _raised_slots(at_limit) == []
    assert _raised_slots(above) == list(EVENING)


def test_level_is_the_highest_of_the_last_five_raised_values():
    highs = [60.0, 60.0, 41.0, 42.0, 43.0, 44.0, 45.0]
    days = {(MONDAY + timedelta(days=n)).isoformat(): _record(high=h) for n, h in enumerate(highs)}
    forecast = _forecast(days, MONDAY + timedelta(days=7), class_of=lambda _d: "workday")
    level = forecast["profiles"][profile.CLASS_WORKDAY]["level_c"]
    assert (level[80], level[10]) == (45.0, None)


def test_day_with_too_few_known_slots_is_left_out():
    days = {**_days(3), **_days(1, MONDAY + timedelta(days=3), unknown=range(49))}
    assert _forecast(days, MONDAY + timedelta(days=4))["profiles"]["workday"]["days"] == 3


def test_absent_days_do_not_enter_and_the_forecast_is_not_active_while_absent():
    days = {**_days(3), **_days(2, MONDAY + timedelta(days=3), raised=(), absent=True)}
    today = MONDAY + timedelta(days=5)
    assert _forecast(days, today)["profiles"]["workday"]["days"] == 3
    assert _forecast(days, today, absent=True)["status"] == profile.STATUS_ABSENT


def test_self_check_rejects_a_forecast_that_is_worse_than_holding():
    days = {**_days(3, raised=range(70, 80)), **_days(2, MONDAY + timedelta(days=3), raised=())}
    forecast = _forecast(days, MONDAY + timedelta(days=7))
    assert forecast["check"]["wrong"] == 20
    assert forecast["check"]["hold_wrong"] == 0.0
    assert forecast["status"] == profile.STATUS_NOT_BETTER


def test_self_check_uses_only_earlier_days_and_the_last_seven():
    days = _days(12)
    check = _forecast(days, MONDAY + timedelta(days=12))["check"]
    assert (check["days"], check["slots"], check["wrong"]) == (5, 5 * 96, 0)
    expected = 5 * 2 * 8 * 88 / 95
    assert check["hold_wrong"] == pytest.approx(expected, abs=0.06)


# --- readings


def test_restart_keeps_what_was_learned(path):
    for offset in range(3):
        _feed_day(path, MONDAY + timedelta(days=offset))
    before = _feed_day(path, MONDAY + timedelta(days=3), slots=range(20))
    learner._STATE._entries.clear()
    after = _feed_day(path, MONDAY + timedelta(days=3), slots=range(20, 21))
    assert before["status"] == after["status"] == profile.STATUS_ACTIVE
    assert after["profiles"] == before["profiles"]
    assert sum(v is not None for v in learner.load_state(path)["by_consumer"][WP]["days"]["2026-11-05"]["setpoint_c"]) == 21


@pytest.mark.parametrize(
    "sample",
    [
        _sample(None),
        _sample(tolerance=None),
        _sample(mode=None),
        _sample(mode=2.0),
        _sample(absent=None),
        _sample(float("nan")),
    ],
    ids=["setpoint", "tolerance", "mode", "hot_water", "absence_unreadable", "nan"],
)
def test_reading_without_a_usable_value_is_unknown(path, sample):
    _observe(sample, datetime(2026, 11, 2, 8, tzinfo=VIENNA), path)
    assert learner.load_state(path)["by_consumer"][WP]["days"]["2026-11-02"]["setpoint_c"] == [None] * 96


def test_first_known_reading_of_a_slot_stays(path):
    for minute, value in ((0, None), (5, 45.0), (10, 33.0)):
        now = datetime(2026, 11, 2, 8, minute, tzinfo=VIENNA)
        _observe(_sample(value), now, path)
    assert learner.load_state(path)["by_consumer"][WP]["days"]["2026-11-02"]["setpoint_c"][32] == 45.0


def test_negative_tolerance_is_an_error(path):
    with pytest.raises(ValueError, match="negative"):
        _observe(_sample(tolerance=-1.0), datetime(2026, 11, 2, 8, tzinfo=VIENNA), path)


def test_an_absent_hour_leaves_out_the_whole_day(path):
    for offset in range(3):
        _feed_day(path, MONDAY + timedelta(days=offset))
    during = _feed_day(path, MONDAY + timedelta(days=3), slots=range(4), absent=True)
    assert during["status"] == profile.STATUS_ABSENT
    back = _feed_day(path, MONDAY + timedelta(days=3), slots=range(4, 96), raised=())
    assert back["status"] == profile.STATUS_ACTIVE
    assert _feed_day(path, MONDAY + timedelta(days=4), slots=range(1))["profiles"]["workday"]["days"] == 3


@pytest.mark.parametrize(
    ("day", "slots_read", "unknown"),
    [(date(2026, 10, 25), 100, range(8, 12)), (date(2027, 3, 28), 92, range(8, 12))],
    ids=["autumn", "spring"],
)
def test_clock_change_leaves_the_hour_unknown(path, day, slots_read, unknown):
    start = datetime(day.year, day.month, day.day, tzinfo=VIENNA).astimezone(timezone.utc)
    for step in range(slots_read):
        now = (start + timedelta(minutes=15 * step)).astimezone(VIENNA)
        assert now.date() == day
        _observe(_sample(30.0 + now.hour), now, path)
    values = learner.load_state(path)["by_consumer"][WP]["days"][day.isoformat()]["setpoint_c"]
    assert [s for s, v in enumerate(values) if v is None] == list(unknown)
    assert (values[0], values[12], values[95]) == (30.0, 33.0, 53.0)


def test_moment_without_time_zone_is_an_error():
    with pytest.raises(ValueError, match="time zone"):
        profile.slot_index(datetime(2026, 11, 2, 8))


def test_days_older_than_four_weeks_are_dropped(path):
    _feed_day(path, MONDAY, slots=range(1))
    _feed_day(path, MONDAY + timedelta(days=28), slots=range(1))
    assert len(learner.load_state(path)["by_consumer"][WP]["days"]) == 2
    _feed_day(path, MONDAY + timedelta(days=29), slots=range(1))
    assert list(learner.load_state(path)["by_consumer"][WP]["days"]) == ["2026-11-30", "2026-12-01"]


def test_unreadable_state_starts_over_with_a_warning(path, caplog):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{broken")
    with caplog.at_level("WARNING"):
        assert _feed_day(path, MONDAY, slots=range(1))["status"] == profile.STATUS_LEARNING
    assert "starting over" in caplog.text


def test_a_change_of_status_is_logged_once(path, caplog):
    with caplog.at_level("INFO", logger=learner.__name__):
        for offset in range(4):
            _feed_day(path, MONDAY + timedelta(days=offset))
    assert [r.getMessage().split(" (")[0] for r in caplog.records] == [
        "heat_setpoint_learner: wp None -> learning",
        "heat_setpoint_learner: wp learning -> active",
    ]


# --- Live cycle, recorder, replay, display


def _consumer(**bindings: str) -> dict:
    return {
        "id": WP,
        "type": "thermal_annual",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "nominal_power_kw": 3.0,
        "ehal_bindings": bindings,
        "thermal": {
            "living_area_m2": 0.0,
            "heat_storage": {
                "volume_liters": 500.0,
                "heat_loss_kw_per_k": 0.02,
                "setpoint_c": 45.0,
                "tolerance_c": 5.0,
            },
        },
    }


ALL_SIGNALS = {SETPOINT: "Soll", TOLERANCE: "Tol", MODE: "Mode"}
PRESENT = {"effective": False, "cockpit_error": None, "ehal_state": "off"}


def _house(consumer: dict, **fields) -> dict:
    return {"land": "AT", "region": "8", "consumers": [consumer], **fields}


def _hub(values: dict):
    return patch("integrations.loxone_client.fetch_loxone_generic_value", side_effect=values.get)


def _seed_live_state(days: dict) -> None:
    path = learner.heat_setpoint_learner_state_file()
    learner._write_state(path, {"by_consumer": {WP: {"days": days, "status": None}}})


def _observed(house: dict, values: dict, now: datetime, absent_status=PRESENT) -> dict:
    clock = patch.object(heat_setpoint, "datetime", wraps=datetime)
    with live_cycle_scope(), planning_freeze(now), _hub(values), clock as fake:
        fake.now.side_effect = now.astimezone
        heat_setpoint.observe_cycle(house, absent_status)
        return learner.cycle_forecasts()


@pytest.fixture
def env(tmp_path, monkeypatch):
    _cfg_with_battery(tmp_path, monkeypatch)


def test_live_cycle_books_the_reading_in_the_local_slot(env):
    now = datetime(2026, 11, 2, 18, 15, tzinfo=timezone.utc)
    forecasts = _observed(_house(_consumer(**ALL_SIGNALS)), {"Soll": 45.0, "Tol": 2.0, "Mode": 1.0}, now)
    assert forecasts[WP]["status"] == profile.STATUS_LEARNING
    values = learner.load_state()["by_consumer"][WP]["days"]["2026-11-02"]["setpoint_c"]
    assert {s: v for s, v in enumerate(values) if v is not None} == {77: 45.0}


@pytest.mark.parametrize("missing", [SETPOINT, TOLERANCE, MODE])
def test_store_without_a_signal_learns_nothing_and_says_which(env, missing):
    bindings = {kind: io for kind, io in ALL_SIGNALS.items() if kind != missing}
    values = {"Soll": 45.0, "Tol": 2.0, "Mode": 1.0}
    forecasts = _observed(_house(_consumer(**bindings)), values, datetime(2026, 11, 2, tzinfo=VIENNA))
    assert forecasts == {WP: {"status": "unsupported", "missing": missing}}
    assert learner.load_state() == {"by_consumer": {}}


def test_a_failure_is_shown_and_does_not_stop_the_cycle(env, caplog):
    with caplog.at_level("WARNING"):
        forecasts = _observed(
            _house(_consumer(**ALL_SIGNALS)),
            {"Soll": 45.0, "Tol": -2.0, "Mode": 1.0},
            datetime(2026, 11, 2, tzinfo=VIENNA),
        )
    assert forecasts[WP]["status"] == "error"
    assert "negative" in caplog.text


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (PRESENT, False),
        ({**PRESENT, "effective": True, "cockpit_error": "broken"}, True),
        ({**PRESENT, "ehal_state": "unreadable"}, None),
        ({**PRESENT, "cockpit_error": "broken"}, None),
        ({**PRESENT, "ehal_state": "unbound"}, False),
    ],
)
def test_absence_is_unknown_when_it_cannot_be_read(status, expected):
    assert heat_setpoint._absent(status) is expected


def test_holidays_need_the_region():
    christmas = date(2026, 12, 25)
    assert heat_setpoint.day_class_of({"land": "AT", "region": "8"})(christmas) == profile.CLASS_FREE
    assert heat_setpoint.day_class_of({"land": "AT"})(christmas) == profile.CLASS_WORKDAY
    assert heat_setpoint.day_class_of({"land": "AT"})(date(2026, 12, 27)) == profile.CLASS_FREE


def _record_cycle(now: datetime) -> dict:
    matrix = _sample_matrix(4, base=now.replace(tzinfo=None))
    slots = [row["slot_datetime"].isoformat() for row in matrix]
    token = cycle_recorder.begin_cycle(
        optimization_matrix=matrix,
        planning_window={
            "start": now.isoformat(),
            "end": (now + timedelta(hours=24)).isoformat(),
            "horizon_hours": 24,
            "sunrise_anchor": slots[-1],
            "slot_datetimes": slots,
        },
        soc_percent=55.0,
        soc_percent_by_ess={"home": 55.0},
        targets={},
        timestamp=now,
    )
    assert cycle_recorder.finish_cycle(token, mode=0, target_power_kw=0.0)
    segment = max(cycle_recorder.list_segment_paths(), key=lambda p: p.stat().st_mtime)
    return cycle_recorder.read_segment_cycles(segment)[-1]


class _Stop(Exception):
    pass


def _forecasts_in_replay(entry: dict, monkeypatch) -> dict:
    seen: dict = {}

    def probe(_entry, _config):
        seen.update(learner.cycle_forecasts())
        raise _Stop

    monkeypatch.setattr(recorder_replay, "_prepare_replay_inputs", probe)
    with pytest.raises(_Stop):
        recorder_replay.replay_recorded_cycle(entry, recorder_root=cycle_recorder.recorder_dir())
    return seen


def test_recorded_forecast_is_shown_and_replays_unchanged(env, monkeypatch):
    today = datetime.now(VIENNA).date()
    now = datetime(today.year, today.month, today.day, 12, tzinfo=VIENNA)
    _seed_live_state(_days(21, today - timedelta(days=21)))
    consumer = _consumer(**ALL_SIGNALS)
    house = _house(consumer)
    with live_cycle_scope(), planning_freeze(now), _hub({"Soll": LOW, "Tol": 2.0, "Mode": 1.0}):
        heat_setpoint.observe_cycle(house, PRESENT)
        live = learner.cycle_forecasts()
        item = build_heat_storage_observability(
            consumer, house_profile=house, ambient_forecast_c=[10.0] * 4, solar_forecast_kw=[0.0] * 4
        )
        entry = json.loads(json.dumps(_record_cycle(now)))
    shown = item["setpoint_forecast"]
    assert shown["status"] == profile.STATUS_ACTIVE
    assert shown["raised_today"] == [{"from": "19:15", "to": "21:15", "level_c": HIGH}]
    assert shown["check"]["wrong"] == 0

    _seed_live_state({})
    assert _forecasts_in_replay(entry, monkeypatch) == live
    assert live[WP]["status"] == profile.STATUS_ACTIVE


def test_an_older_recording_replays_without_a_forecast_and_says_so(env, monkeypatch, caplog):
    entry = _record_cycle(datetime.now(VIENNA).replace(microsecond=0))
    assert entry["start_state"].pop("heat_setpoint_forecasts") == {}
    with caplog.at_level("INFO"):
        assert _forecasts_in_replay(entry, monkeypatch) == {}
    assert "recorded without setpoint forecasts" in caplog.text


def test_forecasts_are_set_once_per_cycle():
    with live_cycle_scope():
        learner.publish_cycle_forecasts({})
        with pytest.raises(RuntimeError, match="already set"):
            learner.publish_cycle_forecasts({WP: {}})


def test_window_until_midnight_is_closed():
    day = {"raised": [False] * 92 + [True] * 4, "level_c": [None] * 92 + [44.0] * 4}
    assert profile.raised_windows(day) == [{"from": "23:00", "to": "24:00", "level_c": 44.0}]


# --- regressions


def _early_cycle(monkeypatch, house: dict, tick: datetime, setpoint: float, *, lead_sec=45) -> dict:
    read_at = tick - timedelta(seconds=lead_sec)

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return read_at.astimezone(tz)

    monkeypatch.setattr("runtime_store.planning_clock.datetime", _Clock)
    monkeypatch.setattr(heat_setpoint, "datetime", _Clock)
    with live_cycle_scope(), planning_anchor(tick), _hub({"Soll": setpoint, "Tol": 2.0, "Mode": 1.0}):
        heat_setpoint.observe_cycle(house, PRESENT)
        return learner.cycle_forecasts()[WP]


def test_early_started_cycle_books_the_quarter_hour_it_was_read_in(env, monkeypatch):
    house = _house(_consumer(**ALL_SIGNALS))
    start = datetime(2026, 11, 2, tzinfo=VIENNA)
    for step in range(1, 97):
        tick = start + timedelta(minutes=15 * step)
        read_at = tick - timedelta(seconds=45)
        forecast = _early_cycle(monkeypatch, house, tick, HIGH if 19 <= read_at.hour < 21 else LOW)
    days = learner.load_state()["by_consumer"][WP]["days"]
    assert list(days) == ["2026-11-02"]
    assert None not in days["2026-11-02"]["setpoint_c"]
    assert profile.counted_day(MONDAY, days["2026-11-02"]).raised == [76 <= s < 84 for s in range(96)]
    assert next(iter(forecast["day_classes"])) == "2026-11-03"
    assert forecast["profiles"][profile.CLASS_WORKDAY]["days"] == 1


def test_status_says_learning_while_the_class_of_today_is_unknown():
    days = _days(5)
    saturday, monday = MONDAY + timedelta(days=5), MONDAY + timedelta(days=7)
    assert _forecast(days, saturday)["status"] == profile.STATUS_LEARNING
    assert _forecast(days, monday)["status"] == profile.STATUS_ACTIVE
