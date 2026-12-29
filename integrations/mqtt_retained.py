"""Retained JSON documents on the MQTT broker: send, remove, give up (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from typing import Any, Callable, Protocol, TypeVar

from integrations import mqtt_contract as contract
from integrations.mqtt_state_places import DocumentGroup, Place, load_places, save_places

logger = logging.getLogger(__name__)

# [s]
CHECK_S = 5.0
CONFIRM_S = 10.0
LATE_CONFIRM_S = 30.0
RETRY_MIN_S = 30.0
RETRY_MAX_S = 900.0
SIGN_OFF_S = 2.0

Publish = Callable[[str, str], int]
T = TypeVar("T")


class MqttLinkError(RuntimeError):
    """The connection attempt failed or the connection is gone; the text is for the user."""


class DocumentSource(Protocol):
    """Documents by name: JSON object or plain text; ``version`` changes with their content."""

    version: int

    def documents(self) -> dict[str, Any]: ...


def switched_on(key: str) -> bool:
    """True when the loaded configuration publishes the documents of ``ehal.mqtt.<key>``."""
    import config
    from integrations.ehal_live import is_mqtt_backend
    from runtime_store.shadow.mode import is_shadow_mode

    if not is_mqtt_backend() or is_shadow_mode():
        return False
    block = config.get("EHAL_MQTT")
    return isinstance(block, dict) and block.get(key) is True


@dataclass
class _Batch:
    """Messages of one place (empty text: remove): ``unsent`` ones and those the broker has not confirmed."""

    place: Place
    unsent: list[tuple[str, str]]
    one_by_one: bool
    since: float
    is_early: bool = False
    in_silence: bool = False
    at_once: int = 1
    waiting: dict[int, tuple[str, str]] = field(default_factory=dict)
    is_sending: bool = False

    @property
    def is_unconfirmed(self) -> bool:
        return self.is_sending or bool(self.waiting)

    @property
    def is_open(self) -> bool:
        return bool(self.waiting or self.unsent)


@dataclass
class _Doubt:
    """``count``: silences that began although the broker had answered other messages before."""

    count: int = 0
    has_answered: bool = False
    is_early_refused: bool = False
    retry_at: float = 0.0


def _text_of(document: Any) -> str:
    if isinstance(document, str):
        return document
    return json.dumps(document, separators=(",", ":"), ensure_ascii=False)


def _place_of(exc: Exception) -> tuple[str, str, int]:
    last = traceback.extract_tb(exc.__traceback__)[-1]
    return type(exc).__name__, last.filename, last.lineno or 0


class RetainedPublisher:
    """Sends the changed documents of one group and removes them where they are no longer wanted."""

    def __init__(
        self,
        source: DocumentSource,
        group: DocumentGroup,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._board = source
        self._group = group
        self._clock = clock
        self._enabled = False
        self._places = load_places(group)
        self._current = Place(group, "", "")
        self._sent: dict[str, str] = {}
        self._batch: _Batch | None = None
        self._checked: tuple[float, int, bool] | None = None
        self._doubt = _Doubt()
        self._next = {"is_early": False, "in_silence": False}
        self._error: tuple[str, str, int] | None = None
        self._resend = threading.Event()
        self._confirmations: SimpleQueue[int] = SimpleQueue()

    # -- called by any thread

    def set_enabled(self, enabled: bool) -> None:
        """Whether the documents are published; a change also tries refusing brokers again."""
        if enabled != self._enabled:
            self._enabled = enabled
            self.try_again()

    def try_again(self) -> None:
        """Forget which broker has refused the documents."""
        for place in list(self._places):
            place.losses = 0
        self._doubt = _Doubt()

    def confirm(self, mid: int) -> None:
        """The broker confirmed a message."""
        self._confirmations.put(mid)

    def resend(self) -> None:
        """Send every document again."""
        self._resend.set()

    # -- called by the connection thread

    def connected(self, broker: str, base: str) -> None:
        """A new connection: nothing of the previous one is pending."""
        self._current = self._place(broker, base)
        self.drop()
        while self._next_confirmation() is not None:
            pass

    def connection_lost(self, *, is_cut: bool = True) -> bool:
        """Note a lost connection (``is_cut``: ended by the broker); True when it cut on a document."""
        return self._guarded(lambda: self._note_loss(is_cut), False)

    def broker_answered(self) -> None:
        """The broker confirmed any message of this connection."""
        self._doubt.has_answered = True

    def drop(self) -> None:
        """Forget what is on the way; every document is due again."""
        self._batch = None
        self._sent.clear()
        self._checked = None

    def pump(
        self, publish: Publish, *, served: bool, others: tuple["RetainedPublisher", ...] = ()
    ) -> None:
        """Send or remove what is due (``served``: heartbeat and setpoints are through)."""

        def pump() -> None:
            if self._pump(publish, served, others):
                self._error = None

        self._guarded(pump, None)

    def given_up(self) -> list[dict[str, Any]]:
        """Places at this broker where nothing is sent or removed any more."""
        found = []
        for place in self._places_here():
            wanted = self._is_wanted(place)
            if place.is_refused and not place.to_remove(wanted=wanted):
                left = place.topics_left(wanted=wanted)
                found.append(
                    {"kind": self._group.kind, "base_topic": place.base, "sending": wanted, "left": left}
                )
        return found

    def forget_place(self, broker: str, base: str) -> None:
        """Another Earnie owns the topics there now."""

        def forget() -> None:
            place = self._place(broker, base)
            if place.documents:
                place.documents = {}
                place.offline = set()
                save_places(self._group, self._places)

        self._guarded(forget, None)

    def sign_off(self, publish: Publish, timeout: float = SIGN_OFF_S) -> list[str]:
        """Remove the documents of this connection; returns the topics not confirmed in time."""
        return RetainedGroups(self).sign_off(publish, timeout)

    def start_sign_off(self) -> None:
        """Nothing new is sent any more, only removed."""
        self._guarded(self.drop, None)

    def continue_sign_off(self, publish: Publish) -> bool:
        """Send the next removals; True while some are not confirmed."""

        def remove() -> bool:
            self._book_confirmations()
            if self._continue_batch(publish):
                return True
            names = self._left_at_sign_off()
            if names:
                place = self._current
                offline = self._offline(place.availability_at_sign_off())
                removals = [(name, "") for name in names]
                at_once = 1 if place.is_refused else max(1, len(offline))
                self._start_batch(place, [*offline, *removals], publish, at_once=at_once)
            return bool(names)

        return self._guarded(remove, False)

    def topics_left(self) -> list[str]:
        """Topics a sign-off has not removed."""
        wanted = self._enabled and self._current.is_refused
        return self._current.topics_left(wanted=wanted, keeps_offline=self._enabled)

    @property
    def has_availability(self) -> bool:
        """True when a topic of the group says whether the others are valid."""
        return bool(self._group.availability)

    # -- helpers

    def _guarded(self, action: Callable[[], T], otherwise: T) -> T:
        try:
            return action()
        except MqttLinkError:
            raise
        except Exception as exc:  # noqa: BLE001 — logged; setpoints and other documents must go on
            place = _place_of(exc)
            if place != self._error:
                self._error = place
                logger.exception("MQTT: %s nicht gesendet", self._group.label)
            return otherwise

    def _note_loss(self, is_cut: bool) -> bool:
        self._book_confirmations()
        batch, self._batch = self._batch, None
        if batch is None or not batch.is_unconfirmed:
            return False
        if not is_cut or self._is_silent(batch):
            self._note_silence(batch)
            return False
        batch.place.losses += 1
        return True

    def _is_silent(self, batch: _Batch | None) -> bool:
        return (
            batch is not None
            and bool(batch.waiting)
            and self._clock() - batch.since > CONFIRM_S
        )

    def _note_silence(self, batch: _Batch) -> None:
        doubt = self._doubt
        if batch.is_early:
            doubt.is_early_refused = True
        if doubt.count == 0:
            doubt.count = 1
            logger.warning(
                "MQTT: Der Broker bestätigt %s nicht. Earnie versucht es weiter.", self._group.label
            )
        elif doubt.has_answered and not batch.in_silence:
            doubt.count += 1
            pause = RETRY_MIN_S * 2.0 ** min(doubt.count - 2, 10)
            doubt.retry_at = self._clock() + min(RETRY_MAX_S, pause)
        doubt.has_answered = False

    def _pump(
        self, publish: Publish, served: bool, others: tuple["RetainedPublisher", ...]
    ) -> bool:
        self._book_confirmations()
        self._end_silent_batch()
        if self._resend.is_set():
            self._resend.clear()
            self._sent.clear()
            self._checked = None
        if self._continue_batch(publish) or self._clock() < self._doubt.retry_at:
            return False
        is_early = not served

        def may_use(place: Place) -> bool:
            is_trusted = place is self._current and place.losses == 0
            if is_early and (not is_trusted or self._doubt.is_early_refused):
                return False
            is_clean = place.losses == 0 and (is_early or self._doubt.count == 0)
            return all(other.allows_beside(is_clean, is_early) for other in others)

        in_silence = any(other.is_silent() for other in others)
        self._next = {"is_early": is_early, "in_silence": in_silence}
        checked = self._send_changed(publish, may_use)
        if self._batch_is_open():
            return True
        return self._remove_next(publish, may_use) or checked

    def is_silent(self) -> bool:
        """True while a message waits longer than ``CONFIRM_S`` for the broker."""
        return self._is_silent(self._batch)

    def allows_beside(self, is_clean: bool, is_early: bool) -> bool:
        """True unless a loss or a silence could then not be assigned to one group."""
        if not self._batch_is_open() or self.is_silent():
            return True
        is_doubted = self._doubt.count > 0 and not is_early
        return is_clean and self._batch.place.losses == 0 and not is_doubted

    def _end_silent_batch(self) -> None:
        batch = self._batch
        if self._is_silent(batch) and self._clock() - batch.since > CONFIRM_S + LATE_CONFIRM_S:
            self.drop()
            self._note_silence(batch)

    def _place(self, broker: str, base: str) -> Place:
        for place in self._places:
            if (place.broker, place.base) == (broker, base):
                return place
        self._places = [*self._places, Place(self._group, broker, base)]
        return self._places[-1]

    def _places_here(self) -> list[Place]:
        others = [p for p in self._places if p is not self._current and p.broker == self._current.broker]
        return [self._current, *others]

    def _is_wanted(self, place: Place) -> bool:
        return self._enabled and place is self._current

    def _batch_is_open(self) -> bool:
        return self._batch is not None and self._batch.is_open

    def _continue_batch(self, publish: Publish) -> bool:
        batch = self._batch
        if batch is not None and not batch.waiting:
            self._send_batch(batch, publish)
        return self._batch_is_open()

    def _is_due(self) -> bool:
        now, version, enabled = self._clock(), self._board.version, self._enabled
        if self._checked is not None:
            at, *state = self._checked
            if state == [version, enabled] and now - at < CHECK_S:
                return False
        self._checked = (now, version, enabled)
        return True

    def _send_changed(self, publish: Publish, may_use: Callable[[Place], bool]) -> bool:
        place = self._current
        if not self._enabled or place.is_refused or not may_use(place):
            return False
        if not self._is_due():
            return False
        texts = {name: _text_of(document) for name, document in self._board.documents().items()}
        changed = {name: text for name, text in texts.items() if self._sent.get(name) != text}
        if set(changed) - set(place.documents):
            place.documents = {**dict.fromkeys(changed, False), **place.documents}
            save_places(self._group, self._places)
        changed.update({name: "" for name in place.stored() if name not in texts})
        messages = list(changed.items())
        if changed and (place.losses or self._doubt.count):
            messages = [*self._offline_first(place), *messages]
        self._start_batch(place, messages, publish)
        return True

    def _remove_next(self, publish: Publish, may_use: Callable[[Place], bool]) -> bool:
        for place in self._places_here():
            names = place.to_remove(wanted=self._is_wanted(place))
            if names and may_use(place):
                self._remove(place, names, publish)
                return True
        return False

    def _remove(self, place: Place, names: list[str], publish: Publish) -> None:
        messages = [*self._offline_first(place), *((name, "") for name in names)]
        self._start_batch(place, messages, publish)

    def _offline_first(self, place: Place) -> list[tuple[str, str]]:
        return self._offline(place.availability())

    @staticmethod
    def _offline(names: list[str]) -> list[tuple[str, str]]:
        return [(name, contract.OFFLINE) for name in names]

    def _left_at_sign_off(self) -> list[str]:
        place = self._current
        return place.to_remove(wanted=self._enabled and place.is_refused, keeps_offline=self._enabled)

    def _start_batch(
        self, place: Place, messages: list[tuple[str, str]], publish: Publish, *, at_once: int = 1
    ) -> None:
        one_by_one = place.losses > 0 or (self._doubt.count > 0 and not self._next["is_early"])
        self._batch = _Batch(
            place, messages, one_by_one=one_by_one, since=self._clock(), at_once=at_once, **self._next
        )
        self._send_batch(self._batch, publish)

    def _send_batch(self, batch: _Batch, publish: Publish) -> None:
        while batch.unsent:
            name, text = batch.unsent[0]
            batch.is_sending = True
            batch.place.sending(name)
            mid = publish(contract.document_topic(batch.place.base, name), text)
            batch.waiting[mid] = (name, text)
            batch.is_sending = False
            batch.since = self._clock()
            del batch.unsent[0]
            if batch.place is self._current:
                self._sent[name] = text
            batch.at_once -= 1
            if batch.one_by_one and batch.at_once <= 0:
                return

    def _next_confirmation(self) -> int | None:
        try:
            return self._confirmations.get_nowait()
        except Empty:
            return None

    def _book_confirmations(self) -> None:
        batch, booked = self._batch, False
        while (mid := self._next_confirmation()) is not None:
            if batch is not None and mid in batch.waiting:
                self._book(batch, *batch.waiting.pop(mid))
                booked = True
        if batch is None or not booked:
            return
        batch.since = self._clock()
        if not batch.is_open and not batch.place.is_refused:
            batch.place.losses = 0
        if not batch.is_open:
            self._doubt = _Doubt()
        save_places(self._group, self._places)

    @staticmethod
    def _book(batch: _Batch, name: str, text: str) -> None:
        batch.place.confirm(name, text)
        if any(later == name for later, _text in batch.waiting.values()):
            batch.place.sending(name)


class RetainedGroups:
    """Several groups on one connection; a refusal of one does not stop the others."""

    def __init__(self, *publishers: RetainedPublisher) -> None:
        self._publishers = publishers

    def try_again(self) -> None:
        """Forget which broker has refused documents."""
        for publisher in self._publishers:
            publisher.try_again()

    def confirm(self, mid: int) -> None:
        """The broker confirmed a message."""
        for publisher in self._publishers:
            publisher.confirm(mid)

    def resend(self) -> None:
        """Send every document again."""
        for publisher in self._publishers:
            publisher.resend()

    def connected(self, broker: str, base: str) -> None:
        """A new connection: nothing of the previous one is pending."""
        for publisher in self._publishers:
            publisher.connected(broker, base)

    def connection_lost(self, *, is_cut: bool = True) -> bool:
        """Note a lost connection (``is_cut``: ended by the broker); True when it cut on a document."""
        return any([publisher.connection_lost(is_cut=is_cut) for publisher in self._publishers])

    def broker_answered(self) -> None:
        """The broker confirmed any message of this connection."""
        for publisher in self._publishers:
            publisher.broker_answered()

    def drop(self) -> None:
        """Forget what is on the way; every document is due again."""
        for publisher in self._publishers:
            publisher.drop()

    def pump(self, publish: Publish, *, served: bool) -> None:
        """Send or remove what is due (``served``: heartbeat and setpoints are through)."""
        for publisher in self._publishers:
            others = tuple(other for other in self._publishers if other is not publisher)
            publisher.pump(publish, served=served, others=others)

    def given_up(self) -> list[dict[str, Any]]:
        """Places at this broker where nothing is sent or removed any more."""
        return [place for publisher in self._publishers for place in publisher.given_up()]

    def forget_place(self, broker: str, base: str) -> None:
        """Another Earnie owns the topics there now."""
        for publisher in self._publishers:
            publisher.forget_place(broker, base)

    def sign_off(self, publish: Publish, timeout: float = SIGN_OFF_S) -> list[str]:
        """Remove the documents of this connection; returns the topics not confirmed in time."""
        deadline = time.monotonic() + timeout
        publishers = sorted(self._publishers, key=lambda publisher: not publisher.has_availability)
        for publisher in publishers:
            publisher.start_sign_off()
        while publishers := [p for p in publishers if p.continue_sign_off(publish)]:
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        return [topic for publisher in publishers for topic in publisher.topics_left()]
