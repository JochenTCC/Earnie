"""State and plan of Earnie on the MQTT broker (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from queue import Empty, SimpleQueue
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ehal.validate import validate_mqtt_state
from integrations import mqtt_contract as contract
from integrations.mqtt_state_payload import build_savings, documents_of_run, iso
from integrations.mqtt_state_places import Place, load_places, save_places
from integrations.openems_setpoint_hold import MAX_HOLD_SEC

logger = logging.getLogger(__name__)

RUN_OK = "ok"
RUN_ABORTED = "aborted"
RUN_FAILED = "failed"
# [s]
CHECK_S = 5.0
SIGN_OFF_S = 2.0

_ERRORS = frozenset({"run_failed", "run_aborted", "plan_outdated", "no_run"})
_RESULT_PROBLEMS = {RUN_FAILED: "run_failed", RUN_ABORTED: "run_aborted"}

Publish = Callable[[str, str], int]


def _mode() -> str:
    import config
    from integrations.ehal_live_release import mqtt_unconfirmed, silent_now

    if mqtt_unconfirmed() or config.awaits_mqtt_confirmation():
        return "awaiting_confirmation"
    return "silent" if silent_now() else "controlling"


def _planning_zone() -> tzinfo:
    import config

    return ZoneInfo(config.get_planning_timezone())


def _setpoint_failed() -> bool:
    from integrations.ehal_live import load_write_error

    return load_write_error() is not None


@dataclass(frozen=True)
class _RunDocuments:
    decision: dict[str, Any]
    plan: dict[str, Any] | str
    created_at: datetime
    seen: float


class StateBoard:
    """What the runs of this process decided; nothing from before its start."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        zone: Callable[[], tzinfo] = _planning_zone,
        mode: Callable[[], str] = _mode,
        setpoint_failed: Callable[[], bool] = _setpoint_failed,
        savings: Callable[[datetime], dict[str, Any]] = build_savings,
    ) -> None:
        self._clock, self._now, self._zone = clock, now, zone
        self._mode, self._setpoint_failed, self._savings = mode, setpoint_failed, savings
        self._lock = threading.Lock()
        self._started = clock()
        self._documents: _RunDocuments | None = None
        self._new_documents = False
        self._last_run: tuple[str, datetime] | None = None
        self._last_success_at: datetime | None = None
        self._savings_document: dict[str, Any] | None = None
        self.version = 0

    # -- called by the main thread

    def run_started(self) -> None:
        """A run begins; its documents are not there yet."""
        with self._lock:
            self._new_documents = False

    def note_documents(self, decision: dict[str, Any], plan: dict[str, Any] | str) -> None:
        """Decision and plan of the run in progress; raises when a document breaks its schema."""
        documents = _RunDocuments(decision, plan, self._now(), self._clock())
        for kind in ("decision", "plan"):
            json.dumps(self._run_document(documents, kind, "current", None), allow_nan=False)
        with self._lock:
            self._documents = documents
            self._new_documents = True

    def run_ended(self, result: str) -> None:
        """Result ``RUN_*`` of the run; a complete run without documents withdraws the older ones."""
        with self._lock:
            finished_at = self._now()
            self._last_run = (result, finished_at)
            if result == RUN_OK:
                self._last_success_at = finished_at
                if not self._new_documents:
                    self._documents = None
            self._savings_document = None
            self.version += 1

    # -- called by the connection thread

    def documents(self) -> dict[str, dict[str, Any]]:
        """Every document of ``STATE_DOCUMENTS`` as it is valid now."""
        with self._lock:
            status, reason = self._validity()
            plan = self._run_document(self._documents, "plan", status, reason)
            return {
                "plan": plan,
                "state/decision": self._run_document(self._documents, "decision", status, reason),
                "state/run": self._run_state(plan),
                "state/savings": self._current_savings(),
            }

    def _last_result(self) -> str | None:
        return None if self._last_run is None else self._last_run[0]

    def _validity(self) -> tuple[str, str | None]:
        if self._documents is None:
            return "none", "starting" if self._last_success_at is None else "not_available"
        result = self._last_result()
        if self._clock() - self._documents.seen > MAX_HOLD_SEC:
            return "outdated", "too_old"
        if result in _RESULT_PROBLEMS:
            return "outdated", _RESULT_PROBLEMS[result]
        return "current", None

    def _local(self, moment: datetime) -> str:
        return iso(moment.astimezone(self._zone()))

    def _run_document(
        self, documents: _RunDocuments | None, kind: str, status: str, reason: str | None
    ) -> dict[str, Any]:
        content = getattr(documents, kind, None)
        if isinstance(content, str):
            status, reason = "none", content
        document = {"schema": f"earnie/{kind}/1", "status": status, "reason": reason}
        if documents is not None and isinstance(content, dict):
            valid_until = documents.created_at + timedelta(seconds=MAX_HOLD_SEC)
            document["created_at"] = self._local(documents.created_at)
            document["valid_until"] = self._local(valid_until)
            document.update(content)
        return validate_mqtt_state(f"mqtt_{kind}", document)

    def _run_state(self, plan: dict[str, Any]) -> dict[str, Any]:
        mode = self._mode()
        problems = self._problems(plan, controlling=mode == "controlling")
        health = "ok"
        if _ERRORS.intersection(problems):
            health = "error"
        elif problems:
            health = "warning"
        elif self._last_run is None:
            health = "starting"
        return {
            "schema": "earnie/run/1",
            "health": health,
            "problems": problems,
            "mode": mode,
            "plan": plan["status"],
            "last_run": None
            if self._last_run is None
            else {"result": self._last_run[0], "finished_at": self._local(self._last_run[1])},
            "last_success_at": None
            if self._last_success_at is None
            else self._local(self._last_success_at),
        }

    def _problems(self, plan: dict[str, Any], *, controlling: bool) -> list[str]:
        problems = []
        result = self._last_result()
        if result in _RESULT_PROBLEMS:
            problems.append(_RESULT_PROBLEMS[result])
        if self._last_run is None and self._clock() - self._started > MAX_HOLD_SEC:
            problems.append("no_run")
        if plan["reason"] == "too_old":
            problems.append("plan_outdated")
        if plan["reason"] in ("no_solution", "not_available"):
            problems.append("no_plan")
        if controlling and self._last_run is not None and self._setpoint_failed():
            problems.append("setpoint_failed")
        return problems

    def _current_savings(self) -> dict[str, Any]:
        now = self._now().astimezone(self._zone())
        if self._savings_document is None:
            self._savings_document = self._savings(now)
        document = self._savings_document
        today = document["today"]
        if today is not None and now >= datetime.fromisoformat(today["until"]):
            return {**document, "today": None}
        return document


BOARD = StateBoard()


def state_wanted() -> bool:
    """True when the loaded configuration publishes state and plan."""
    import config
    from integrations.ehal_live import is_mqtt_backend
    from runtime_store.shadow.mode import is_shadow_mode

    if not is_mqtt_backend() or is_shadow_mode():
        return False
    block = config.get("EHAL_MQTT")
    return isinstance(block, dict) and block.get("publish_state") is True


def note_cycle(run: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """Take over decision and plan of the run in progress when they are published."""
    if state_wanted():
        BOARD.note_documents(*documents_of_run(run, snapshot))


@dataclass
class _Batch:
    """Messages of one place: ``unsent`` ones and those that wait for the confirmation of the broker."""

    place: Place
    removes: bool
    unsent: dict[str, str]
    one_by_one: bool
    waiting: dict[int, str] = field(default_factory=dict)
    is_sending: bool = False

    @property
    def is_unconfirmed(self) -> bool:
        return self.is_sending or bool(self.waiting)

    @property
    def is_open(self) -> bool:
        return bool(self.waiting or self.unsent)


class StatePublisher:
    """Sends the changed documents and removes them where they are no longer wanted."""

    def __init__(self, board: StateBoard, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._board = board
        self._clock = clock
        self._enabled = False
        self._places = load_places()
        self._current = Place("", "")
        self._sent: dict[str, str] = {}
        self._batch: _Batch | None = None
        self._checked: tuple[float, int, bool] | None = None
        self._resend = threading.Event()
        self._confirmations: SimpleQueue[int] = SimpleQueue()

    # -- called by any thread

    def set_enabled(self, enabled: bool) -> None:
        """Whether state and plan are published; a change also tries refusing brokers again."""
        if enabled != self._enabled:
            self._enabled = enabled
            self.try_again()

    def try_again(self) -> None:
        """Forget which broker has refused state and plan."""
        for place in list(self._places):
            place.losses = 0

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
        self._batch = None
        self._sent.clear()
        self._checked = None
        while self._next_confirmation() is not None:
            pass

    def connection_lost(self) -> bool:
        """Note a connection that ended on its own; True when a document was unconfirmed."""
        self._book_confirmations()
        batch, self._batch = self._batch, None
        if batch is None or not batch.is_unconfirmed:
            return False
        batch.place.losses += 1
        return True

    def pump(self, publish: Publish, *, served: bool) -> bool:
        """Send or remove what is due (``served``: heartbeat and setpoints are through); False if nothing."""
        self._book_confirmations()
        if self._resend.is_set():
            self._resend.clear()
            self._sent.clear()
            self._checked = None
        if self._continue_batch(publish):
            return False
        checked = self._send_changed(publish, served)
        if self._batch_is_open():
            return True
        return self._remove_next(publish, served) or checked

    def given_up(self) -> list[dict[str, Any]]:
        """Places at this broker where nothing is sent or removed any more."""
        found = []
        for place in self._places_here():
            wanted = self._is_wanted(place)
            if place.is_refused and not place.to_remove(wanted=wanted):
                left = place.topics_left(wanted=wanted)
                found.append({"base_topic": place.base, "sending": wanted, "left": left})
        return found

    def forget_place(self, broker: str, base: str) -> None:
        """Another Earnie owns the topics there now."""
        place = self._place(broker, base)
        if place.documents:
            place.documents = {}
            save_places(self._places)

    def sign_off(self, publish: Publish, timeout: float = SIGN_OFF_S) -> list[str]:
        """Remove the documents of this connection; returns the topics not confirmed in time."""
        place = self._current
        wanted = self._enabled and place.is_refused
        deadline = time.monotonic() + timeout
        while self._continue_batch(publish) or place.to_remove(wanted=wanted):
            if time.monotonic() >= deadline:
                return place.topics_left(wanted=wanted)
            if not self._batch_is_open():
                self._remove(place, place.to_remove(wanted=wanted), publish)
            time.sleep(0.02)
            self._book_confirmations()
        return []

    # -- helpers

    def _place(self, broker: str, base: str) -> Place:
        for place in self._places:
            if (place.broker, place.base) == (broker, base):
                return place
        self._places = [*self._places, Place(broker, base)]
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

    def _may_use(self, place: Place, served: bool) -> bool:
        return served or (place is self._current and place.losses == 0)

    def _send_changed(self, publish: Publish, served: bool) -> bool:
        place = self._current
        if not self._enabled or place.is_refused or not self._may_use(place, served):
            return False
        if not self._is_due():
            return False
        changed = {}
        for name, document in self._board.documents().items():
            payload = json.dumps(document, separators=(",", ":"), ensure_ascii=False)
            if self._sent.get(name) != payload:
                changed[name] = payload
        if set(changed) - set(place.documents):
            place.documents = {**dict.fromkeys(changed, False), **place.documents}
            save_places(self._places)
        self._start_batch(place, changed, publish, removes=False)
        return True

    def _remove_next(self, publish: Publish, served: bool) -> bool:
        for place in self._places_here():
            names = place.to_remove(wanted=self._is_wanted(place))
            if names and self._may_use(place, served):
                self._remove(place, names, publish)
                return True
        return False

    def _remove(self, place: Place, names: list[str], publish: Publish) -> None:
        if place is self._current:
            self._sent.clear()
        self._start_batch(place, dict.fromkeys(names, ""), publish, removes=True)

    def _start_batch(
        self, place: Place, payloads: dict[str, str], publish: Publish, *, removes: bool
    ) -> None:
        self._batch = _Batch(place, removes, dict(payloads), one_by_one=place.losses > 0)
        self._send_batch(self._batch, publish)

    def _send_batch(self, batch: _Batch, publish: Publish) -> None:
        for name, payload in list(batch.unsent.items()):
            batch.is_sending = True
            batch.waiting[publish(contract.state_topic(batch.place.base, name), payload)] = name
            batch.is_sending = False
            del batch.unsent[name]
            if not batch.removes:
                self._sent[name] = payload
            if batch.one_by_one:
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
                self._book(batch, batch.waiting.pop(mid))
                booked = True
        if batch is None or not booked:
            return
        if not batch.is_open and not batch.place.is_refused:
            batch.place.losses = 0
        save_places(self._places)

    @staticmethod
    def _book(batch: _Batch, name: str) -> None:
        if batch.removes:
            batch.place.documents.pop(name, None)
        else:
            batch.place.documents[name] = True
