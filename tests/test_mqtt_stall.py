"""Whenever the broker answers, everything there is current or offline soon, and nothing is given up."""
from __future__ import annotations

import pytest
from paho.mqtt.client import MQTTErrorCode, convert_disconnect_error_code_to_reason_code

from integrations import mqtt_link
from integrations.mqtt_status import load_mqtt_status
from settings.mqtt_settings import MqttSettings
from tests.mqtt_link_sim import Sim

STALL_AT = 303.0
SOON_S = 45.0
SOON_AFTER_CONNECT_S = 20.0


@pytest.fixture
def sim(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    return lambda **kwargs: Sim(monkeypatch, **kwargs)


@pytest.mark.parametrize("setpoints", [True, False], ids=["setpoint", "no_setpoint"])
@pytest.mark.parametrize("restart", [True, False], ids=["restart", "same_broker"])
@pytest.mark.parametrize("kind", ["silent", "frozen"])
@pytest.mark.parametrize("seconds", [12.0, 27.0, 90.0, 300.0, 3600.0])
@pytest.mark.parametrize(
    "start", [STALL_AT, 295.0, 260.0], ids=["behind_documents", "before_documents", "keepalive_ends_after_documents"]
)
def test_after_a_stall_nothing_old_looks_valid(sim, start, seconds, kind, restart, setpoints):
    plant = sim(setpoints=setpoints)
    end = start + seconds
    plant.at(start, lambda: plant.begin_stall(kind))
    plant.at(end, lambda: plant.end_stall(restart))
    plant.play(end + 400.0)
    assert not load_mqtt_status().get("state_given_up")
    if not restart:
        assert plant.most_losses == 0, "Earnie ended the connection itself"
    limit = SOON_AFTER_CONNECT_S if restart else SOON_S
    assert max(plant.worst.values()) <= limit, plant.worst
    online = [at for at in plant.beats if at >= end]
    assert plant.beat_gap(online[0], end + 390.0) < 30.0
    if setpoints:
        assert max(b - a for a, b in zip(plant.setpoints_at, plant.setpoints_at[1:]) if a >= end) < 35.0


def test_after_a_plain_drop_everything_is_current_before_online(sim):
    plant = sim()
    plant.at(STALL_AT, lambda: plant.begin_stall("frozen"))
    plant.at(STALL_AT + 100.0, lambda: plant.end_stall(True))
    plant.play(600.0)
    assert plant.at_online[-1] == set()


@pytest.mark.parametrize("kind", ["silent", "frozen"])
@pytest.mark.parametrize("end", ["stop", "in_use", "error"])
def test_other_ends_of_the_connection_count_nothing_and_leave_nothing(sim, monkeypatch, kind, end):
    plant = sim()
    plant.at(299.0, lambda: plant.begin_stall(kind))

    def broken(_publish):
        raise RuntimeError("disk")

    def finish() -> None:
        assert any(publisher._batch_is_open() for publisher in plant.groups._publishers)
        if end == "in_use":
            plant.link._contested.set()
        elif end == "error":
            monkeypatch.setattr(plant.link._setpoints, "pump", broken)

    plant.at(303.0, finish)
    plant.play(304.0)
    assert plant.most_losses == 0
    assert all(publisher._batch is None for publisher in plant.groups._publishers)


@pytest.mark.parametrize(
    ("code", "is_own"), [(MQTTErrorCode.MQTT_ERR_KEEPALIVE, True), (MQTTErrorCode.MQTT_ERR_CONN_LOST, False)]
)
def test_a_missing_ping_answer_is_known_as_the_own_end(code, is_own):
    session = mqtt_link._Session(MqttSettings(host="broker", port=1883), "earnie-aaaa", will_topic=None)
    session._on_disconnect(None, None, None, convert_disconnect_error_code_to_reason_code(code), None)
    assert session.lost.is_set() and session.timed_out is is_own


@pytest.mark.parametrize("answer", ["late cut", "hang"])
@pytest.mark.parametrize(("topic", "group", "other"), [("/plan", "state", "prices"), ("/price/", "prices", "state")])
def test_a_broker_that_fails_on_one_group_keeps_setpoints_and_the_other_group(sim, answer, topic, group, other):
    plant = sim()
    plant.on_message = lambda name, text: answer if topic in name and text else None
    plant.play(7250.0)
    assert plant.beat_gap(120.0, 7190.0) < (30.0 if answer == "late cut" else 60.0)
    assert sum(plant.ends.values()) <= 16, plant.ends
    assert plant.worst[other] <= 120.0, plant.worst
    assert plant.stale[other] == 0.0
    given_up = load_mqtt_status().get("state_given_up")
    assert not given_up


@pytest.mark.parametrize("answer", ["ignored", "cut"])
def test_a_broker_that_takes_everything_but_prices(sim, answer):
    plant = sim()
    tries = []

    def on_message(topic: str, text: str) -> str | None:
        if "/price/" not in topic:
            return None
        tries.append(text)
        return answer

    plant.on_message = on_message
    plant.play(7250.0)
    assert len(tries) < 30
    assert plant.beat_gap(60.0, 7190.0) < 30.0 and plant.worst["state"] <= 45.0
    assert bool(load_mqtt_status().get("state_given_up")) is (answer == "cut")
