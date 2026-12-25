"""State that changes every few seconds: kept in memory, written to disk every few minutes.

Saves SD-card writes for the state files of the signal thread (sampler, idle-drain learner). A
power cut loses at most ``DEFERRED_SAVE_SEC`` of them; a caller writes at once what must survive.

Another process (Streamlit) only reads the file, so it sees the state up to that much later. A
file that another writer changed or removed since the last look replaces the state in memory.
"""
from __future__ import annotations

import copy
import os
import threading
import time
from typing import Any, Callable

DEFERRED_SAVE_SEC = 300.0

_Signature = tuple[int, int, int] | None


def _signature(path: str) -> _Signature:
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


class DeferredState:
    """``read``/``write`` of a state file with the newest state of each path in memory."""

    def __init__(
        self,
        *,
        read: Callable[[str], dict[str, Any]],
        write: Callable[[str, dict[str, Any]], None],
        interval_sec: float = DEFERRED_SAVE_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read = read
        self._write = write
        self._interval = float(interval_sec)
        self._clock = clock
        self._lock = threading.RLock()
        # path -> (state, file as last seen, time of the last write by this process)
        self._entries: dict[str, tuple[dict[str, Any], _Signature, float | None]] = {}

    def load(self, path: str) -> dict[str, Any]:
        """A copy of the newest state; the caller changes it and hands it to :meth:`save`."""
        with self._lock:
            entry = self._entries.get(path)
            signature = _signature(path)
            if entry is None or entry[1] != signature:
                entry = (self._read(path), signature, None)
                self._entries[path] = entry
            return copy.deepcopy(entry[0])

    def save(self, path: str, state: dict[str, Any], *, now: bool) -> None:
        """Keep ``state``; write it when ``now`` or when the last write is long enough ago."""
        with self._lock:
            entry = self._entries.get(path)
            written_at = entry[2] if entry is not None else None
            at = self._clock()
            if now or written_at is None or at - written_at >= self._interval:
                self._write(path, state)
                written_at = at
                signature = _signature(path)
            else:
                signature = entry[1] if entry is not None else None
            self._entries[path] = (copy.deepcopy(state), signature, written_at)
