"""Regression: a stop after a noted silence or one cut takes every price offline (found 2026-12-29)."""
from __future__ import annotations

import pytest

from integrations.mqtt_state_places import MAX_LOSSES
from tests.test_mqtt_prices import (
    CONTENT,
    STATE_TOPICS,
    STORED_OFFLINE,
    TOPICS,
    Wire,
    _new_prices,
    _prices,
)

STOP_S = 0.1


@pytest.fixture
def wire(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    wire = Wire()
    wire.run()
    _new_prices(wire)
    wire.clock += 6.0
    wire.groups.pump(wire.publish, served=True)
    assert {"prices", "state"} == {"prices" if t in TOPICS else "state" for t in wire.topics()}
    return wire


def _silence(wire: Wire) -> None:
    wire.clock += 60.0
    wire.groups.pump(wire.publish, served=True)
    assert (wire.state._doubt.count, wire.prices._doubt.count) == (1, 1)
    assert (wire.state._current.losses, wire.prices._current.losses) == (0, 0)


def _cut(wire: Wire) -> None:
    assert wire.groups.connection_lost()
    wire.connect()
    assert (wire.state._doubt.count, wire.prices._doubt.count) == (0, 0)
    assert (wire.state._current.losses, wire.prices._current.losses) == (1, 1)


both_doubts = pytest.mark.parametrize("doubt", [_silence, _cut])


@both_doubts
def test_a_stop_without_confirmations_takes_every_price_offline(wire, doubt):
    doubt(wire)
    wire.sent.clear()
    left = wire.groups.sign_off(wire.publish, STOP_S)
    sent = [(topic, text) for topic, text, _mid in wire.sent]
    assert sent[:2] == list(STORED_OFFLINE.items())
    assert len(sent) == 3 and sent[2][0] in STATE_TOPICS and sent[2][1] == "", "removals one by one"
    assert set(left) == TOPICS | STATE_TOPICS
    wire.answer()
    assert STORED_OFFLINE.items() <= wire.stored.items(), "the broker goes on after the stop"


@both_doubts
def test_a_stop_with_confirmations_says_offline_before_the_removals(wire, doubt):
    doubt(wire)
    wire.sent.clear()
    sent: list[tuple[str, str]] = []

    def publish(topic: str, text: str) -> int:
        mid = wire.publish(topic, text)
        sent.append((topic, text))
        wire.answer()
        return mid

    assert wire.groups.sign_off(publish, 5.0) == []
    prices = [(topic, text) for topic, text in sent if topic in TOPICS]
    assert prices[:2] == list(STORED_OFFLINE.items())
    assert len(prices) == 6 and dict(prices[2:]) == dict.fromkeys(CONTENT, "")
    assert wire.stored == _prices(wire.stored) == STORED_OFFLINE


def test_a_stop_after_a_refusal_still_sends_one_price_message_at_a_time(wire):
    _cut(wire)
    wire.prices._current.losses = MAX_LOSSES
    wire.sent.clear()
    left = wire.groups.sign_off(wire.publish, STOP_S)
    prices = [(topic, text) for topic, text, _mid in wire.sent if topic in TOPICS]
    assert prices == list(STORED_OFFLINE.items())[:1]
    assert TOPICS <= set(left)
