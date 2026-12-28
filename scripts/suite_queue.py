"""Machine-wide FIFO queue for heavy test runs (``EARNIE_TEST_QUEUE``, ``EARNIE_TEST_QUEUE_DIR``).

python -m scripts.suite_queue status [--json]
python -m scripts.suite_queue move <id> up|down|first|last
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, TypeVar

T = TypeVar("T")

QUEUE_DIR_ENV = "EARNIE_TEST_QUEUE_DIR"
DISABLE_ENV = "EARNIE_TEST_QUEUE"
HELD_ENV = "EARNIE_TEST_QUEUE_HELD"
SESSION_ENV = "CLAUDE_CODE_HOST_SESSION_ID"

HEARTBEAT_SECONDS = 5.0
STALE_SECONDS = 60.0
POLL_SECONDS = 2.0
STATUS_EVERY_SECONDS = 30.0
LOCK_NAME = "run.lock"
TICKET_SUFFIX = ".ticket.json"
ORDER_NAME = "order.json"
HISTORY_NAME = "history.json"
HISTORY_MAX = 200
ESTIMATE_RUNS = 10
FILE_RETRIES = 20
FILE_RETRY_SECONDS = 0.05
DISPLAY_OPTIONS = re.compile(r" (?:-q+|-v+|--(?:color|tb|junitxml|maxfail)=\S+)(?= |$)")
DIRECTIONS = ("up", "down", "first", "last")


class QueueOrderError(ValueError):
    """A run cannot be moved."""


def queue_disabled() -> bool:
    return os.environ.get(DISABLE_ENV, "").strip().lower() in {"off", "0", "false", "no"}


def queue_held() -> bool:
    return os.environ.get(HELD_ENV) == "1"


def queue_dir() -> Path:
    override = os.environ.get(QUEUE_DIR_ENV)
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "earnie" / "test-queue"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "earnie" / "test-queue"


# --- Process liveness


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _pid_alive_windows(pid: int) -> bool:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    error_access_denied = 5
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == error_access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


# --- File lock


class _RunLock:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._fh: IO[bytes] | None = None

    def try_acquire(self) -> bool:
        fh = open(self._path, "a+b")  # noqa: SIM115 - held until release()
        try:
            if sys.platform == "win32":  # pragma: no cover - Windows only
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if sys.platform == "win32":  # pragma: no cover - Windows only
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


# --- Tickets


@dataclass(frozen=True)
class Ticket:
    path: Path
    pid: int
    label: str
    cwd: str
    created: float
    running_since: float | None
    session: str | None = None
    reorderable: bool = False

    @property
    def id(self) -> str:
        return self.path.name.removesuffix(TICKET_SUFFIX)

    @property
    def kind(self) -> str:
        return run_kind(self.label)


def run_kind(label: str) -> str:
    """Label without checkout name, compared git ref and options that only change the output."""
    kind = re.sub(r"(--compare-at) \S+", r"\1", label.rsplit(" [", 1)[0])
    return DISPLAY_OPTIONS.sub("", kind)


@dataclass
class Slot:
    record_duration: bool = True


def _read_ticket(path: Path) -> Ticket | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        return Ticket(
            path=path,
            pid=int(data["pid"]),
            label=str(data.get("label", "")),
            cwd=str(data.get("cwd", "")),
            created=float(data.get("created", 0.0)),
            running_since=(
                float(data["running_since"]) if data.get("running_since") is not None else None
            ),
            session=data.get("session"),
            reorderable=data.get("reorderable") is True,
        )
    except (KeyError, TypeError, ValueError):
        return None


def _retry_permission(action: Callable[[], T]) -> T:
    for _ in range(FILE_RETRIES):
        try:
            return action()
        except PermissionError:
            time.sleep(FILE_RETRY_SECONDS)
    return action()


def _write_json_atomic(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    _retry_permission(lambda: os.replace(tmp, path))


def _read_json_list(path: Path) -> list[Any]:
    try:
        data = json.loads(_retry_permission(lambda: path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return []
    except ValueError as exc:
        raise ValueError(f"{path} is damaged ({exc}); delete it") from exc
    if not isinstance(data, list):
        raise ValueError(f"{path} is damaged (no JSON list); delete it")
    return data


def _is_stale(ticket: Ticket, now: float) -> bool:
    if not pid_alive(ticket.pid):
        return True
    try:
        age = now - ticket.path.stat().st_mtime
    except OSError:
        return True
    return age > STALE_SECONDS


def live_tickets(directory: Path, *, prune: bool = True) -> list[Ticket]:
    """Live tickets in queue order; with ``prune`` stale ticket files are deleted."""
    if not directory.is_dir():
        return []
    now = time.time()
    tickets: list[Ticket] = []
    for path in sorted(directory.glob(f"*{TICKET_SUFFIX}")):
        ticket = _read_ticket(path)
        if ticket is None:
            try:
                if prune and now - path.stat().st_mtime > STALE_SECONDS:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        if _is_stale(ticket, now):
            if prune:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            continue
        tickets.append(ticket)
    return _apply_order(directory, tickets)


def _apply_order(directory: Path, tickets: list[Ticket]) -> list[Ticket]:
    if not all(t.reorderable for t in tickets):
        return tickets
    rank = {name: index for index, name in enumerate(_read_json_list(directory / ORDER_NAME))}
    return sorted(
        tickets,
        key=lambda t: (t.running_since is None, rank.get(t.id, len(rank)), t.id),
    )


def move(ticket_id: str, direction: str, directory: Path | None = None) -> None:
    """Move a waiting run within the waiting runs."""
    if direction not in DIRECTIONS:
        raise QueueOrderError(f"unknown direction {direction!r}, use one of {DIRECTIONS}")
    directory = directory or queue_dir()
    tickets = live_tickets(directory, prune=False)
    old = [t.cwd for t in tickets if not t.reorderable]
    if old:
        raise QueueOrderError(f"runs without reorder support in the queue: {', '.join(old)}")
    waiting = [t.id for t in tickets if t.running_since is None]
    if ticket_id not in waiting:
        raise QueueOrderError(f"run {ticket_id} is not waiting")
    index = waiting.index(ticket_id)
    target = {"up": index - 1, "down": index + 1, "first": 0, "last": len(waiting) - 1}[direction]
    waiting.pop(index)
    waiting.insert(max(0, target), ticket_id)
    _write_json_atomic(directory / ORDER_NAME, waiting)


# --- Durations


def _record_duration(directory: Path, label: str, seconds: float) -> None:
    path = directory / HISTORY_NAME
    entries = _read_json_list(path)
    entries.append({"kind": run_kind(label), "seconds": round(seconds, 1), "finished": time.time()})
    _write_json_atomic(path, entries[-HISTORY_MAX:])


def estimate_seconds(directory: Path, kind: str) -> float | None:
    """Median duration in seconds of the last runs of this kind; None without history."""
    seconds = [e["seconds"] for e in _read_json_list(directory / HISTORY_NAME) if run_kind(e["kind"]) == kind]
    return statistics.median(seconds[-ESTIMATE_RUNS:]) if seconds else None


def snapshot(directory: Path | None = None) -> dict[str, Any]:
    """Queue state with expected end times (epoch seconds, None when unknown)."""
    directory = directory or queue_dir()
    tickets = sorted(live_tickets(directory, prune=False), key=lambda t: t.running_since is None)
    now = time.time()
    free_at: float | None = now
    runs = []
    for ticket in tickets:
        estimate = estimate_seconds(directory, ticket.kind)
        if free_at is not None:
            start = ticket.running_since if ticket.running_since is not None else free_at
            free_at = max(now, start + estimate) if estimate is not None else None
        runs.append(
            {
                "id": ticket.id,
                "kind": ticket.kind,
                "cwd": ticket.cwd,
                "session": ticket.session,
                "created": ticket.created,
                "running_since": ticket.running_since,
                "estimate_seconds": estimate,
                "expected_end": free_at,
                "reorderable": ticket.reorderable,
            }
        )
    return {"now": now, "reorder": all(t.reorderable for t in tickets), "runs": runs}


def _fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes}:{sec:02d}"


def _describe(ticket: Ticket, now: float) -> str:
    if ticket.running_since is not None:
        state = f"running {_fmt_duration(now - ticket.running_since)}"
    else:
        state = f"waiting {_fmt_duration(now - ticket.created)}"
    return f"{ticket.label} (pid {ticket.pid}, {state}, cwd {ticket.cwd})"


class _Heartbeat(threading.Thread):
    def __init__(self, path: Path) -> None:
        super().__init__(name="test-queue-heartbeat", daemon=True)
        self._path = path
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(HEARTBEAT_SECONDS):
            try:
                os.utime(self._path)
            except OSError:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        self.join(timeout=HEARTBEAT_SECONDS * 2)


@contextmanager
def queued_slot(
    label: str,
    *,
    root: Path | None = None,
    out: IO[str] | None = None,
    poll_seconds: float = POLL_SECONDS,
) -> Iterator[Slot]:
    """Wait for the machine-wide test slot and hold it; no-op when disabled or already held."""
    slot = Slot()
    if queue_disabled() or queue_held():
        yield slot
        return

    stream = out if out is not None else sys.stderr
    directory = queue_dir()
    directory.mkdir(parents=True, exist_ok=True)
    created = time.time()
    ticket_path = directory / f"{time.time_ns():020d}-{os.getpid():08d}{TICKET_SUFFIX}"
    payload: dict[str, Any] = {
        "pid": os.getpid(),
        "label": label,
        "cwd": str(root or Path.cwd()),
        "created": created,
        "running_since": None,
        "session": os.environ.get(SESSION_ENV),
        "reorderable": True,
    }
    _write_json_atomic(ticket_path, payload)
    heartbeat = _Heartbeat(ticket_path)
    heartbeat.start()
    lock = _RunLock(directory / LOCK_NAME)
    previous_held = os.environ.get(HELD_ENV)
    acquired = False
    try:
        last_status = ""
        last_status_at = 0.0
        while True:
            tickets = live_tickets(directory)
            names = [t.path.name for t in tickets]
            if ticket_path.name not in names:
                _write_json_atomic(ticket_path, payload)
                continue
            position = names.index(ticket_path.name)
            if position == 0 and lock.try_acquire():
                acquired = True
                break
            now = time.time()
            running = [t for t in tickets if t.running_since is not None]
            ahead = tickets[:position] if position else running
            status = f"position {position + 1}/{len(tickets)}"
            if status != last_status or now - last_status_at >= STATUS_EVERY_SECONDS:
                lines = [f"[test-queue] waiting ({status}) - {label}"]
                for other in ahead:
                    lines.append(f"[test-queue]   ahead: {_describe(other, now)}")
                print("\n".join(lines), file=stream, flush=True)
                last_status, last_status_at = status, now
            time.sleep(poll_seconds)

        waited = time.time() - created
        if waited >= 1.0:
            print(
                f"[test-queue] starting after {_fmt_duration(waited)} wait - {label}",
                file=stream,
                flush=True,
            )
        payload["running_since"] = time.time()
        _write_json_atomic(ticket_path, payload)
        os.environ[HELD_ENV] = "1"
        yield slot
        try:
            if slot.record_duration:
                _record_duration(directory, label, time.time() - payload["running_since"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[test-queue] duration not recorded: {exc!r}", file=stream, flush=True)
    finally:
        if previous_held is None:
            os.environ.pop(HELD_ENV, None)
        else:
            os.environ[HELD_ENV] = previous_held
        heartbeat.stop()
        try:
            ticket_path.unlink(missing_ok=True)
        except OSError:
            pass
        if acquired:
            lock.release()


# --- CLI


def status_lines(directory: Path | None = None) -> list[str]:
    directory = directory or queue_dir()
    tickets = live_tickets(directory)
    if not tickets:
        return [f"[test-queue] idle ({directory})"]
    now = time.time()
    lines = [f"[test-queue] {len(tickets)} run(s) in {directory}"]
    for index, ticket in enumerate(tickets, start=1):
        lines.append(f"  {index}. {_describe(ticket, now)}")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv) or ["status"]
    if args == ["status"]:
        print("\n".join(status_lines()))
        return 0
    if args == ["status", "--json"]:
        print(json.dumps(snapshot()))
        return 0
    if args[0] == "move" and len(args) == 3:
        try:
            move(args[1], args[2])
        except QueueOrderError as exc:
            print(f"[test-queue] {exc}", file=sys.stderr)
            return 1
        return 0
    print(
        "usage: python -m scripts.suite_queue [status [--json] | move <id> up|down|first|last]",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
