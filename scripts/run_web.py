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
    """The UI of the development switch, else ``EARNIE_UI``: ``web`` or ``streamlit`` (default)."""
    from runtime_store.ui_variant import WEB, chosen_variant

    if (chosen := chosen_variant()) is not None:
        return chosen == WEB
    raw = os.environ.get(UI_ENV, "").strip().lower()
    if raw not in ("", "streamlit", "web"):
        raise ValueError(f"{UI_ENV}: web oder streamlit erwartet (erhalten: {raw!r}).")
    return raw == "web"


def _problem() -> tuple[str, str] | None:
    """Why ``main.py`` cannot start: ``("migration", "")`` or ``("error", <German text>)``."""
    from runtime_store import bootstrap
    from runtime_store.config_load import load_config_for_ui
    from runtime_store.migration.gate import migration_blocks_normal_startup, plan_for_active_config
    from runtime_store.shadow.hooks import shadow_migration_mode_refusal

    try:
        bootstrap.run_or_raise()
        plan = plan_for_active_config()
    except ValueError as exc:  # a file that is no valid JSON
        return "error", str(exc)
    refusal = shadow_migration_mode_refusal(plan)
    if refusal:
        print(f"Abbruch (Shadow): {refusal}", flush=True)
        raise SystemExit(1)
    if migration_blocks_normal_startup(plan):
        return "migration", ""
    _config, error = load_config_for_ui()
    return None if error is None else ("error", error)


def _serve_setup(problem: tuple[str, str], port: int) -> None:
    """Only the page for this problem; it ends with a restart of the process."""
    import logging

    import logger_config
    from runtime_store.persist_paths import log_file
    from ui.web import config_error, migration

    logger_config.setup_logging(log_file=log_file(), level=logging.INFO)
    kind, text = problem
    if kind == "migration":
        logging.warning("Konfigurations-Migration steht aus, main.py startet danach (Weboberfläche: Port %s)", port)
        server = migration.create_server(port)
    else:
        logging.error("Konfigurationsfehler, main.py startet nicht (Weboberfläche: Port %s): %s", port, text)
        server = config_error.create_server(port, text)
    server.serve_forever()


def main() -> int:
    from runtime_store.dotenv_loader import load_app_dotenv
    from ui import frontend
    from ui.streamlit_server import setup_port, store_served_port, streamlit_port
    from ui.web.server import PORT_ENV

    load_app_dotenv(override=True)
    frontend.select_web()  # before the first page module
    problem = _problem()
    if not os.environ.get(PORT_ENV, "").strip():
        # The port stays in the environment: after a restart the browser finds Earnie there again.
        os.environ[PORT_ENV] = str(setup_port() if problem else streamlit_port())
    port = int(os.environ[PORT_ENV])
    store_served_port(port)
    if problem:
        _serve_setup(problem, port)
        return 0
    print(f"Weboberfläche ohne Streamlit auf Port {port}", flush=True)
    runpy.run_path(str(_MAIN), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
