"""Subprocess-Start für scripts/run_backtesting aus der Streamlit-UI."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, TextIO

import pandas as pd

from runtime_store.env_vars import is_rule_reference_enabled
from runtime_store.persist_paths import resolve_backtesting_log_dir
from simulation.backtesting_progress import (
    clear_cancel_request,
    clear_progress_dir,
    read_progress_file,
    read_progress_snapshot,
    request_cancel,
)
from simulation.horizon_mode import DEFAULT_HORIZON_MODE
from simulation.reference_selection import format_references

_FAILURE_MARKERS = (
    "No module named scripts.run_backtesting",
    "ModuleNotFoundError: No module named 'scripts'",
    "No module named scripts",
)
_DEBUGPY_ENV_PREFIXES = (
    "DEBUGPY",
    "PYDEVD",
    "BUNDLED_DEBUGPY",
    "VSCODE_DEBUGPY",
)
_PROGRESS_POLL_SEC = 0.5

# Memory planned per worker process: a one-day run peaked at 196 MB (2026-12-25); a year keeps
# the rows of every window on top, so twice that. The reserve is for the parent process, the UI
# and the running service.
WORKER_MEMORY_MB = 400
RESERVED_MEMORY_MB = 400


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def backtesting_script_path() -> Path:
    return project_root() / "scripts" / "run_backtesting.py"


def python_executable() -> str:
    venv_python = project_root() / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


def default_backtesting_output_dir() -> str:
    return resolve_backtesting_log_dir()


def default_progress_file_path() -> str:
    return str(Path(default_backtesting_output_dir()) / ".backtesting_progress")


_RUN_LOCK_NAME = ".backtesting_run.lock"


class BacktestingRunBusyError(RuntimeError):
    """Another SE run writes to the same log dir (other browser tab, other session)."""


def backtesting_run_lock_path(output_dir: str) -> str:
    """Machine-wide lock of SE runs into ``output_dir``: progress, cancel marker and logs
    are shared by every run into that directory, so only one may run at a time."""
    return str(Path(output_dir) / _RUN_LOCK_NAME)


def _lock_holder_pid(lock_path: str) -> int | None:
    try:
        text = Path(lock_path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return int(text) if text.isdigit() else None


def _acquire_run_lock(lock_path: str) -> None:
    """Create the lock with this process's PID; refuse while another live run holds it.

    A lock whose process has ended (UI or run crashed) is stale and taken over.
    """
    from runtime_store.single_instance import is_pid_alive

    Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
    for _attempt in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = _lock_holder_pid(lock_path)
            if holder is not None and is_pid_alive(holder):
                raise BacktestingRunBusyError(
                    f"Ein anderer Szenario-Explorer-Lauf läuft bereits (Prozess {holder}, "
                    "z. B. in einem anderen Browser-Tab). Erst nach dessen Ende neu starten."
                ) from None
            Path(lock_path).unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        return
    raise BacktestingRunBusyError(f"Lauf-Sperre {lock_path} konnte nicht angelegt werden.")


def _write_run_lock_pid(lock_path: str, pid: int) -> None:
    """Hand the lock to the started subprocess: it outlives a crashed UI process."""
    Path(lock_path).write_text(str(pid), encoding="utf-8")


def _release_run_lock(lock_path: str | None, pid: int | None) -> None:
    if lock_path is None:
        return
    if _lock_holder_pid(lock_path) in (pid, os.getpid()):
        Path(lock_path).unlink(missing_ok=True)


def plan_run_references(
    scenarios: dict[str, dict],
    *,
    live_scenario_id: str,
    references: tuple[str, ...],
    scenario_labels: dict[str, str] | None = None,
):
    """The references a UI run computes: the boxes, plus L2 with ``rule_reference``."""
    from house_config.entity_resolution import strip_assets_for_reference
    from simulation.backtesting_labels import HISTORICAL_REFERENCE_LABEL
    from simulation.reference_selection import plan_references

    live_params = scenarios.get(live_scenario_id)
    return plan_references(
        scenarios,
        scenarios,
        live_scenario_id=live_scenario_id,
        references=references,
        rule_reference=is_rule_reference_enabled(),
        historical_params=(
            strip_assets_for_reference(live_params) if live_params is not None else None
        ),
        historical_label=HISTORICAL_REFERENCE_LABEL,
        scenario_labels=scenario_labels,
    )


def count_backtesting_parallel_tasks(
    scenarios: dict[str, dict],
    *,
    live_scenario_id: str,
    references: tuple[str, ...],
) -> int:
    """Parallel tasks: computed references (shared flows count once) + optimized scenarios."""
    plan = plan_run_references(
        scenarios, live_scenario_id=live_scenario_id, references=references
    )
    return plan.parallel_task_count(len(scenarios))


def available_memory_mb(
    *, meminfo: Path = Path("/proc/meminfo"), cgroup: Path = Path("/sys/fs/cgroup")
) -> int | None:
    """Memory free for new processes, within the container's limit; ``None`` where the system
    does not say (Windows, macOS)."""
    if not meminfo.is_file():
        return None
    fields = dict(line.split(":", 1) for line in meminfo.read_text().splitlines() if ":" in line)
    free_mb = int(fields["MemAvailable"].split()[0]) // 1024
    limit_file = cgroup / "memory.max"
    limit = limit_file.read_text().strip() if limit_file.is_file() else "max"
    if limit != "max":
        stat = dict(line.split() for line in (cgroup / "memory.stat").read_text().splitlines())
        # The file cache counts as used, but the kernel gives it back.
        used = int((cgroup / "memory.current").read_text()) - int(stat["inactive_file"])
        free_mb = min(free_mb, (int(limit) - used) // (1024 * 1024))
    return free_mb


def workers_by_memory() -> int | None:
    """Workers that fit into the free memory (at least one); ``None`` when it is not known."""
    free_mb = available_memory_mb()
    if free_mb is None:
        return None
    return max(1, (free_mb - RESERVED_MEMORY_MB) // WORKER_MEMORY_MB)


def auto_backtesting_workers(parallel_task_count: int) -> int:
    """Parallele Worker für Referenz + Szenario-Simulationen (ein Kern reserviert), nur so
    viele, wie in den freien Speicher passen: Der Dienst läuft auf demselben Gerät."""
    if parallel_task_count <= 1:
        return 1
    cpu_count = os.cpu_count() or 2
    workers = min(parallel_task_count, max(1, cpu_count - 1))
    by_memory = workers_by_memory()
    return workers if by_memory is None else min(workers, by_memory)


def suggest_test_month() -> pd.Period | None:
    """Monat für Testlauf: März im SE-Fenster, sonst erster Monat im Fenster.

    With its year: the window can span two calendar years, and the CLI would put a bare
    month number into the year of the cons_data end.
    """
    from data.data_loader import resolve_simulation_window

    try:
        start, end = resolve_simulation_window()
    except ValueError:
        return None
    cursor = start.to_period("M")
    end_period = end.to_period("M")
    first_month = cursor if cursor <= end_period else None
    while cursor <= end_period:
        if cursor.month == 3:
            return cursor
        cursor += 1
    return first_month


_CLOUD_SESSION_PATH_OVERRIDE_SUFFIXES = (
    "ENV_PATH",
    "CONFIG_PATH",
    "RUNTIME_PATH",
    "RUNTIME_DIR",
    "BACKTESTING_SCENARIOS_PATH",
    "TARIFFS_PATH",
    "HOUSE_PROFILES_PATH",
    "COMPONENTS_PATH",
    "DEVIATION_RULES_PATH",
    "LOCAL_SETTINGS_PATH",
    "DOTENV_PATH",
)


def _apply_cloud_session_env(env: dict[str, str]) -> str | None:
    """Point SE subprocess at the Streamlit cloud-demo session workspace."""
    from runtime_store.cloud_demo import get_session_env_root

    session = get_session_env_root()
    if not session:
        return None
    for suffix in _CLOUD_SESSION_PATH_OVERRIDE_SUFFIXES:
        env.pop(f"EARNIE_{suffix}", None)
    env["EARNIE_ENV_PATH"] = session
    return session


def _subprocess_env() -> dict[str, str]:
    """Kindprozess-Env: PYTHONPATH + offline + ohne Debugpy-Hooks (VS-Code-Launcher)."""
    root = str(project_root())
    env = os.environ.copy()
    env["EARNIE_OFFLINE"] = "1"
    for key in list(env):
        if any(key.startswith(prefix) for prefix in _DEBUGPY_ENV_PREFIXES):
            del env[key]
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else root
    _apply_cloud_session_env(env)
    return env


def _normalize_exit_code(returncode: int, output: str) -> int:
    if returncode != 0:
        return returncode
    if any(marker in output for marker in _FAILURE_MARKERS):
        return 1
    return returncode


def _drain_subprocess_stdout(pipe: TextIO | None, chunks: list[str]) -> None:
    """Liest stdout inkrementell, damit der Kindprozess nicht am Pipe-Puffer blockiert."""
    if pipe is None:
        return
    try:
        while True:
            data = pipe.read(4096)
            if not data:
                break
            chunks.append(data)
    finally:
        pipe.close()


def build_backtesting_command(
    *,
    output_dir: str,
    start_month: int | str | None = None,
    end_month: int | str | None = None,
    progress_file: str | None = None,
    horizon_mode: str = DEFAULT_HORIZON_MODE,
    workers: int = 1,
    references: tuple[str, ...],
    rule_reference: bool = False,
) -> list[str]:
    script_path = backtesting_script_path()
    cmd = [
        python_executable(),
        str(script_path),
        "--output-dir",
        output_dir,
    ]
    if start_month is not None:
        cmd.extend(["--start-month", str(start_month)])
    if end_month is not None:
        cmd.extend(["--end-month", str(end_month)])
    if progress_file:
        cmd.append("--progress-file")
        cmd.append(progress_file)
    if horizon_mode != DEFAULT_HORIZON_MODE:
        cmd.extend(["--horizon-mode", horizon_mode])
    if workers > 1:
        cmd.extend(["--workers", str(workers)])
    cmd.extend(["--references", format_references(references)])
    if rule_reference:
        cmd.append("--rule-reference")
    return cmd


@dataclass
class BacktestingRun:
    """A started SE subprocess. The UI keeps it in the session, so a rerun or a page change
    does not lose the run: the page attaches to it again and can still cancel it."""

    proc: subprocess.Popen
    output_chunks: list[str]
    reader: threading.Thread
    progress_file: str | None
    cancel_requested: bool = field(default=False)
    lock_path: str | None = field(default=None)

    def running(self) -> bool:
        return self.proc.poll() is None


def start_backtesting_subprocess(
    *,
    output_dir: str | None = None,
    start_month: int | str | None = None,
    end_month: int | str | None = None,
    progress_file: str | None = None,
    horizon_mode: str = DEFAULT_HORIZON_MODE,
    workers: int = 1,
    references: tuple[str, ...],
) -> BacktestingRun:
    """Start the SE subprocess and return at once.

    Raises ``FileNotFoundError`` without the script and ``BacktestingRunBusyError`` while
    another run into the same log dir is going (its progress / cancel files are shared).
    """
    log_dir = default_backtesting_output_dir() if output_dir is None else output_dir
    script_path = backtesting_script_path()
    if not script_path.is_file():
        raise FileNotFoundError(f"Backtesting-Skript fehlt: {script_path}")
    lock_path = backtesting_run_lock_path(log_dir)
    _acquire_run_lock(lock_path)
    try:
        run = _start_locked_subprocess(
            log_dir=log_dir,
            start_month=start_month,
            end_month=end_month,
            progress_file=progress_file,
            horizon_mode=horizon_mode,
            workers=workers,
            references=references,
        )
    except BaseException:
        _release_run_lock(lock_path, None)
        raise
    run.lock_path = lock_path
    _write_run_lock_pid(lock_path, run.proc.pid)
    return run


def _start_locked_subprocess(
    *,
    log_dir: str,
    start_month: int | str | None,
    end_month: int | str | None,
    progress_file: str | None,
    horizon_mode: str,
    workers: int,
    references: tuple[str, ...],
) -> BacktestingRun:
    # A marker left by an earlier cancel must not stop the new run.
    clear_cancel_request(progress_file)
    cmd = build_backtesting_command(
        output_dir=log_dir,
        start_month=start_month,
        end_month=end_month,
        progress_file=progress_file,
        horizon_mode=horizon_mode,
        workers=workers,
        references=references,
        rule_reference=is_rule_reference_enabled(),
    )
    proc = subprocess.Popen(
        cmd,
        cwd=str(project_root()),
        env=_subprocess_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stdout_chunks: list[str] = []
    stdout_reader = threading.Thread(
        target=_drain_subprocess_stdout,
        args=(proc.stdout, stdout_chunks),
        daemon=True,
    )
    stdout_reader.start()
    return BacktestingRun(
        proc=proc,
        output_chunks=stdout_chunks,
        reader=stdout_reader,
        progress_file=progress_file,
    )


def cancel_backtesting_run(run: BacktestingRun) -> None:
    """Ask the run to stop; its workers end at their next simulated hour (exit ``EXIT_CANCELLED``)."""
    if run.progress_file is None:
        raise ValueError("SE cancel needs the run's progress file")
    request_cancel(run.progress_file)
    run.cancel_requested = True


def finish_backtesting_run(run: BacktestingRun) -> tuple[int, str]:
    """Wait for the subprocess, return (exit_code, combined stdout/stderr), clear progress files."""
    run.proc.wait()
    run.reader.join(timeout=5.0)
    output = "".join(run.output_chunks)
    exit_code = _normalize_exit_code(run.proc.returncode or 0, output)
    if run.progress_file:
        clear_progress_dir(run.progress_file)
    _release_run_lock(run.lock_path, run.proc.pid)
    return exit_code, output


def poll_backtesting_progress(
    run: BacktestingRun,
    on_progress: Callable[[dict[str, dict]], None] | None = None,
) -> None:
    """Report progress until the subprocess ends."""
    while run.running():
        if run.progress_file and on_progress is not None:
            on_progress(read_progress_snapshot(run.progress_file))
        time.sleep(_PROGRESS_POLL_SEC)


def run_backtesting_subprocess(
    *,
    output_dir: str | None = None,
    start_month: int | str | None = None,
    end_month: int | str | None = None,
    progress_file: str | None = None,
    horizon_mode: str = DEFAULT_HORIZON_MODE,
    workers: int = 1,
    references: tuple[str, ...],
    on_progress: Callable[[dict[str, dict]], None] | None = None,
) -> tuple[int, str]:
    """Startet Backtesting offline und wartet; gibt (exit_code, kombiniertes stdout/stderr) zurück."""
    try:
        run = start_backtesting_subprocess(
            output_dir=output_dir,
            start_month=start_month,
            end_month=end_month,
            progress_file=progress_file,
            horizon_mode=horizon_mode,
            workers=workers,
            references=references,
        )
    except (FileNotFoundError, BacktestingRunBusyError) as exc:
        return 1, str(exc)
    poll_backtesting_progress(run, on_progress)
    return finish_backtesting_run(run)
