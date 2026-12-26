#!/usr/bin/env python3
"""Calculate the stored houses of the user test environment after the appointment.

    python -m scripts.user_test_calculate --root C:\\path\\to\\test-folder

Each house (the last run of every person without costs yet) gets an empty workspace of its own
inside its result folder, a full year is simulated there as with „Jetzt rechnen“, and the costs
are added to the stored run. One house after the other; a failed house is reported, the others
go on. Design: internal doc setup-assistant-user-test.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from runtime_store.user_test import (
    MARKER_NAME,
    ROOT_ENV_SUFFIX,
    WORKSPACE_DIRS,
    WORKSPACE_NAME,
    UserTestError,
    add_calculation,
    check_root,
    house_files,
    latest_runs,
    read_result,
)
from scripts.run_user_test import REPO_ROOT, child_env, current_commit

PRICES_NAME = "prices"
# As data.tared_market_range.CACHE_DIR_NAME; importing it would load the configuration of the
# installation this command is started from.
MARKET_CACHE_NAME = "tared_market"


def _uploaded_files(doc: Any) -> list[str]:
    """Names of uploaded measurement files (``…_csv`` fields); the test does not store them."""
    if isinstance(doc, list):
        return [name for item in doc for name in _uploaded_files(item)]
    if not isinstance(doc, dict):
        return []
    own = [key for key, value in doc.items() if key.endswith("_csv") and value]
    return own + [name for value in doc.values() for name in _uploaded_files(value)]


def _check_complete(run_folder: Path) -> None:
    for name in house_files(run_folder):
        fields = _uploaded_files(json.loads((run_folder / name).read_text(encoding="utf-8")))
        if fields:
            raise UserTestError(
                f"{name} verweist auf hochgeladene Messdaten ({', '.join(fields)}), die der Test "
                "nicht speichert. Das Haus wird nicht gerechnet."
            )


def _copy_prices(source: Path, target: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)


def calculate_run(run_folder: Path, commit: str) -> None:
    """Simulate one stored house in a temporary workspace and add the result to it."""
    read_result(run_folder)
    _check_complete(run_folder)
    # Inside the person's folder, so deleting the person also deletes what a crash leaves.
    base = Path(tempfile.mkdtemp(prefix=".calc-", dir=run_folder.parent))
    try:
        workspace = base / WORKSPACE_NAME
        for name in WORKSPACE_DIRS:
            (workspace / name).mkdir(parents=True)
        for name in house_files(run_folder):
            shutil.copyfile(run_folder / name, workspace / "config" / name)
        # Exchange prices are the same for every house: kept in the test folder, so the service is
        # not asked again for each house.
        shared_prices = run_folder.parents[2] / PRICES_NAME
        own_prices = workspace / "runtime" / MARKET_CACHE_NAME
        _copy_prices(shared_prices, own_prices)
        env = child_env(base, commit, os.environ)
        # The workspace belongs to no launcher: it is not the app's test mode.
        env.pop(f"EARNIE_{ROOT_ENV_SUFFIX}")
        started = time.monotonic()
        done = subprocess.run(
            [sys.executable, "-m", "scripts.user_test_calculate", "--here"],
            cwd=REPO_ROOT,
            env=env,
            check=False,
        )
        if done.returncode != 0:
            raise UserTestError(f"Die Rechnung ist gescheitert (Code {done.returncode}).")
        add_calculation(
            run_folder,
            workspace / "runtime",
            now=datetime.now().astimezone(),
            commit=commit,
            seconds=round(time.monotonic() - started),
        )
        # Only after a success: a month with a gap from a failed download must not be kept.
        try:
            _copy_prices(own_prices, shared_prices)
        except OSError as exc:
            print(f"  Börsenpreise nicht aufgehoben, das nächste Haus lädt sie neu: {exc}",
                  file=sys.stderr, flush=True)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def simulate_here() -> int:
    """In the child process: consumption data and simulation for ``EARNIE_ENV_PATH``."""
    from runtime_store import bootstrap
    from runtime_store.migration.gate import migration_blocks_normal_startup, plan_for_active_config

    bootstrap.run()
    if migration_blocks_normal_startup(plan_for_active_config()):
        print("Die gespeicherte Konfiguration braucht erst eine Migration.", file=sys.stderr)
        return 1
    import config
    from simulation.reference_selection import DEFAULT_REFERENCES
    from ui.backtesting_runner import (
        auto_backtesting_workers,
        count_backtesting_parallel_tasks,
        run_backtesting_subprocess,
    )
    from ui.cons_data_refresh import regenerate_consumption_baseline

    print("  Verbrauchsdaten erzeugen …", flush=True)
    regenerate_consumption_baseline()
    tasks = count_backtesting_parallel_tasks(
        config.get_backtesting_scenarios(),
        live_scenario_id=config.get_live_scenario_id(),
        references=DEFAULT_REFERENCES,
    )
    print("  Ein Jahr rechnen, das dauert je nach Haus 3 bis 25 Minuten …", flush=True)
    code, output = run_backtesting_subprocess(
        workers=auto_backtesting_workers(tasks), references=DEFAULT_REFERENCES
    )
    if code != 0:
        print(output[-4000:], file=sys.stderr)
    return code


def _is_calculated(run_folder: Path) -> bool:
    """False for an unreadable run too: it then fails on its own and the others go on."""
    try:
        return read_result(run_folder)["calculation"] is not None
    except UserTestError:
        return False


def calculate_all(root: Path) -> int:
    """Calculate every open house; returns the number of failed ones."""
    if not (root / MARKER_NAME).is_file():
        raise UserTestError(f"{root} ist kein Testordner ({MARKER_NAME} fehlt).")
    root = check_root(root)
    todo = [run for run in latest_runs(root) if not _is_calculated(run)]
    if not todo:
        print("Nichts zu rechnen: Alle gespeicherten Häuser haben schon ein Ergebnis.")
        return 0
    commit = current_commit()
    failed = 0
    for number, run in enumerate(todo, start=1):
        name = f"{run.parent.name}, {run.name}"
        print(f"[{number}/{len(todo)}] {name}", flush=True)
        try:
            calculate_run(run, commit)
        except (UserTestError, OSError, ValueError) as exc:
            failed += 1
            print(f"  Fehler bei {name}: {exc}", file=sys.stderr, flush=True)
        else:
            print("  gespeichert", flush=True)
    print(f"Fertig: {len(todo) - failed} gerechnet, {failed} gescheitert.")
    if failed:
        print("Den Befehl noch einmal starten rechnet nur die gescheiterten Häuser.")
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gespeicherte Häuser der Testumgebung rechnen")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--root", type=Path, help="Testordner von run_user_test")
    where.add_argument("--here", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.here:
        return simulate_here()
    try:
        return 1 if calculate_all(args.root) else 0
    except UserTestError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
