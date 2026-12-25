"""Page for a configuration that does not load: why, the config pack in and out, restart.

As in ``app.py``, the pack import stays usable. Without this page the process would only end and
the browser of a box without Streamlit would show nothing.
"""
from __future__ import annotations

from typing import Any

from ui.config_pack import PACK_CAPTION
from ui.pages.page_config_migration import LOG_EMPTY, read_log_tail
from ui.web import pack, setup_mode
from ui.web.restart import RESTARTING, restart_soon
from ui.web.server import WebServer

PAGE = "config_error"


def page(message: str) -> dict[str, Any]:
    log_text, log_note = read_log_tail()
    return {
        "restored": setup_mode.restore_notice(),
        "error": f"Die Konfiguration kann nicht geladen werden: {message}",
        "hint": (
            "Korrigieren Sie die Konfigurationsdateien und starten Sie Earnie neu, oder laden Sie unten ein "
            "gültiges Config-Paket (ZIP). Bis dahin plant und steuert Earnie nichts."
        ),
        "pack": PACK_CAPTION,
        "log": {"text": log_text or None, "note": log_note or (None if log_text else LOG_EMPTY)},
    }


def _restart(_raw: bytes) -> dict[str, Any]:
    restart_soon()
    return {"message": RESTARTING, "restarting": True}


def create_server(port: int, message: str, **options: Any) -> WebServer:
    return setup_mode.create_server(
        port, PAGE, lambda: page(message),
        {"/api/backup/import": pack.import_config, "/api/restart": _restart},
        {"/api/backup/config.zip": pack.config_zip},
        **options,
    )
