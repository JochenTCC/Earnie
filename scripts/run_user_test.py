#!/usr/bin/env python3
"""User test environment: starts Earnie on an empty workspace and resets it between two persons.

    python -m scripts.run_user_test --root C:\\path\\to\\test-folder

Design: docs/dev/setup-assistant-user-test.md. The app only asks for a reset; this launcher ends
it, deletes the workspace and starts it again, so nothing of the first person stays in memory.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Mapping
from pathlib import Path

from runtime_store.user_test import (
    COMMIT_ENV_SUFFIX,
    ROOT_ENV_SUFFIX,
    WORKSPACE_NAME,
    UserTestError,
    is_simulation_running,
    prepare_root,
    reset_requested,
    reset_workspace,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8534
_POLL_S = 0.5
_START_TIMEOUT_S = 90.0
# Inherited settings of another installation must not reach the test environment.
_FOREIGN_PREFIXES = ("EARNIE_", "LOXONE_", "EHAL_", "ENTSOE_")


def child_env(root: Path, commit: str, base: Mapping[str, str]) -> dict[str, str]:
    """Environment of the app: only the test folder, planning pages, nothing is reported."""
    env = {k: v for k, v in base.items() if not k.upper().startswith(_FOREIGN_PREFIXES)}
    workspace = root / WORKSPACE_NAME
    env.update(
        {
            f"EARNIE_{ROOT_ENV_SUFFIX}": str(root),
            f"EARNIE_{COMMIT_ENV_SUFFIX}": commit,
            "EARNIE_ENV_PATH": str(workspace),
            # Without it Earnie falls back to a .env in the checkout when the workspace has none.
            "EARNIE_DOTENV_PATH": str(workspace / "config" / ".env"),
            # The file names of the weather cache contain the coordinates.
            "EARNIE_OPEN_METEO_CACHE_PATH": str(workspace / "cache" / "open_meteo_utc"),
            "EARNIE_UI_MODES": "scenario_explorer",
            "EARNIE_USAGE_PING": "off",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    return env


def current_commit(repo: Path = REPO_ROOT) -> str:
    """Short commit, with ``-dirty`` when tracked files are changed."""
    done = subprocess.run(
        ["git", "describe", "--always", "--dirty", "--exclude", "*"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise UserTestError(f"Der Git-Stand ist nicht lesbar: {done.stderr.strip()}")
    return done.stdout.strip()


def start_app(env: dict[str, str], port: int) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable, "-m", "streamlit", "run", str(REPO_ROOT / "app.py"),
            "--server.port", str(port),
            "--server.address", "localhost",
            "--server.headless", "true",
            "--server.fileWatcherType", "none",
            "--browser.gatherUsageStats", "false",
            "--client.toolbarMode", "viewer",  # no developer menu for test persons
        ],
        cwd=REPO_ROOT,
        env=env,
    )


def wait_until_ready(proc: subprocess.Popen, url: str) -> None:
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise UserTestError(f"Die App hat sich beim Start beendet (Code {proc.returncode}).")
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(_POLL_S)
    raise UserTestError(f"Die App antwortet nicht unter {url}.")


def stop_app(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)


def port_in_use(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2):
            return True
    except (urllib.error.URLError, OSError):
        return False


def serve(root: Path, *, port: int, open_browser: bool) -> None:
    """Run the app until it ends; on a reset request empty the workspace and start again."""
    url = f"http://localhost:{port}"
    if port_in_use(url):
        raise UserTestError(f"Unter {url} läuft schon eine App. Bitte beenden oder --port ändern.")
    env = child_env(root, current_commit(), os.environ)
    proc = start_app(env, port)
    try:
        wait_until_ready(proc, url)
        print(f"Testumgebung läuft: {url} (Testordner {root}). Beenden mit Strg+C.", flush=True)
        if open_browser:
            webbrowser.open(url)
        while True:
            if proc.poll() is not None:
                raise UserTestError(f"Die App hat sich beendet (Code {proc.returncode}).")
            if reset_requested(root) and not is_simulation_running(root):
                stop_app(proc)
                reset_workspace(root)
                proc = start_app(env, port)
                wait_until_ready(proc, url)
                print("Zurückgesetzt: bereit für die nächste Testperson.", flush=True)
            time.sleep(_POLL_S)
    finally:
        stop_app(proc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Testumgebung für den Einrichtungsassistenten")
    parser.add_argument(
        "--root", required=True, type=Path, help="Testordner außerhalb jedes Git-Repositorys"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--reset", action="store_true", help="vor dem Start den Arbeitsbereich leeren"
    )
    parser.add_argument("--no-browser", action="store_true", help="keinen Browser öffnen")
    args = parser.parse_args(argv)
    try:
        root = prepare_root(args.root)
        if args.reset or reset_requested(root):
            reset_workspace(root)
        serve(root, port=args.port, open_browser=not args.no_browser)
    except UserTestError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Testumgebung beendet; Arbeitsbereich und Ergebnisse bleiben.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
