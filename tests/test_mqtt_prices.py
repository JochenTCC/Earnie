"""Prices on the broker: those of the plan, valid, never outdated ones as current."""
from __future__ import annotations

import contextlib
import json
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from tared import api as tared_api

import config
from data.planned_prices import planned_tariff_prices
from ehal.validate import validate_mqtt_state
from house_config import tared_tariffs
from integrations import mqtt_link, mqtt_prices, mqtt_retained
from integrations.mqtt_contract import PRICE_DOCUMENTS, STATE_DOCUMENTS
from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_prices import PriceBoard, PricePublisher
from integrations.mqtt_retained import RetainedGroups
from integrations.mqtt_state import StatePublisher
from integrations.mqtt_status import LinkReport, load_mqtt_status
from settings.mqtt_settings import MqttSettings
from tests.mqtt_price_plan import (
    FIXED,
    HOURLY,
    NOON,
    QUARTER_HOURLY,
    VIENNA,
    matrix_of,
    planned,
)
from tests.mqtt_test_broker import TestBroker

SWISS = ("ch_groupe_e_vario", "ch_ekz_elektrizitaetswerke_des_kantons_zuerich_ekz_ruecklieferung_fix")
IMPORT, EXPORT = "price/import/active", "price/export/active"
TOPICS = {f"earnie/{name}" for name in PRICE_DOCUMENTS}
CONTENT = {f"earnie/{base}/{leaf}" for base in (IMPORT, EXPORT) for leaf in ("state", "attributes")}
STATE_TOPICS = {f"earnie/{name}" for name in STATE_DOCUMENTS}
OFFLINE = {f"{IMPORT}/availability": "offline", f"{EXPORT}/availability": "offline"}
STORED_OFFLINE = {f"earnie/{name}": text for name, text in OFFLINE.items()}


class Time:
    """Clock and wall time that the test moves on."""

    def __init__(self, start: datetime = NOON) -> None:
        self.start, self.passed = start.astimezone(UTC), 0.0

    def clock(self) -> float:
        return self.passed

    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.passed)


def _prices(stored: dict) -> dict:
    return {topic: text for topic, text in stored.items() if "/price/" in topic}


def _board(at: Time, prices=None) -> PriceBoard:
    board = PriceBoard(clock=at.clock, now=at.now)
    if prices is not None:
        board.note(prices)
    return board


def _checked(board: PriceBoard, base: str) -> dict:
    return validate_mqtt_state("mqtt_price", board.documents()[f"{base}/attributes"])


# --- content


@pytest.mark.parametrize("tariffs", [QUARTER_HOURLY, HOURLY, FIXED], ids=["quarter", "hour", "fixed"])
def test_prices_are_those_of_the_matrix_in_eur(tariffs):
    days = [NOON.date(), NOON.date() + timedelta(days=1)]
    start = NOON.replace(second=0)
    capture, rows, matrix = matrix_of(tariffs, days, start, start + timedelta(hours=36))
    board = _board(Time(), planned_tariff_prices(capture, rows, matrix, NOON))
    for base, column, tariff in ((IMPORT, "k_act", tariffs[0]), (EXPORT, "k_push_act", tariffs[1])):
        attributes = _checked(board, base)
        raw = [*attributes["raw_today"], *attributes["raw_tomorrow"]]
        found = {row["start"]: row["value"] for row in raw}
        for row in matrix:
            slot = row["slot_datetime"].isoformat()
            assert found[slot] == round(row[column] / 100, 5), slot
        assert attributes["current_cent_kwh"] == matrix[0][column]
        assert float(board.documents()[f"{base}/state"]) == round(matrix[0][column] / 100, 5)
        assert board.documents()[f"{base}/availability"] == "online"
        assert (attributes["tariff_id"], attributes["unit"]) == (tariff, "EUR/kWh")
        assert sum(attributes["components"].values()) == pytest.approx(matrix[0][column] / 100, abs=2e-5)


def test_the_whole_day_is_covered_whenever_the_plan_starts():
    late = NOON.replace(hour=20)
    morning = NOON.replace(hour=6)
    early = _checked(_board(Time(morning), planned(morning)), IMPORT)
    board = _board(Time(late), planned(late))
    assert [len(_checked(board, IMPORT)[name]) for name in ("raw_today", "raw_tomorrow")] == [96, 96]
    for name in ("raw_today", "average_today", "min_today", "max_today"):
        assert _checked(board, IMPORT)[name] == early[name]


def test_an_hourly_tariff_has_four_equal_quarters():
    raw = _checked(_board(Time(), planned(NOON, HOURLY)), EXPORT)["raw_today"]
    hours = [{row["value"] for row in raw[i:i + 4]} for i in range(0, 96, 4)]
    assert all(len(values) == 1 for values in hours) and len(set.union(*hours)) > 20
    quarters = _checked(_board(Time(), planned(NOON)), EXPORT)["raw_today"]
    assert len({row["value"] for row in quarters[:4]}) == 4


@pytest.mark.parametrize("tariffs", [QUARTER_HOURLY, HOURLY], ids=["quarter", "hour"])
def test_missing_prices_for_tomorrow_are_only_a_forecast(tariffs):
    at = Time()
    board = _board(at, planned(NOON, tariffs, tomorrow_known=False))
    attributes = _checked(board, IMPORT)
    assert (attributes["tomorrow_valid"], attributes["raw_tomorrow"]) == (False, [])
    assert attributes["forecast"][0]["start"] == "2026-07-15T00:00:00+02:00"
    assert len(attributes["forecast"]) == 96 + 22 and attributes["forecast_method"] == "mirror"
    at.passed = 11.75 * 3600.0
    board.note(planned(at.now().astimezone(VIENNA), tariffs, tomorrow_known=False))
    assert _checked(board, IMPORT)["next"] is None, "the first price of tomorrow is not final"
    at.passed = 12 * 3600.0
    assert board.documents() == OFFLINE, "a forecast never becomes the current price"


def test_known_prices_are_followed_by_the_forecast():
    attributes = _checked(_board(Time(), planned(NOON)), IMPORT)
    assert attributes["tomorrow_valid"] is True
    assert attributes["forecast"][0]["start"] == attributes["raw_tomorrow"][-1]["end"]
    assert len(attributes["forecast"]) == 22


def test_a_fixed_tariff_needs_no_market_prices():
    attributes = _checked(_board(Time(), planned(NOON, FIXED, tomorrow_known=False)), IMPORT)
    assert attributes["tomorrow_valid"] is True and len(attributes["raw_tomorrow"]) == 96
    assert (attributes["forecast"], attributes["forecast_method"], attributes["market"]) == ([], None, None)


@pytest.mark.parametrize(
    ("day", "count", "offsets"),
    [(date(2026, 10, 25), 100, ("+02:00", "+01:00")), (date(2026, 3, 29), 92, ("+01:00", "+02:00"))],
)
def test_a_clock_change_has_every_quarter_hour_once(day, count, offsets):
    midnight = datetime(day.year, day.month, day.day, 0, 0, 4, tzinfo=VIENNA)
    at = Time(midnight)
    board = _board(at, planned(midnight))
    raw = _checked(board, IMPORT)["raw_today"]
    assert len(raw) == len({row["start"] for row in raw}) == count
    assert (raw[0]["start"][-6:], raw[-1]["start"][-6:]) == offsets
    for index in range(count - 1):
        at.passed = index * 900.0
        board.note(planned(midnight, start=midnight.replace(second=0)))
        attributes = _checked(board, IMPORT)
        assert float(board.documents()[f"{IMPORT}/state"]) == raw[index]["value"], raw[index]["start"]
        assert attributes["next"] == raw[index + 1]["value"], raw[index]["start"]


def test_a_run_before_the_tick_keeps_the_price_of_the_running_quarter():
    before = NOON.replace(hour=23, minute=59, second=20)
    tick = before + timedelta(seconds=40)
    at = Time(before)
    board = _board(at, planned(before, start=tick))
    raw = _checked(board, IMPORT)["raw_today"]
    assert float(board.documents()[f"{IMPORT}/state"]) == raw[-1]["value"]
    following = _checked(board, IMPORT)["raw_tomorrow"][0]
    at.passed = 45.0
    assert float(board.documents()[f"{IMPORT}/state"]) == following["value"]
    assert _checked(board, IMPORT)["raw_today"][0] == following


# --- validity


def test_the_price_follows_the_clock_without_a_run_for_twenty_minutes():
    at = Time()
    board = _board(at, planned(NOON))
    raw = _checked(board, IMPORT)["raw_today"]
    first = board.documents()
    at.passed = 600.0
    assert board.documents() == first, "nothing to send within a quarter hour"
    at.passed = 1200.0
    assert float(board.documents()[f"{IMPORT}/state"]) == raw[49]["value"]
    at.passed = 1201.0
    assert board.documents() == OFFLINE
    board.note(planned(NOON))
    assert board.documents()[f"{IMPORT}/availability"] == "online"


def test_before_the_first_run_there_is_no_price():
    assert _board(Time()).documents() == OFFLINE


@pytest.fixture
def wanted(monkeypatch):
    block = {"host": "broker", "port": 1883, "publish_prices": True}
    values = {"EHAL_BACKEND": "mqtt", "EHAL_MQTT": block}
    real_get = config.get
    monkeypatch.setattr(
        config, "get", lambda key, *a, **kw: values[key] if key in values else real_get(key, *a, **kw)
    )
    board = _board(Time())
    monkeypatch.setattr(mqtt_prices, "BOARD", board)
    return SimpleNamespace(values=values, block=block, board=board)


def _publish_run() -> None:
    from live_cycle import inputs

    days = [datetime.now(VIENNA).date() + timedelta(days=i) for i in range(2)]
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    capture, rows, matrix = matrix_of(QUARTER_HOURLY, days, start, start + timedelta(hours=12))
    inputs._publish_prices(capture, rows, matrix)


def test_the_cycle_hands_over_only_with_switch_and_backend(wanted):
    _publish_run()
    assert wanted.board.version == 1 and len(wanted.board._prices) == 2
    for backend, publish in (("mqtt", False), ("loxone", True), ("ha", True), ("openems", True)):
        wanted.values["EHAL_BACKEND"] = backend
        wanted.block["publish_prices"] = publish
        _publish_run()
        assert wanted.board.version == 1


def test_unusable_prices_withdraw_the_older_ones_and_the_cycle_goes_on(wanted, caplog):
    from live_cycle import inputs

    _publish_run()
    inputs._publish_prices(SimpleNamespace(series={}, market=None), [], [])
    assert wanted.board.documents() == OFFLINE
    assert "Preise nicht veröffentlicht" in caplog.text


def test_a_broken_document_takes_the_price_offline(monkeypatch, caplog):
    board = _board(Time(), planned(NOON))
    monkeypatch.setattr(mqtt_prices.payloads, "attributes", lambda **_kw: {"tariff_id": 1})
    assert board.documents() == OFFLINE
    assert "nicht veröffentlicht" in caplog.text


# --- sending without a network


class Wire:
    """State and prices on one connection without a network; ``sent``: (topic, text, message ID)."""

    def __init__(self, state_documents: dict | None = None) -> None:
        self.time = Time()
        self.clock = 0.0
        self.board = _board(self.time, planned(NOON))
        documents = {name: {"v": 1} for name in STATE_DOCUMENTS} if state_documents is None else state_documents
        self.state_board = SimpleNamespace(version=0, documents=lambda: documents)
        self.prices = PricePublisher(self.board, clock=lambda: self.clock)
        self.state = StatePublisher(self.state_board, clock=lambda: self.clock)
        for publisher in (self.state, self.prices):
            publisher.set_enabled(True)
        self.groups = RetainedGroups(self.state, self.prices)
        self.sent: list[tuple[str, str, int]] = []
        self.stored: dict[str, str] = {}
        self.refuses: tuple[str, ...] = ()
        self.mid = 0

    def connect(self, base: str = "earnie") -> None:
        self.sent.clear()
        self.groups.connected("broker", base)

    def publish(self, topic: str, text: str) -> int:
        self.mid += 1
        self.sent.append((topic, text, self.mid))
        return self.mid

    def topics(self) -> list[str]:
        return [topic for topic, _text, _mid in self.sent]

    def is_refused(self, topic: str) -> bool:
        return any(part in topic for part in self.refuses)

    def answer(self) -> bool:
        """The broker confirms until a refused topic comes; False when it then cuts."""
        messages, self.sent = self.sent, []
        for topic, text, mid in messages:
            if self.is_refused(topic):
                self.groups.connection_lost()
                return False
            self.groups.confirm(mid)
            self.groups.broker_answered()
            self.stored[topic] = text
            if not text:
                del self.stored[topic]
        return True

    def run(self, *, base: str = "earnie", rounds: int = 40) -> int:
        """Pump until nothing is left to send; returns how often the broker cut."""
        cuts = 0
        self.connect(base)
        self.groups.pump(self.publish, served=False)
        for _ in range(rounds):
            if not self.answer():
                cuts += 1
                self.connect(base)
                self.groups.pump(self.publish, served=False)
                assert not [t for t in self.topics() if self.is_refused(t)], "not before heartbeat and setpoints"
            self.clock += 6.0
            self.groups.pump(self.publish, served=True)
        return cuts


@pytest.fixture
def wire(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    return Wire()


def test_a_price_is_online_only_after_its_content_and_offline_before_the_removal(wire):
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    prices = [topic for topic in wire.topics() if "/price/import/" in topic]
    assert prices == [f"earnie/{IMPORT}/{leaf}" for leaf in ("attributes", "state", "availability")]
    wire.answer()
    wire.time.passed = 1201.0
    wire.clock = 6.0
    wire.groups.pump(wire.publish, served=True)
    sent = [(topic, text) for topic, text, _mid in wire.sent]
    assert sent[:2] == [(f"earnie/{name}", "offline") for name in OFFLINE]
    assert {topic: text for topic, text in sent[2:]} == {
        f"earnie/{base}/{leaf}": "" for base in (IMPORT, EXPORT) for leaf in ("state", "attributes")
    }
    wire.answer()
    assert {t: v for t, v in wire.stored.items() if "/price/" in t} == {f"earnie/{n}": "offline" for n in OFFLINE}


def test_prices_from_before_a_restart_are_removed_before_online(wire):
    wire.run()
    assert set(wire.stored) == TOPICS | STATE_TOPICS
    fresh = Wire()
    fresh.stored = wire.stored
    fresh.board.note(())
    fresh.connect()
    fresh.groups.pump(fresh.publish, served=False)
    sent = [(topic, text) for topic, text, _mid in fresh.sent if topic in TOPICS]
    assert sent[:2] == [(f"earnie/{name}", "offline") for name in OFFLINE]
    assert {topic for topic, text in sent[2:] if not text} == CONTENT and len(sent) == 6
    fresh.answer()
    assert _prices(fresh.stored) == STORED_OFFLINE
    fresh.board.note(planned(NOON))
    fresh.clock += 6.0
    fresh.groups.pump(fresh.publish, served=True)
    fresh.answer()
    assert set(fresh.stored) == TOPICS | STATE_TOPICS


def test_another_tariff_keeps_the_topics_and_names_itself(wire):
    wire.run()
    old = json.loads(wire.stored[f"earnie/{IMPORT}/attributes"])
    wire.board.note(planned(NOON, FIXED))
    wire.run()
    new = json.loads(wire.stored[f"earnie/{IMPORT}/attributes"])
    assert (old["tariff_id"], new["tariff_id"]) == (QUARTER_HOURLY[0], FIXED[0])
    assert float(wire.stored[f"earnie/{IMPORT}/state"]) == round(new["current_cent_kwh"] / 100, 5)
    assert set(wire.stored) == TOPICS | STATE_TOPICS


def test_the_switches_work_alone(wire):
    wire.run()
    wire.prices.set_enabled(False)
    wire.run()
    assert set(wire.stored) == STATE_TOPICS
    wire.prices.set_enabled(True)
    wire.state.set_enabled(False)
    wire.run()
    assert set(wire.stored) == TOPICS


def test_a_new_prefix_moves_the_prices(wire):
    wire.run()
    wire.run(base="house2")
    assert {topic.split("/")[0] for topic in wire.stored} == {"house2"}
    assert len(wire.stored) == len(TOPICS | STATE_TOPICS)


@pytest.mark.parametrize(
    ("refused", "kind", "others", "own"),
    [("/price/", "prices", STATE_TOPICS, TOPICS), ("/plan", "state", TOPICS, STATE_TOPICS)],
)
def test_a_refusal_of_one_group_leaves_the_other_one_alone(wire, refused, kind, others, own):
    wire.refuses = (refused,)
    assert wire.run() == 2
    assert [(p["kind"], p["sending"], p["left"]) for p in wire.groups.given_up()] == [(kind, True, [])]
    assert set(wire.stored) == others and not own & set(wire.stored)
    assert (wire.state._current.losses, wire.prices._current.losses).count(0) == 1
    wire.time.passed = 900.0
    wire.board.note(planned(NOON + timedelta(minutes=15)))
    assert wire.run() == 0


def test_two_refused_groups_are_both_given_up(wire):
    wire.refuses = ("/price/", "/plan", "/state/")
    assert wire.run() <= 4
    assert {place["kind"] for place in wire.groups.given_up()} == {"state", "prices"}
    assert not wire.stored


def test_prices_refused_later_are_removed_with_the_availability_first(wire):
    wire.run()
    wire.refuses = ("/attributes",)
    wire.time.passed = 900.0
    wire.board.note(planned(NOON + timedelta(minutes=15)))
    assert wire.run() == 3, "two tries and the removal"
    left = {f"earnie/{base}/attributes" for base in (IMPORT, EXPORT)}
    assert set(_prices(wire.stored)) == left | set(STORED_OFFLINE)
    assert STORED_OFFLINE.items() <= wire.stored.items()
    assert set(wire.groups.given_up()[0]["left"]) == left


def test_withdrawn_price_rights_name_the_availability_that_stays_online(wire):
    wire.run()
    wire.refuses = ("/price/",)
    _new_prices(wire)
    assert wire.run() == 3, "two tries and the removal"
    assert {wire.stored[f"earnie/{name}"] for name in OFFLINE} == {"online"}
    assert set(wire.groups.given_up()[0]["left"]) == TOPICS


def test_a_stop_without_price_rights_names_the_availability_that_stays_online(wire):
    wire.run()
    left = wire.groups.sign_off(lambda topic, text: wire.publish(topic, text), 0.05)
    assert TOPICS <= set(left)


def test_an_offline_followed_by_online_is_not_taken_for_the_last_word(wire):
    wire.run()
    place, name = wire.prices._current, next(iter(OFFLINE))
    batch = mqtt_retained._Batch(place, [], one_by_one=False, since=0.0)
    batch.waiting = {1: (name, "offline"), 2: (name, "online")}
    wire.prices._batch = batch
    wire.prices.confirm(1)
    wire.prices._book_confirmations()
    assert name not in place.offline
    wire.prices.confirm(2)
    wire.prices._book_confirmations()
    assert name not in place.offline


def test_after_a_loss_only_one_group_is_on_the_way(wire):
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    assert len(wire.sent) == len(TOPICS | STATE_TOPICS), "both at once while nothing was lost"
    assert wire.groups.connection_lost()
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    assert not wire.sent
    for _ in range(3):
        wire.groups.pump(wire.publish, served=True)
        assert wire.topics() == ["earnie/plan"]


def test_after_giving_up_offline_stays_and_the_content_goes(wire):
    wire.run()
    wire.refuses = ("/state",)
    wire.state.set_enabled(False)
    wire.time.passed = 900.0
    wire.board.note(planned(NOON + timedelta(minutes=15)))
    wire.run()
    assert STORED_OFFLINE.items() <= wire.stored.items()
    wire.refuses = ()
    wire.prices.try_again()
    wire.run()
    assert wire.stored[f"earnie/{IMPORT}/availability"] == "online"


@pytest.mark.parametrize("removal", ["switch", "prefix"])
def test_a_removal_says_offline_first(wire, removal):
    wire.run()
    if removal == "switch":
        wire.prices.set_enabled(False)
    wire.connect("earnie" if removal == "switch" else "house2")
    messages: list[tuple[str, str]] = []
    for _ in range(4):
        wire.groups.pump(wire.publish, served=True)
        messages += [(topic, text) for topic, text, _mid in wire.sent if topic in TOPICS]
        wire.answer()
        wire.clock += 6.0
    assert messages[:2] == list(STORED_OFFLINE.items())
    assert not any(text for _topic, text in messages[2:])
    assert not TOPICS & set(wire.stored)


# --- a broker that is silent


def _new_prices(wire, passed: float = 900.0) -> None:
    wire.time.passed = passed
    wire.board.note(planned(NOON + timedelta(seconds=passed)))
    wire.state_board.documents = lambda: {name: {"v": passed} for name in STATE_DOCUMENTS}


def _is_current(wire) -> bool:
    documents = {**wire.board.documents(), **wire.state_board.documents()}
    texts = {f"earnie/{name}": mqtt_retained._text_of(value) for name, value in documents.items()}
    return wire.stored == texts


@pytest.mark.parametrize("stall", [12.0, 27.0, 300.0, 3600.0])
@pytest.mark.parametrize("late", [True, False], ids=["late", "lost"])
def test_after_a_stall_everything_is_current_again(wire, stall, late):
    wire.run()
    _new_prices(wire)
    wire.sent.clear()
    end = wire.clock + stall
    while wire.clock < end:
        wire.groups.pump(wire.publish, served=True)
        wire.clock += 1.0
    assert not wire.groups.given_up()
    assert len(wire.sent) <= 12 + 2 * stall / 40, "one message of each group per try"
    if not late:
        wire.sent.clear()
    waited = 0
    while not _is_current(wire):
        wire.answer()
        wire.clock += 1.0
        waited += 1
        wire.groups.pump(wire.publish, served=True)
        assert waited <= 60
    assert (wire.state._current.losses, wire.prices._current.losses) == (0, 0)


def test_a_connection_lost_in_a_silence_is_no_refusal(wire):
    wire.run()
    for passed in (900.0, 1800.0, 2700.0):
        _new_prices(wire, passed)
        wire.sent.clear()
        wire.groups.pump(wire.publish, served=True)
        assert wire.sent
        wire.clock += 30.0
        assert not wire.groups.connection_lost()
        wire.connect()
        wire.groups.pump(wire.publish, served=False)
        assert (f"earnie/{IMPORT}/availability", "offline") in [m[:2] for m in wire.sent], "before online"
        for _ in range(12):
            wire.answer()
            wire.clock += 1.0
            wire.groups.pump(wire.publish, served=True)
        assert _is_current(wire) and not wire.groups.given_up()


def test_a_broker_that_falls_silent_on_a_document_gets_the_setpoints_first(wire):
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    assert wire.sent
    wire.clock += 11.0
    wire.groups.connection_lost()
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    assert not wire.sent
    wire.groups.pump(wire.publish, served=True)
    assert wire.topics() == ["earnie/plan"], "one group alone, so that a silence belongs to it"


def test_a_broker_that_never_confirms_prices_does_not_hold_up_the_state(wire):
    wire.run()
    tries = 0
    for passed in range(900, 9000, 60):
        _new_prices(wire, float(passed))
        wire.clock += 60.0
        for _ in range(2):
            wire.groups.pump(wire.publish, served=True)
            for topic, _text, mid in wire.sent:
                if "/price/" in topic:
                    tries += 1
                else:
                    wire.groups.confirm(mid)
                    wire.groups.broker_answered()
                    wire.stored[topic] = _text
            wire.sent.clear()
        assert json.loads(wire.stored["earnie/plan"]) == {"v": passed}
    assert not wire.groups.given_up()
    assert 5 < tries < 25


def test_silent_prices_do_not_hold_up_the_state_after_its_loss(wire):
    wire.run()
    wire.sent.clear()
    wire.time.passed = 900.0
    wire.board.note(planned(NOON + timedelta(minutes=15)))
    wire.groups.pump(wire.publish, served=True)
    assert wire.sent and all("/price/" in topic for topic in wire.topics())
    wire.sent.clear()
    wire.state._current.losses = 1
    wire.state_board.documents = lambda: {name: {"v": 2} for name in STATE_DOCUMENTS}
    wire.clock += 9.0
    wire.groups.pump(wire.publish, served=True)
    assert not wire.sent, "a cut could still be the answer to the prices"
    wire.clock += 6.0
    wire.groups.pump(wire.publish, served=True)
    assert wire.topics() == ["earnie/plan"]


def test_a_price_whose_content_is_not_confirmed_goes_offline(wire):
    wire.run()
    _new_prices(wire)
    wire.sent.clear()
    for _ in range(120):
        wire.groups.pump(wire.publish, served=True)
        for topic, text, mid in wire.sent:
            if not topic.endswith("/attributes"):
                wire.groups.confirm(mid)
                wire.groups.broker_answered()
                wire.stored[topic] = text
        wire.sent.clear()
        wire.clock += 1.0
    assert STORED_OFFLINE.items() <= wire.stored.items()


# --- orderly stop


class _Silent:
    """Broker that confirms nothing of the state, or nothing at all, during the stop."""

    def __init__(self, wire: Wire, confirms_prices: bool) -> None:
        self.wire, self.confirms_prices = wire, confirms_prices
        self.sent: list[tuple[str, str]] = []

    def publish(self, topic: str, text: str) -> int:
        mid = self.wire.publish(topic, text)
        self.sent.append((topic, text))
        if self.confirms_prices and "/price/" in topic:
            self.wire.groups.confirm(mid)
        return mid


@pytest.mark.parametrize("confirms_prices", [True, False])
@pytest.mark.parametrize("on_the_way", [True, False])
def test_a_stop_takes_the_prices_offline_although_the_broker_is_silent(wire, confirms_prices, on_the_way):
    wire.run()
    if on_the_way:
        _new_prices(wire)
        wire.groups.pump(wire.publish, served=True)
    broker = _Silent(wire, confirms_prices)
    left = wire.groups.sign_off(broker.publish, 0.2)
    assert broker.sent[:2] == list(STORED_OFFLINE.items())
    assert {topic for topic, text in broker.sent if not text} == CONTENT | STATE_TOPICS
    assert set(left) == STATE_TOPICS | (set() if confirms_prices else TOPICS)


@pytest.mark.parametrize("confirmed", range(len(TOPICS) + 1))
def test_a_stop_during_the_first_prices_takes_every_price_offline(wire, confirmed):
    wire.connect()
    wire.groups.pump(wire.publish, served=False)
    prices = [message for message in wire.sent if "/price/" in message[0]]
    assert len(prices) == len(TOPICS)
    wire.stored.update((topic, text) for topic, text, _mid in prices)
    for _topic, _text, mid in prices[:confirmed]:
        wire.groups.confirm(mid)
    wire.groups.pump(wire.publish, served=True)
    wire.sent.clear()

    def publish(topic: str, text: str) -> int:
        mid = wire.publish(topic, text)
        wire.answer()
        return mid

    assert wire.groups.sign_off(publish, 1.0) == []
    assert _prices(wire.stored) == STORED_OFFLINE


def test_an_error_in_the_prices_does_not_stop_the_state(wire, monkeypatch, caplog):
    def broken() -> dict:
        raise OSError("disk")

    monkeypatch.setattr(wire.board, "documents", broken)
    wire.connect()
    for _ in range(3):
        wire.clock += 6.0
        wire.groups.pump(wire.publish, served=True)
    assert set(wire.topics()) == STATE_TOPICS
    assert caplog.text.count("MQTT: Preise nicht gesendet") == 1


# --- over a broker


def _until(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


@pytest.fixture
def broker(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    for name, value in (("RETRY_MIN_S", 0.05), ("RETRY_MAX_S", 0.2), ("RETAINED_WAIT_S", 0.2),
                        ("POLL_S", 0.02), ("CONFIRM_POLL_S", 0.02)):
        monkeypatch.setattr(mqtt_link, name, value)
    monkeypatch.setattr(mqtt_retained, "CHECK_S", 0.0)
    server = TestBroker().start()
    yield server
    server.stop()


class _Setpoints:
    def connected(self) -> None:
        """Nothing is kept per connection."""

    def pump(self, _publish) -> bool:
        return False

    def confirm(self, _mid: int) -> None:
        """No setpoint waits."""

    def all_confirmed(self) -> bool:
        return True

    def is_waiting(self) -> bool:
        return False


def _link(broker: TestBroker, board: PriceBoard) -> MqttLink:
    settings = MqttSettings(host="127.0.0.1", port=broker.port)
    prices = PricePublisher(board)
    prices.set_enabled(True)
    return MqttLink(
        settings, "aaaa", "2.9.0", LinkHandlers(lambda _i: False, lambda *_r: None, lambda: None),
        LinkReport(settings), _Setpoints(), RetainedGroups(prices),
    )


def test_prices_are_retained_and_gone_after_an_orderly_stop(broker):
    link = _link(broker, _board(Time(), planned(NOON)))
    link.start()
    _until(lambda: set(broker.retained) >= TOPICS and broker.retained.get("earnie/status") == b"online")
    assert all(retain for _t, _p, retain in broker.received("earnie/price/"))
    validate_mqtt_state("mqtt_price", json.loads(broker.retained[f"earnie/{IMPORT}/attributes"]))
    link.stop()
    assert set(broker.retained) == {"earnie/info", "earnie/status", *STORED_OFFLINE}
    assert {broker.retained[topic] for topic in STORED_OFFLINE} == {b"offline"}


def test_a_broker_that_cuts_on_prices_keeps_online_and_heartbeat(broker):
    broker.cuts_on = ("earnie/price/#",)
    link = _link(broker, _board(Time(), planned(NOON)))
    link.start()

    def given_up() -> bool:
        with contextlib.suppress(mqtt_link.MqttLinkError):
            link.send_heartbeat()
        return bool(load_mqtt_status().get("state_given_up"))

    _until(given_up)
    _until(lambda: link.setpoint_error() is None)
    before = len(broker.received("earnie/heartbeat"))
    link.send_heartbeat()
    _until(lambda: len(broker.received("earnie/heartbeat")) > before)
    assert broker.retained["earnie/status"] == b"online" and broker.cuts == 2
    link.stop()


def test_a_silent_broker_costs_no_connection_and_the_prices_recover(broker, monkeypatch):
    monkeypatch.setattr(mqtt_retained, "CONFIRM_S", 0.1)
    monkeypatch.setattr(mqtt_retained, "LATE_CONFIRM_S", 0.1)
    monkeypatch.setattr(mqtt_retained, "RETRY_MIN_S", 0.1)
    at = Time()
    board = _board(at, planned(NOON))
    link = _link(broker, board)
    link.start()
    _until(lambda: set(broker.retained) >= TOPICS and link.setpoint_error() is None)
    link.send_heartbeat()
    session = link._online
    broker.confirms = False
    at.passed = 900.0
    board.note(planned(NOON + timedelta(minutes=15)))
    _until(lambda: link._documents._publishers[0]._doubt.count >= 1)
    broker.confirms = True
    price = board.documents()[f"{IMPORT}/state"].encode()
    _until(lambda: broker.retained.get(f"earnie/{IMPORT}/state") == price
           and broker.retained[f"earnie/{IMPORT}/availability"] == b"online")
    assert link._online is session and not load_mqtt_status().get("state_given_up")
    link.stop()


def test_a_heartbeat_is_no_answer_of_the_broker(broker):
    broker.confirms = False
    link = _link(broker, _board(Time(), planned(NOON)))
    link.start()
    _until(lambda: link._online is not None)
    answered = []
    link._documents.broker_answered = lambda: answered.append(True)
    before = len(broker.received("earnie/heartbeat"))
    for _ in range(5):
        link.send_heartbeat()
    _until(lambda: len(broker.received("earnie/heartbeat")) >= before + 5)
    time.sleep(0.2)
    assert not answered
    broker.confirms = True
    link._online.publish("earnie/set/x", "1", qos=1)
    _until(lambda: answered)
    link.stop()


def test_unconfirmed_documents_do_not_hold_back_the_messages_behind_them(broker):
    broker.confirms = False
    link = _link(broker, _board(Time(), planned(NOON)))
    link.start()
    _until(lambda: link.setpoint_error() is None)
    for number in range(30):
        link._online.publish(f"earnie/set/{number}", "1", qos=1)
    _until(lambda: len(broker.received("earnie/set/")) == 30, timeout=5.0)
    link.stop()


def test_two_days_stay_below_the_documented_size():
    documents = _board(Time(), planned(NOON, tomorrow_known=False)).documents()
    size = max(len(mqtt_retained._text_of(document)) for document in documents.values())
    assert 15_000 < size < 24_000


def test_a_swiss_tariff_asks_for_its_rate_only_for_the_plan(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    asked: list[tuple] = []

    def rates(start, end, *_args, **_kwargs):
        asked.append((start, end))
        return tared_api.ExchangeRates({(2026, 7): 0.9})

    monkeypatch.setattr(tared_tariffs.api, "exchange_rates", rates)
    capture, rows, matrix = matrix_of(
        SWISS, [NOON.date(), NOON.date() + timedelta(days=1)], NOON.astimezone(UTC).replace(second=0),
        NOON.astimezone(UTC).replace(second=0) + timedelta(hours=18),
    )
    of_the_plan = len(asked)
    prices = planned_tariff_prices(capture, rows, matrix, NOON)
    assert of_the_plan and len(asked) == of_the_plan
    attributes = _board(Time(), prices).documents()[f"{IMPORT}/attributes"]
    assert len(attributes["raw_today"]) == len(attributes["raw_tomorrow"]) == 96
