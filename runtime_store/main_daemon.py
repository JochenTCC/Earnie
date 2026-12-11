"""Start/stop/restart of the main.py optimizer daemon (lock + PID based)."""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from runtime_store.single_instance import (
    InstanceProbe,
    is_pid_alive,
    probe_instance,
)

logger = logging.getLogger(__name__)

MAIN_INSTANCE_NAME = "main"
_START_WAIT_SEC = 15.0
_STOP_WAIT_SEC = 10.0
_DEBUGPY_ENV_PREFIXES = (
    "DEBUGPY",
    "PYDEVD",
    "BUNDLED_DEBUGPY",
    "VSCODE_DEBUGPY",
)

DaemonState = Literal["running", "stopped", "unknown"]


class DaemonError(RuntimeError):
    """Lifecycle operation failed (already running, start failed, etc.)."""


@dataclass(frozen=True)
class DaemonStatus:
    state: DaemonState
    pid: int | None
    lock_path: str


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def python_executable() -> str:
    root = project_root()
    if sys.platform == "win32":
        venv_python = root / ".venv" / "Scripts" / "python.exe"
    else:
        venv_python = root / ".venv" / "bin" / "python"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


_STDIO_ROTATE_MAX_BYTES = 5 * 1024 * 1024  # 5 MiB


def _subprocess_env() -> dict[str, str]:
    root = str(project_root())
    env = os.environ.copy()
    for key in list(env):
        if any(key.startswith(prefix) for prefix in _DEBUGPY_ENV_PREFIXES):
            del env[key]
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else root
    # Child stderr is captured into main_stdio.log — skip console log mirror.
    env["EARNIE_DAEMON_STDIO_CAPTURE"] = "1"
    return env


def _stdio_log_path() -> Path:
    from runtime_store.persist_paths import daemon_stdio_log_file

    return Path(daemon_stdio_log_file())


def _stdio_needs_rotation(path: Path, *, now: float | None = None) -> bool:
    """True if non-empty stdio log is oversized or from a prior calendar month."""
    if not path.is_file():
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_size <= 0:
        return False
    if st.st_size >= _STDIO_ROTATE_MAX_BYTES:
        return True
    now_ts = time.time() if now is None else now
    mtime_lt = time.localtime(st.st_mtime)
    now_lt = time.localtime(now_ts)
    return (mtime_lt.tm_year, mtime_lt.tm_mon) != (now_lt.tm_year, now_lt.tm_mon)


def _maybe_rotate_stdio_on_spawn(path: Path, *, now: float | None = None) -> bool:
    """Archive main_stdio.log on size/month; prune to 12 siblings. Returns did_rotate."""
    from runtime_store.month_file_rotation import (
        DEFAULT_BACKUP_COUNT,
        prune_archives,
        rotate_file,
        unique_archive_path,
    )

    if not _stdio_needs_rotation(path, now=now):
        return False
    path_str = str(path)
    when = time.time() if now is None else now
    dest = unique_archive_path(path_str, when=when)
    rotate_file(path_str, dest)
    prune_archives(path_str, DEFAULT_BACKUP_COUNT)
    return True


def _open_daemon_stdio():
    """Append handle for child stdout+stderr; caller closes after Popen."""
    path = _stdio_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _maybe_rotate_stdio_on_spawn(path)
    handle = open(path, "a", encoding="utf-8", newline="\n")
    handle.write(
        f"\n---- main.py spawn {time.strftime('%Y-%m-%d %H:%M:%S')} ----\n"
    )
    handle.flush()
    return handle


def _stdio_tail(*, max_bytes: int = 4000) -> str:
    path = _stdio_log_path()
    if not path.is_file():
        return ""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
            chunk = handle.read(max_bytes)
        return chunk.decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _status_from_probe(probe: InstanceProbe) -> DaemonStatus:
    if probe.busy:
        if probe.pid is not None and not is_pid_alive(probe.pid):
            return DaemonStatus("unknown", probe.pid, probe.lock_path)
        return DaemonStatus("running", probe.pid, probe.lock_path)
    if probe.pid is not None and is_pid_alive(probe.pid):
        return DaemonStatus("running", probe.pid, probe.lock_path)
    return DaemonStatus("stopped", None, probe.lock_path)


def status() -> DaemonStatus:
    """Return daemon state from main.lock and PID liveness."""
    return _status_from_probe(probe_instance(MAIN_INSTANCE_NAME))


def start(*, wait_sec: float = _START_WAIT_SEC) -> DaemonStatus:
    """Spawn ``python main.py`` if not already running."""
    from runtime_store.migration.gate import (
        daemon_refuse_message,
        migration_blocks_normal_startup,
        plan_for_active_config,
    )

    plan = plan_for_active_config()
    if migration_blocks_normal_startup(plan):
        raise DaemonError(daemon_refuse_message(plan))

    current = status()
    if current.state == "running":
        pid_part = f" (PID {current.pid})" if current.pid is not None else ""
        raise DaemonError(f"main.py läuft bereits{pid_part}")

    main_py = project_root() / "main.py"
    if not main_py.is_file():
        raise DaemonError(f"main.py nicht gefunden: {main_py}")

    # Detach from the parent console/stdin. Under VS Code debugpy
    # (integratedTerminal), a console-sharing child can deliver
    # KeyboardInterrupt to the Streamlit parent right after spawn.
    # Capture child stdio under runtime/ (never DEVNULL) so logging /
    # startup failures remain diagnosable when FileHandler misbehaves.
    try:
        stdio = _open_daemon_stdio()
    except OSError as exc:
        raise DaemonError(
            f"stdio-Log konnte nicht geöffnet werden ({_stdio_log_path()}): {exc}"
        ) from exc
    popen_kwargs: dict = {
        "cwd": str(project_root()),
        "env": _subprocess_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": stdio,
        "stderr": subprocess.STDOUT,
    }
    if sys.platform == "win32":
        # CREATE_NO_WINDOW: no console inheritance (debugpy-safe).
        # CREATE_NEW_PROCESS_GROUP: Ctrl+C does not target the daemon.
        popen_kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )
    else:
        popen_kwargs["start_new_session"] = True

    logger.info("Starte main.py … (stdio → %s)", _stdio_log_path())
    spawn_ts = int(time.time())
    try:
        proc = subprocess.Popen(
            [python_executable(), str(main_py)],
            **popen_kwargs,
        )
    finally:
        stdio.close()
    return _wait_for_main_loop(proc, spawn_ts, wait_sec)


def _wait_for_main_loop(
    proc: subprocess.Popen, spawn_ts: int, wait_sec: float
) -> DaemonStatus:
    """Status once the spawned daemon runs its main loop; ``DaemonError`` on early exit."""
    # The lock is taken early in main.py; startup can still fail after it (F2, B3).
    # "Started" means the daemon reached its main loop (fresh heartbeat).
    deadline = time.monotonic() + max(0.5, wait_sec)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise DaemonError(_early_exit_message(proc.returncode))
        current = status()
        if current.state == "running" and _heartbeat_since(spawn_ts):
            logger.info("main.py läuft (PID %s)", current.pid)
            return current
        time.sleep(0.15)

    if proc.poll() is not None:
        raise DaemonError(_early_exit_message(proc.returncode))
    current = status()
    if current.state == "running":
        logger.warning(
            "main.py (PID %s) hält die Sperre, hat aber innerhalb von %.0fs noch "
            "keinen Heartbeat geschrieben (Start dauert noch)",
            current.pid,
            wait_sec,
        )
        return current
    raise DaemonError(
        "main.py startete, aber die Single-Instance-Sperre wurde nicht "
        f"innerhalb von {wait_sec:.0f}s gesetzt"
    )


def _heartbeat_since(spawn_ts: int) -> bool:
    from runtime_store.daemon_heartbeat import read_heartbeat_ts

    ts = read_heartbeat_ts()
    return ts is not None and ts >= spawn_ts


def _early_exit_message(returncode: int | None) -> str:
    msg = f"main.py beendete sich sofort (exit {returncode})"
    tail = _stdio_tail()
    if not tail:
        return f"{msg}; siehe {_stdio_log_path()}"
    return f"{msg}; letzte Ausgabe:\n{tail}"


def _force_kill(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F", "/T"],
            check=False,
            capture_output=True,
        )
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        logger.debug("SIGKILL für PID %s fehlgeschlagen", pid, exc_info=True)


def stop(*, timeout_sec: float = _STOP_WAIT_SEC) -> DaemonStatus:
    """Terminate the process holding main.lock (graceful, then force)."""
    current = status()
    if current.state == "stopped":
        return current
    pid = current.pid
    if pid is None:
        raise DaemonError(
            "main.py scheint zu laufen, aber die PID ist unbekannt "
            f"(Lock: {current.lock_path})"
        )

    logger.info("Stoppe main.py (PID %s) …", pid)
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return status()
    except OSError as exc:
        raise DaemonError(f"Stoppen von PID {pid} fehlgeschlagen: {exc}") from exc

    deadline = time.monotonic() + max(0.5, timeout_sec)
    while time.monotonic() < deadline:
        if not is_pid_alive(pid):
            break
        time.sleep(0.2)
    else:
        logger.warning("main.py PID %s reagiert nicht – erzwinge Beendigung", pid)
        _force_kill(pid)
        force_deadline = time.monotonic() + 2.0
        while time.monotonic() < force_deadline and is_pid_alive(pid):
            time.sleep(0.1)

    return status()


def restart(
    *,
    stop_timeout_sec: float = _STOP_WAIT_SEC,
    start_wait_sec: float = _START_WAIT_SEC,
) -> DaemonStatus:
    """Stop if running, then start."""
    current = status()
    if current.state != "stopped":
        stop(timeout_sec=stop_timeout_sec)
        # Brief pause so the OS releases the lock file handle
        time.sleep(0.4)
        after = status()
        if after.state == "running":
            raise DaemonError(
                f"main.py konnte nicht gestoppt werden (PID {after.pid})"
            )
    return start(wait_sec=start_wait_sec)


def maybe_auto_start() -> DaemonStatus | None:
    """
    Start main.py when EARNIE_AUTO_START_MAIN=1 and daemon is stopped.

    Returns the new status if a start was attempted, else None.
    """
    from runtime_store.env_vars import is_truthy

    if not is_truthy("AUTO_START_MAIN"):
        return None
    current = status()
    if current.state == "running":
        logger.info(
            "Auto-Start übersprungen: main.py läuft bereits (PID %s)",
            current.pid,
        )
        return None
    # H7: wait for HA Core API before first EHAL cycle (add-on only).
    try:
        from integrations.ha_supervisor import (
            is_homeassistant_addon_context,
            wait_for_supervisor_core,
        )

        if is_homeassistant_addon_context():
            wait_for_supervisor_core()
    except Exception as exc:  # noqa: BLE001 — never block auto-start on probe errors
        logger.warning("Supervisor Core wait failed: %s", exc)
    return start()
