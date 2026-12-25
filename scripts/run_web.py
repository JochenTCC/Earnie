#!/usr/bin/env python3
"""Start Earnie with the web UI and without Streamlit: one process, the daemon ``main.py``.

``EARNIE_UI=web`` makes ``scripts.run_streamlit`` (the container's command) end up here. The UI
listens on ``EARNIE_WEB_UI_PORT``, by default on the port Streamlit would use.
"""
from __future__ import annotations

import os
import runpy
from pathlib import Path

UI_ENV = "EARNIE_UI"
_MAIN = Path(__file__).resolve().parent.parent / "main.py"


def web_ui_selected() -> bool:
    """``EARNIE_UI``: ``web`` or ``streamlit`` (default), else an error."""
    raw = os.environ.get(UI_ENV, "").strip().lower()
    if raw not in ("", "streamlit", "web"):
        raise ValueError(f"{UI_ENV}: web oder streamlit erwartet (erhalten: {raw!r}).")
    return raw == "web"


def main() -> int:
    from runtime_store import bootstrap
    from runtime_store.dotenv_loader import load_app_dotenv
    from runtime_store.migration.gate import migration_blocks_normal_startup, plan_for_active_config
    from ui.streamlit_server import store_served_port, streamlit_port
    from ui.web.server import PORT_ENV

    load_app_dotenv(override=True)
    bootstrap.run()
    if migration_blocks_normal_startup(plan_for_active_config()):
        print(
            "Abbruch: Die Konfiguration muss zuerst migriert werden. Die Weboberfläche kann das noch "
            f"nicht: einmal mit {UI_ENV}=streamlit starten oder `python -m scripts.migrate_config`.",
            flush=True,
        )
        return 1
    if not os.environ.get(PORT_ENV, "").strip():
        os.environ[PORT_ENV] = str(streamlit_port())
    store_served_port(int(os.environ[PORT_ENV]))
    print(f"Weboberfläche ohne Streamlit auf Port {os.environ[PORT_ENV]}", flush=True)
    runpy.run_path(str(_MAIN), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
