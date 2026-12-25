"""The web server while the configuration cannot be used: one page, no daemon, no ``import config``.

``scripts/run_web.py`` starts it instead of ``main.py`` when a migration is pending
(``ui/web/migration.py``) or the configuration does not load (``ui/web/config_error.py``). Every way
out ends with a restart of the process, which then decides anew.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from runtime_store.config_write import consume_restore_notice
from ui.doc_links import MANUAL_URL
from ui.truth_banner import OFFICIAL_REPO_URL, SITE_URL
from ui.web.server import MAX_UPLOAD_BYTES, Handler, WebServer

_BOOT = f"{time.time_ns()}"
_REFRESH_SEC = 60
_restored: str | None = None


def restore_notice() -> str | None:
    """An interrupted migration or import was undone at the start; kept for every window."""
    global _restored
    _restored = consume_restore_notice() or _restored
    return _restored


def _meta(page_name: str) -> dict[str, Any]:
    return {
        "boot": _BOOT,
        "pages": [page_name],
        "start_page": page_name,
        "status_sec": _REFRESH_SEC,
        "charts_sec": _REFRESH_SEC,
        "attribution": None,
        "sponsor": None,
        "links": {
            "Benutzer-Handbuch": MANUAL_URL,
            "Website": SITE_URL,
            "Fehler melden": f"{OFFICIAL_REPO_URL}/issues",
        },
    }


def create_server(
    port: int,
    page_name: str,
    page: Callable[[], dict[str, Any]],
    actions: dict[str, Callable[[bytes], Any]],
    files: dict[str, Callable[[], tuple[str, bytes]]] | None = None,
    *,
    host: str = "0.0.0.0",
) -> WebServer:
    """Serves ``page`` as ``/api/<page_name>/page``; every other address of Earnie answers 503."""
    answers = {"/api/meta": lambda: _meta(page_name), f"/api/{page_name}/page": page}
    refusal = "Die Konfiguration kann noch nicht verwendet werden. Bitte die Seite neu laden."

    class SetupHandler(Handler):
        def _answer(self, path: str, params: dict[str, str]) -> None:
            if files and path in files:
                self._send_built_file(files[path])
            elif path in answers:
                self._guarded(lambda: self.builder.run(self._request(params), answers[path]))
            else:
                self._error(503, refusal)

        def _write(self, path: str) -> None:
            if path not in actions:
                self._error(503, refusal)
                return
            raw = self._read_body(MAX_UPLOAD_BYTES)
            if raw is not None:
                self._guarded(lambda: self.builder.run(self._request({}), lambda: actions[path](raw)))

    return WebServer(port, host, handler=SetupHandler)
