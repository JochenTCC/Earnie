"""Payload rules and freshness of signals that arrive over MQTT."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import config
from integrations import mqtt_contract as contract
from runtime_store import ehal_push_inbox as inbox

GRID = "grid.meter.sens_grid_power_active"
SOC = "ess.house.sens_ess_soc"
PLUG = "evcs.garage.sens_evcs_connected"
READY = "ev.car.get_evcs_ready_by_time"
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    inbox.reset_memory_for_tests()
    active = {"name": "mqtt"}
    real_get = config.get
    monkeypatch.setattr(
        config,
        "get",
        lambda key, *a, **kw: active["name"] if key == "EHAL_BACKEND" else real_get(key, *a, **kw),
    )
    yield active
    inbox.reset_memory_for_tests()


def _receive(ehal_id: str, text: str, *, at: datetime = NOW) -> None:
    value, _accepted = contract.parse_signal(ehal_id, text)
    inbox.record_parsed_push(ehal_id, text, value, "mqtt", now=at)


@pytest.mark.parametrize(
    ("text", "value"),
    [("-1250.0", -1250.0), ("+5", 5.0), (".5", 0.5), ("1e3", 1000.0), ("0", 0.0), ("48", 48.0)],
)
def test_plain_numbers_are_values(text, value):
    assert contract.parse_signal(GRID, text) == (value, True)


@pytest.mark.parametrize(
    "text",
    ["", "3.2 kW", "3200W", "3,2", "nan", "inf", "unknown", "ON", "0x10", "1_000", "1 2", "9" * 33, "1e999"],
)
def test_everything_else_is_no_value(text):
    assert contract.parse_signal(GRID, text) == (None, False)


def test_digital_signals_take_only_0_and_1():
    assert contract.parse_signal(PLUG, "1") == (1.0, True)
    assert contract.parse_signal(PLUG, "0") == (0.0, True)
    for text in ("2", "0.5", "true", "on", ""):
        assert contract.parse_signal(PLUG, text) == (None, False)


def test_ready_by_time_takes_a_number_a_time_text_or_no_alarm():
    assert contract.parse_signal(READY, "1801389600") == (1801389600.0, True)
    for text in ("Morgen, 07:00", "", "-"):
        assert contract.parse_signal(READY, text) == (None, True)
    assert contract.parse_signal(READY, "unknown") == (None, False)


@pytest.mark.parametrize(
    ("topic", "ehal_id"),
    [
        ("earnie/telemetry/ess.house.sens_ess_soc", SOC),
        ("earnie/telemetry/ess/house/sens_ess_soc", SOC),
        ("earnie/telemetry/heartbeat_smarthome", "heartbeat_smarthome"),
        ("earnie/set/ess.house.set_ess_mode", None),
        ("other/telemetry/ess.house.sens_ess_soc", None),
    ],
)
def test_ehal_id_of_a_topic(topic, ehal_id):
    assert contract.ehal_id_of_topic("earnie", topic) == ehal_id


def test_value_with_a_unit_is_never_taken_as_watts(backend):
    _receive(GRID, "3.2 kW")
    assert inbox.read_push_value(GRID, now=NOW) == (None, inbox.STATE_READ_ERROR)
    assert inbox.memory_snapshot()[GRID]["raw"] == "3.2 kW"


def test_unreadable_value_keeps_the_last_good_one_for_five_minutes(backend):
    _receive(GRID, "800")
    later = NOW + timedelta(seconds=60)
    _receive(GRID, "0.8 kW", at=later)
    assert inbox.read_push_value(GRID, now=later) == (800.0, inbox.STATE_LAST_KNOWN)
    assert inbox.read_push_value(GRID, now=NOW + timedelta(seconds=310))[0] is None


def test_a_silent_power_is_never_taken_as_zero(backend):
    _receive(GRID, "800")
    at = NOW + timedelta(seconds=60)
    _receive("heartbeat_smarthome", "1", at=at)
    assert inbox.read_push_value(GRID, now=at) == (800.0, inbox.STATE_LAST_KNOWN)
    at = NOW + timedelta(seconds=301)
    _receive("heartbeat_smarthome", "1", at=at)
    assert inbox.read_push_value(GRID, now=at) == (None, inbox.STATE_READ_ERROR)


@pytest.mark.parametrize(("ehal_id", "text"), [(PLUG, "1"), (PLUG, "0"), (GRID, "0")])
def test_digital_and_zero_end_with_the_whole_link(backend, ehal_id, text):
    _receive(ehal_id, text)
    at = NOW + timedelta(seconds=299)
    assert inbox.read_push_value(ehal_id, now=at)[0] == float(text)
    at = NOW + timedelta(seconds=301)
    assert inbox.read_push_value(ehal_id, now=at) == (None, inbox.STATE_READ_ERROR)


def test_digital_is_held_while_other_signals_arrive(backend):
    _receive(PLUG, "1")
    for minute in range(2, 121, 2):
        at = NOW + timedelta(minutes=minute)
        _receive("heartbeat_smarthome", "1", at=at)
    assert inbox.read_push_value(PLUG, now=at) == (1.0, inbox.STATE_DIGITAL_HELD)


@pytest.mark.parametrize("after_restart", [False, True])
def test_values_from_before_an_outage_stay_errors_until_they_arrive_again(backend, after_restart):
    old = {PLUG: "1", GRID: "0", READY: "1801389600"}
    for ehal_id, text in old.items():
        _receive(ehal_id, text)
    if after_restart:
        inbox.flush_inbox_now()
        inbox.reset_memory_for_tests()
        inbox.hydrate_memory_from_disk()
    back = NOW + timedelta(hours=3)
    _receive("heartbeat_smarthome", "1", at=back)
    _receive("heartbeat_smarthome", "1", at=back + timedelta(seconds=10))
    at = back + timedelta(seconds=11)
    assert inbox.read_push_value(PLUG, now=at) == (None, inbox.STATE_READ_ERROR)
    assert inbox.read_push_value(GRID, now=at) == (None, inbox.STATE_READ_ERROR)
    assert inbox.read_push_ready_by_time(READY, now=at) is None
    _receive(PLUG, "0", at=at)
    assert inbox.read_push_value(PLUG, now=at)[0] == 0.0
    assert inbox.read_push_value(GRID, now=at)[0] is None


def test_live_power_status_shows_values_from_before_an_outage_as_errors(backend):
    from integrations.live_power_capture import push_signal_status

    _receive(GRID, "0")
    back = NOW + timedelta(hours=3)
    _receive("heartbeat_smarthome", "1", at=back)
    row = next(r for r in push_signal_status(now=back) if r["ehal_id"] == GRID)
    assert (row["state"], row["value"]) == (inbox.STATE_READ_ERROR, None)


def test_an_unreadable_value_after_an_outage_does_not_bring_the_old_one_back(backend):
    _receive(PLUG, "1")
    assert inbox.read_push_value(PLUG, now=NOW + timedelta(seconds=290))[0] == 1.0
    _receive("heartbeat_smarthome", "1", at=NOW + timedelta(seconds=310))
    at = NOW + timedelta(seconds=311)
    _receive(PLUG, "true", at=at)
    assert inbox.read_push_value(PLUG, now=at) == (None, inbox.STATE_READ_ERROR)


def test_a_run_request_is_no_sign_of_the_link(backend):
    _receive(PLUG, "1")
    at = NOW + timedelta(hours=1)
    inbox.record_push("request_optimize", "1", now=at)
    assert inbox.read_push_value(PLUG, now=at) == (None, inbox.STATE_READ_ERROR)


@pytest.mark.parametrize("name", ["loxone", "ha"])
def test_other_backends_hold_digital_signals_as_before(backend, name):
    backend["name"] = name
    inbox.record_push(PLUG, "1", now=NOW)
    assert inbox.read_push_value(PLUG, now=NOW + timedelta(hours=2))[0] == 1.0


def test_unreadable_push_stays_unreadable_in_the_shadow_feed(monkeypatch):
    from runtime_store import loxone_push_shadow_feed as feed

    record = {"ok": False, "ts": NOW.isoformat(), "payload": {"LL": {"value": "3.2 kW"}}}
    monkeypatch.setattr(feed, "_shadow_feed_record", lambda _id: record)
    row = feed._inbox_row_from_shadow_feed(GRID)
    assert (row["value"], row["parse_ok"]) == (None, False)
