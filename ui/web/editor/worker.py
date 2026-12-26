"""The process that runs the editor pages (``python -m ui.web.editor.worker``).

Why not in the daemon: an editor saves files and then reloads ``config``, and a planning cycle may
be running there. It also needs 100 MB and more, which go back to the system when it ends.
``ui/web/editor/client.py`` starts it with the first page and ends it when nobody edits any more.

Requests and answers are frames on stdin and stdout; everything a page prints goes to stderr.
"""
from __future__ import annotations

import gzip
import importlib
import json
import logging
import os
import pickle
import struct
import sys
from collections import OrderedDict
from typing import Any, BinaryIO

PAGES = {
    "setup": "ui.pages.page_setup_assistant", "house_config": "ui.pages.page_house_config",
    "scenario_editor": "ui.pages.page_scenario_editor",
    "tariffs": "ui.pages.page_tariffs",
    "analysis": "ui.web.editor.analysis_page",
}
# `url_path` in ui/navigation.py, where one page sends the user to another -> page here.
LINKED_PAGES = {"tariffs": "tariffs"}
MAX_WINDOWS = 6
_LENGTH = struct.Struct(">Q")


def write_frame(stream: BinaryIO, value: Any) -> None:
    data = pickle.dumps(value)
    stream.write(_LENGTH.pack(len(data)) + data)
    stream.flush()


def read_frame(stream: BinaryIO) -> Any:
    """Raises ``EOFError`` when the other side has ended."""
    head = stream.read(_LENGTH.size)
    if len(head) < _LENGTH.size:
        raise EOFError
    data = stream.read(_LENGTH.unpack(head)[0])
    return pickle.loads(data)  # noqa: S301 - the other end is the parent or child process


class _Warnings(logging.Handler):
    """Log lines of a request, for the log of the daemon (this process has none of its own)."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[tuple[int, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append((record.levelno, self.format(record)))


class Worker:
    def __init__(self) -> None:
        from ui.web.editor import runtime

        self._runtime = runtime
        self._sessions: OrderedDict[str, Any] = OrderedDict()

    def _session(self, window: str) -> tuple[Any, bool]:
        known = window in self._sessions
        if not known:
            self._sessions[window] = self._runtime.Session()
        self._sessions.move_to_end(window)
        while len(self._sessions) > MAX_WINDOWS:
            self._sessions.popitem(last=False)
        return self._sessions[window], known

    def run(self, request: dict[str, Any]) -> bytes:
        """One run of the page as gzipped JSON."""
        page = PAGES[request["page"]]
        session, known = self._session(request["window"])
        session.headers = request["headers"]
        changes = request["changes"] if known else {}
        session.go = None
        tree = self._runtime.render(lambda: _render(page), session, changes)
        # Input for a session this process no longer has is lost; the browser says so.
        answer = {"tree": tree, "go": session.go, "lost": bool(request["changes"]) and not known}
        text = json.dumps(answer, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return gzip.compress(text.encode("utf-8"), compresslevel=5, mtime=0)

    def file(self, request: dict[str, Any]) -> str:
        session, known = self._session(request["window"])
        if not known:
            raise ValueError("Die Sitzung ist abgelaufen. Bitte die Datei noch einmal auswählen.")
        file = self._runtime.UploadedFile(request["name"], request["data"])
        session.files[file.file_id] = file
        while len(session.files) > 4:
            session.files.popitem(last=False)
        return file.file_id

    def component(self, request: dict[str, Any]) -> str:
        return self._runtime.component_file(request["name"], request["part"])


def _render(page: str) -> None:
    """What ``app.py`` does around every run of a page."""
    import config
    from runtime_store.dotenv_io import require_loxone_credentials_for_config
    from ui.flash import render_flash_notices
    from ui.frontend import st
    from ui.navigation import _NAV_PAGES_SESSION_KEY

    st.session_state[_NAV_PAGES_SESSION_KEY] = dict(LINKED_PAGES)
    render_flash_notices()
    config.reinit_config(require_loxone_credentials=require_loxone_credentials_for_config())
    importlib.import_module(page).render()


def _prepare() -> None:
    """Our ``st``, ``altair`` and ``go`` in place of the packages, before the first page module is imported."""
    from ui import frontend
    from ui.web.editor import altair
    from ui.web.editor.runtime import streamlit_module

    loaded = sorted({"streamlit", "plotly", "altair"} & set(sys.modules))
    if loaded:
        raise RuntimeError(f"Already loaded in the editor process: {loaded}")
    module = streamlit_module()
    sys.modules["streamlit"] = module
    sys.modules["altair"] = altair  # Earnie-TarEd draws its price curves with it
    sys.modules["plotly"] = None  # an import that goes past ui.frontend fails here
    frontend.select_web(editor_st=module)
    from ui.mode_selector import set_missing_modes  # takes `st`

    set_missing_modes({"scenario_explorer", "price_forecast"})


def _offer_to_the_oom_killer() -> None:
    """When memory runs out, Linux ends this process and not the daemon that controls the plant."""
    if sys.platform == "linux":
        with open("/proc/self/oom_score_adj", "w", encoding="ascii") as file:
            file.write("800")


def _load_config() -> None:
    from runtime_store.config_load import load_config_for_ui

    _config, error = load_config_for_ui()
    if error is not None:
        raise ValueError(f"Die Konfiguration kann nicht geladen werden: {error}")


def _answer(worker: Worker, request: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"result": getattr(worker, request["do"])(request)}
    except (ValueError, OSError) as exc:
        return {"error": str(exc)}
    except Exception:  # noqa: BLE001 - logged by the daemon, shown as an internal error
        logging.getLogger(__name__).exception("Editor request failed")
        return {"failed": True}


def main() -> int:
    from ui.web.server import _return_free_memory

    requests, answers = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())  # a print must not end up between the frames
    _offer_to_the_oom_killer()
    _prepare()
    collected = _Warnings()
    logging.getLogger().addHandler(collected)
    try:
        _load_config()
    except ValueError as exc:
        write_frame(answers, {"error": str(exc), "log": collected.lines})
        return 1
    worker = Worker()
    write_frame(answers, {"result": "ready", "log": collected.lines})
    while True:
        try:
            request = read_frame(requests)
        except EOFError:
            return 0  # the daemon has ended, or nobody edits any more
        collected.lines = []
        write_frame(answers, {**_answer(worker, request), "log": collected.lines})
        _return_free_memory()


if __name__ == "__main__":
    raise SystemExit(main())
