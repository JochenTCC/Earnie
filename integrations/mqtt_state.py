"""State and plan of Earnie on the MQTT broker (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable
from zoneinfo import ZoneInfo

from ehal.validate import validate_mqtt_state
from integrations.mqtt_retained import RetainedPublisher, switched_on
from integrations.mqtt_state_payload import build_savings, documents_of_run, iso
from integrations.mqtt_state_places import STATE_GROUP
from integrations.openems_setpoint_hold import MAX_HOLD_SEC

RUN_OK = "ok"
RUN_ABORTED = "aborted"
RUN_FAILED = "failed"

_ERRORS = frozenset({"run_failed", "run_aborted", "plan_outdated", "no_run"})
_RESULT_PROBLEMS = {RUN_FAILED: "run_failed", RUN_ABORTED: "run_aborted"}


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


def note_cycle(run: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """Take over decision and plan of the run in progress when they are published."""
    if switched_on("publish_state"):
        BOARD.note_documents(*documents_of_run(run, snapshot))


class StatePublisher(RetainedPublisher):
    """Publisher of state and plan."""

    def __init__(self, board: StateBoard, *, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(board, STATE_GROUP, clock=clock)
