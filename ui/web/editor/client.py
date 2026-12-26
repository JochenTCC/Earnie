"""The daemon's side of the editor process: start it, ask it, end it when it is idle."""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from typing import Any

from runtime_store.main_daemon import project_root
from ui.web.editor.worker import PAGES, read_frame, write_frame

logger = logging.getLogger(__name__)

IDLE_SEC = 15 * 60
RUN_LIMIT_SEC = 5 * 60
_MAX_CHANGES = 200


class EditorProcess:
    """One request at a time; several windows wait for each other."""

    def __init__(self, *, idle_sec: float = IDLE_SEC) -> None:
        self._idle_sec = idle_sec
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._idle: threading.Timer | None = None

    def ask(self, request: dict[str, Any]) -> Any:
        with self._lock:
            if self._idle is not None:
                self._idle.cancel()
            try:
                process = self._running()
                write_frame(process.stdin, request)
                return self._answer(process)
            finally:
                self._idle = threading.Timer(self._idle_sec, self.stop)
                self._idle.daemon = True
                self._idle.start()

    def stop(self) -> None:
        with self._lock:
            self._end()

    @property
    def pid(self) -> int | None:
        return None if self._process is None else self._process.pid

    def _running(self) -> subprocess.Popen:
        if self._process is not None and self._process.poll() is not None:
            self._end()  # ended by itself since the last request
        if self._process is None:
            self._process = subprocess.Popen(
                [sys.executable, "-m", "ui.web.editor.worker"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=project_root(),
            )
            self._answer(self._process)  # ready, or why the configuration does not load
        return self._process

    def _answer(self, process: subprocess.Popen) -> Any:
        limit = threading.Timer(RUN_LIMIT_SEC, process.kill)
        limit.daemon = True
        limit.start()
        try:
            answer = read_frame(process.stdout)
        except EOFError:
            code = process.wait()
            self._end()
            logger.error("Editor process ended with exit code %s", code)
            raise ValueError(
                "Der Editor ist abgebrochen (zu wenig Speicher oder ein Fehler, Details im Log). "
                "Bitte die Seite neu öffnen und die letzte Eingabe prüfen."
            ) from None
        finally:
            limit.cancel()
        for level, line in answer["log"]:
            logger.log(level, "%s", line)
        if "error" in answer:
            raise ValueError(answer["error"])
        if "failed" in answer:
            raise RuntimeError("Editor request failed, see the log lines above.")
        return answer["result"]

    def _end(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        for stream in (process.stdin, process.stdout):
            try:
                stream.close()  # the worker reads the end of its input and leaves
            except OSError:
                pass  # it is gone already
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


editor = EditorProcess()


def _window(body: dict[str, Any]) -> str:
    window = body.get("window")
    if not isinstance(window, str) or not 8 <= len(window) <= 64:
        raise ValueError("Kennung des Fensters fehlt.")
    return window


def _object(raw: bytes) -> dict[str, Any]:
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("Eingabe ist kein JSON-Objekt.")
    return body


def run(raw: bytes, headers: dict[str, str]) -> bytes:
    """One run of an editor page with the changes of the browser; gzipped JSON."""
    body = _object(raw)
    page, changes = body.get("page"), body.get("changes", {})
    if page not in PAGES:
        raise ValueError("Unbekannte Seite.")
    if not isinstance(changes, dict) or len(changes) > _MAX_CHANGES:
        raise ValueError("Ungültige Eingaben.")
    return editor.ask({"do": "run", "page": page, "window": _window(body), "changes": changes, "headers": headers})


def store_file(raw: bytes) -> dict[str, str]:
    """A line of JSON (window, name) followed by the bytes of the file."""
    head, _newline, data = raw.partition(b"\n")
    body = _object(head)
    name = body.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("Dateiname fehlt.")
    return {"file": editor.ask({"do": "file", "window": _window(body), "name": name, "data": data})}


def component(name: str, part: str) -> str:
    return editor.ask({"do": "component", "name": name, "part": part})
