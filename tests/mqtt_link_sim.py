"""The broker connection of the service against a simulated broker and clock, in one thread."""
from __future__ import annotations

import contextlib
import json
from collections import Counter
from datetime import UTC, timedelta
from types import SimpleNamespace
from typing import Callable

from integrations import mqtt_link, mqtt_retained
from integrations.mqtt_contract import STATE_DOCUMENTS
from integrations.mqtt_link import LinkHandlers, MqttLink, MqttLinkError
from integrations.mqtt_prices import PriceBoard, PricePublisher
from integrations.mqtt_retained import RetainedGroups
from integrations.mqtt_setpoints import SetpointPublisher
from integrations.mqtt_state import StatePublisher
from integrations.mqtt_status import LinkReport
from settings.mqtt_settings import MqttSettings
from tests.mqtt_price_plan import NOON, planned

KEEPALIVE_END_S = 45.0
SETPOINT = "ess.house.set_ess_power"


class _Flag:
    """Event whose ``wait`` moves the simulated clock."""

    def __init__(self, sim: "Sim") -> None:
        self._sim, self._is_set = sim, False

    def is_set(self) -> bool:
        return self._is_set

    def set(self) -> None:
        self._is_set = True

    def wait(self, timeout: float) -> bool:
        if not self._is_set:
            self._sim.advance(timeout)
        return self._is_set


class _Session:
    """Stands in for ``mqtt_link._Session``."""

    def __init__(self, sim: "Sim", will_topic: str | None) -> None:
        self.sim, self.will_topic = sim, will_topic
        self.lost = _Flag(sim)
        self.optional_refused = self.heartbeat_sent = self.served = self.timed_out = False
        self.answers = mqtt_link._Answers()
        self.quiet_since: float | None = None
        self.client = SimpleNamespace(is_connected=lambda: not self.lost.is_set(), on_publish=None)
        self.inbox: list[tuple[str, str, int | None, bool]] = []
        self.silent_since: float | None = None

    def open(self, topics, on_message, *, optional=()) -> None:
        if self.sim.is_frozen():
            self.sim.advance(10.0)
            raise MqttLinkError("antwortet nicht")
        self.sim.session = self
        for topic in ("earnie/info", "earnie/status"):
            if topic in topics and topic in self.sim.retained:
                payload = self.sim.retained[topic].encode()
                on_message(SimpleNamespace(retain=True, topic=topic, payload=payload))

    def publish(self, topic: str, payload: str, *, qos: int, retain: bool = False) -> int:
        if self.lost.is_set():
            raise MqttLinkError("Verbindung zum Broker verloren")
        self.sim.mid += 1
        self.inbox.append((topic, payload, self.sim.mid if qos else None, retain))
        if qos:
            self.answers.expect(self.sim.mid)
        elif self.client.on_publish:
            self.client.on_publish(None, None, self.sim.mid, None, None)
        return self.sim.mid

    def publish_retained(self, topic: str, payload: str) -> None:
        self.publish(topic, payload, qos=1, retain=True)

    def abort(self) -> None:
        self.sim.end_session(self, "abort")

    def close(self, *, status_topic: str | None = None) -> None:
        if status_topic is not None and not self.lost.is_set():
            self.publish(status_topic, "offline", qos=1, retain=True)
            self.sim.deliver()
        self.lost.set()


class Sim:
    """``stall``: ``silent`` (stores, confirms nothing) or ``frozen`` (nothing gets through)."""

    def __init__(self, monkeypatch, *, setpoints: bool = True) -> None:
        self.time = self.mid = 0
        self.retained: dict[str, str] = {}
        self.session: _Session | None = None
        self.stall: str | None = None
        self.events: list[tuple[float, Callable[[], None]]] = []
        self.on_message: Callable[[str, str], str | None] = lambda _topic, _text: None
        self.ends: Counter[str] = Counter()
        self.beats: list[float] = []
        self.setpoints_at: list[float] = []
        self.stale: dict[str, float] = {}
        self.worst: Counter[str] = Counter()
        self.most_losses = 0
        self.at_online: list[set[str]] = []
        self.run = 0
        self.rows: dict[str, dict] = {}
        self._documents: dict[str, str] = {}
        self._has_setpoints = setpoints
        clock = lambda: self.time  # noqa: E731
        self.prices_board = PriceBoard(clock=clock, now=lambda: NOON.astimezone(UTC) + timedelta(seconds=self.time))
        self.state_board = SimpleNamespace(version=0, documents=lambda: {n: {"v": self.run} for n in STATE_DOCUMENTS})
        self.groups = RetainedGroups(
            StatePublisher(self.state_board, clock=clock), PricePublisher(self.prices_board, clock=clock)
        )
        for publisher in self.groups._publishers:
            publisher.set_enabled(True)
        settings = MqttSettings(host="broker", port=1883)
        self.link = MqttLink(
            settings, "aaaa", "2.9.0", LinkHandlers(lambda _i: False, lambda *_r: None, lambda: None),
            LinkReport(settings),
            SetpointPublisher({}, load=lambda: self.rows, allowed=lambda _c: True, clock=clock), self.groups,
        )
        self.link._stop = _Flag(self)
        monkeypatch.setattr(mqtt_link, "RETAINED_WAIT_S", 0.0)
        monkeypatch.setattr(mqtt_link, "_Session", lambda _s, _i, *, will_topic: _Session(self, will_topic))
        self._cycle()
        self._beat()

    def at(self, moment: float, action: Callable[[], None]) -> None:
        self.events.append((moment, action))
        self.events.sort(key=lambda event: event[0])

    def play(self, until: float) -> None:
        self.at(until, self.link._stop.set)
        self.link._run()

    def is_frozen(self) -> bool:
        return self.stall == "frozen"

    # -- service

    def _cycle(self) -> None:
        self.run += 1
        self.state_board.version += 1
        self.prices_board.note(planned(NOON + timedelta(seconds=self.time)))
        if self._has_setpoints:
            self.rows[SETPOINT] = {"published_at": f"run {self.run}", "value": 1.0}
        self.at(self.time + 300.0, self._cycle)

    def _beat(self) -> None:
        with contextlib.suppress(MqttLinkError):
            self.link.send_heartbeat()
        self.at(self.time + 10.0, self._beat)

    # -- broker

    def begin_stall(self, kind: str) -> None:
        self.stall = kind

    def end_stall(self, restart: bool) -> None:
        self.stall = None
        if restart and self.session is not None:
            self.session.inbox.clear()
            self.end_session(self.session, "restart")

    def end_session(self, session: _Session, why: str) -> None:
        if session.lost.is_set():
            return
        self.ends[why] += 1
        session.lost.set()
        if session.will_topic is not None:
            self.retained[session.will_topic] = "offline"

    def deliver(self) -> None:
        session = self.session
        if session is None or session.lost.is_set() or self.is_frozen() or session.silent_since is not None:
            return
        while session.inbox and not session.lost.is_set():
            topic, text, mid, retain = session.inbox.pop(0)
            answer = self.on_message(topic, text)
            if answer == "hang":
                session.silent_since = self.time
                return
            if answer == "cut":
                self.end_session(session, "cut")
                return
            if answer == "late cut":
                self.at(self.time + 12.0, lambda: self.end_session(session, "cut"))
            self._store(topic, text, retain)
            if mid is not None and self.stall is None and answer is None and session.client.on_publish:
                session.client.on_publish(None, None, mid, None, None)

    def _store(self, topic: str, text: str, retain: bool) -> None:
        if topic == "earnie/heartbeat":
            self.beats.append(self.time)
        elif "/set/" in topic:
            self.setpoints_at.append(self.time)
        if retain and text:
            self.retained[topic] = text
            if topic == "earnie/status" and text == "online":
                self.at_online.append(self._outdated())
        elif retain:
            self.retained.pop(topic, None)

    def _check_keepalive(self) -> None:
        session = self.session
        if session is None or session.lost.is_set():
            return
        if not self.is_frozen() and session.silent_since is None:
            session.quiet_since = None
            return
        if session.quiet_since is None:
            session.quiet_since = self.time
        elif self.time - session.quiet_since >= KEEPALIVE_END_S:
            session.timed_out = True
            self.end_session(session, "keepalive")

    # -- clock

    def advance(self, seconds: float) -> None:
        end = self.time + seconds
        while self.events and self.events[0][0] <= end:
            moment, action = self.events.pop(0)
            self._move_to(max(moment, self.time))
            action()
        self._move_to(end)

    def _move_to(self, moment: float) -> None:
        passed, self.time = moment - self.time, moment
        self.deliver()
        self._check_keepalive()
        self._watch(passed)

    def _outdated(self) -> set[str]:
        wanted = {
            **{name: json.dumps({"v": self.run}, separators=(",", ":")) for name in STATE_DOCUMENTS},
            **self._price_texts(),
        }
        old = {"state"} if any(self._differs(name, wanted) for name in STATE_DOCUMENTS) else set()
        for direction in ("import", "export"):
            base = f"price/{direction}/active"
            is_online = self.retained.get(f"earnie/{base}/availability") == "online"
            if is_online and any(self._differs(f"{base}/{leaf}", wanted) for leaf in ("state", "attributes")):
                old.add("prices")
        return old

    def _price_texts(self) -> dict[str, str]:
        key = (self.prices_board.version, self.time // 900)
        if self._documents.get("key") != key:
            documents = self.prices_board.documents()
            self._documents = {name: mqtt_retained._text_of(value) for name, value in documents.items()}
            self._documents["key"] = key
        return self._documents

    def _differs(self, name: str, wanted: dict[str, str]) -> bool:
        return self.retained.get(f"earnie/{name}") != wanted.get(name)

    def _watch(self, passed: float) -> None:
        places = [place for publisher in self.groups._publishers for place in publisher._places]
        self.most_losses = max([self.most_losses, *(place.losses for place in places)])
        is_up = self.retained.get("earnie/status") == "online" and self.stall is None
        old = self._outdated() if is_up else set()
        for group in ("state", "prices"):
            self.stale[group] = self.stale.get(group, 0.0) + passed if group in old else 0.0
            self.worst[group] = max(self.worst[group], self.stale[group])

    def beat_gap(self, start: float, end: float) -> float:
        """Longest time without a heartbeat at the broker [s]."""
        times = [start, *(at for at in self.beats if start <= at <= end), end]
        return max(later - earlier for earlier, later in zip(times, times[1:]))
