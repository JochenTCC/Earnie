#!/usr/bin/env python3
"""Startet Streamlit mit Port aus config.json (ui.streamlit_port)."""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Streamlit-Cockpit starten (Port: ui.streamlit_port in config.json)"
    )
    parser.add_argument(
        "extra",
        nargs=argparse.REMAINDER,
        help="Zusätzliche streamlit-Argumente nach --",
    )
    return parser.parse_args(argv)


def _streamlit_argv(port: int, extra: list[str]) -> list[str]:
    if extra and extra[0] == "--":
        extra = extra[1:]
    argv = [
        "streamlit",
        "run",
        str(_APP_PATH),
        "--server.port",
        str(port),
        "--server.address",
        "0.0.0.0",
        *extra,
    ]
    return _with_ingress_base_url_path(argv)


def _has_base_url_path_flag(argv: list[str]) -> bool:
    for item in argv:
        if item == "--server.baseUrlPath" or item.startswith("--server.baseUrlPath="):
            return True
    return False


def _with_ingress_base_url_path(argv: list[str]) -> list[str]:
    """Apply Streamlit baseUrlPath when the add-on entrypoint exported it.

    Home Assistant Ingress strips the entry path before the request reaches the
    add-on. Packaging ``run.sh`` therefore puts nginx in front (re-attaches the
    path) and sets ``EARNIE_STREAMLIT_BASE_URL_PATH``. Auto-detecting the path
    here without nginx made both Ingress and bare ``:8501`` return Not Found.
    """
    if _has_base_url_path_flag(argv):
        return argv
    import os

    base = (os.environ.get("EARNIE_STREAMLIT_BASE_URL_PATH") or "").strip().lstrip("/")
    if not base:
        return argv
    flag = f"--server.baseUrlPath={base}"
    print(f"Streamlit Ingress baseUrlPath={base}", flush=True)
    return [*argv, flag]


def _run_streamlit_cli(argv: list[str]) -> int:
    """Streamlit im aktuellen Prozess starten (kompatibel mit VS-Code-Debugger)."""
    from streamlit.web import cli as stcli

    sys.argv = argv
    try:
        stcli.main()
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 1
    return 0


def _maybe_auto_start_main() -> None:
    """When EARNIE_AUTO_START_MAIN=1, start main.py if not already running."""
    from runtime_store.main_daemon import DaemonError, maybe_auto_start

    try:
        started = maybe_auto_start()
    except DaemonError as exc:
        print(f"Warnung: Auto-Start von main.py fehlgeschlagen: {exc}", flush=True)
        return
    if started is not None and started.state == "running":
        print(
            f"main.py Auto-Start OK (PID {started.pid})",
            flush=True,
        )


def main(argv: list[str] | None = None) -> int:
    from runtime_store import bootstrap
    from runtime_store.config_load import load_config_or_exit
    from runtime_store.dotenv_loader import load_app_dotenv
    from runtime_store.migration.gate import (
        migration_blocks_normal_startup,
        plan_for_active_config,
    )
    from runtime_store.shadow.hooks import shadow_migration_mode_refusal

    load_app_dotenv(override=True)
    from scripts import run_web

    if run_web.web_ui_selected():
        return run_web.main()
    if importlib.util.find_spec("streamlit") is None:
        print(
            f"Abbruch: Dieses Image enthält kein Streamlit. {run_web.UI_ENV}=web setzen oder das Image mit Streamlit verwenden.",
            flush=True,
        )
        return 1
    bootstrap.run()

    plan = plan_for_active_config()
    migration_mode = migration_blocks_normal_startup(plan)
    refusal = shadow_migration_mode_refusal(plan)
    if refusal:
        print(f"Abbruch (Shadow): {refusal}", flush=True)
        return 1

    if not migration_mode:
        load_config_or_exit()

    import logger_config
    from ui.streamlit_server import store_served_port, streamlit_port

    logger_config.configure_utf8_stdio()

    args = _parse_args(argv)
    port = streamlit_port(require_config=not migration_mode)
    store_served_port(port)
    print(
        f"Streamlit Port {port} (ui.streamlit_port / EARNIE_UI_STREAMLIT_PORT)",
        flush=True,
    )
    if migration_mode:
        print(
            "ConfigMigration: Migrationsmodus — kein Config-Load, "
            "kein main.py Auto-Start.",
            flush=True,
        )
    else:
        _maybe_auto_start_main()
    return _run_streamlit_cli(_streamlit_argv(port, args.extra))


if __name__ == "__main__":
    raise SystemExit(main())
