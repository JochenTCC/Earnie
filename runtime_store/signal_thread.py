"""Signal thread: samples live inputs from daemon start to stop (internal doc ``signal-thread``)."""
from __future__ import annotations

import contextvars
import logging
import math
import threading
import time
from typing import Any, Callable, Sequence

logger = logging.getLogger(__name__)

THREAD_NAME = "earnie-signal"
# [s]
HEARTBEAT_INTERVAL_SEC = 60.0
FAST_INTERVAL_SEC = 10.0


class SignalThread:
    """Daemon heartbeat always; sampler tick and its tasks while sampling is on (off at start)."""

    def __init__(
        self,
        *,
        sample: Callable[[], bool],
        before_sample: Sequence[Callable[[], Any]] = (),
        after_sample: Sequence[Callable[[], Any]] = (),
        heartbeat: Callable[[], Any],
        always: Sequence[Callable[[], Any]] = (),
        fast: Sequence[Callable[[], Any]] = (),
        fast_interval_sec: float = FAST_INTERVAL_SEC,
        sample_interval_sec: float,
        heartbeat_interval_sec: float = HEARTBEAT_INTERVAL_SEC,
        clock: Callable[[], float] = time.monotonic,
        name: str = THREAD_NAME,
    ) -> None:
        if sample_interval_sec <= 0 or heartbeat_interval_sec <= 0:
            raise ValueError("signal thread intervals must be > 0")
        self._sample = sample
        self._before_sample = tuple(before_sample)
        self._after_sample = tuple(after_sample)
        self._heartbeat = heartbeat
        self._always = tuple(always)
        self._fast = tuple(fast)
        self._fast_interval = float(fast_interval_sec) if self._fast else math.inf
        self._sample_interval = float(sample_interval_sec)
        self._heartbeat_interval = float(heartbeat_interval_sec)
        self._clock = clock
        self._name = name
        self._stop = threading.Event()
        self._sampling = threading.Event()
        self._sample_lock = threading.Lock()
        self._failing: set[str] = set()
        self._thread: threading.Thread | None = None

    # -- lifecycle -------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError(f"{self._name} already runs")
        self._stop.clear()
        context = contextvars.Context()
        self._thread = threading.Thread(
            target=context.run, args=(self._loop,), name=self._name, daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def ensure_running(self) -> bool:
        """Start the thread again if it ended; ``True`` when it had to."""
        if self.is_alive() or self._stop.is_set():
            return False
        logger.error("%s lief nicht mehr — wird neu gestartet.", self._name)
        self.start()
        return True

    # -- sampling gate ---------------------------------------------------------------------

    def resume_sampling(self) -> None:
        self._sampling.set()

    def pause_sampling(self) -> None:
        """Stop sampling; returns once a sampler run in progress has finished."""
        with self._sample_lock:
            self._sampling.clear()

    @property
    def sampling(self) -> bool:
        return self._sampling.is_set()

    # -- loop ------------------------------------------------------------------------------

    def _loop(self) -> None:
        next_heartbeat = next_sample = self._clock()
        next_fast = next_sample if self._fast else math.inf
        while not self._stop.is_set():
            now = self._clock()
            if now >= next_fast:
                self._run_all(self._fast)
                next_fast = now + self._fast_interval
            if now >= next_heartbeat:
                self._run("heartbeat", self._heartbeat)
                self._run_all(self._always)
                next_heartbeat = now + self._heartbeat_interval
            if now >= next_sample:
                self._sample_once()
                next_sample += self._sample_interval
                if next_sample <= now:
                    next_sample = now + self._sample_interval
            wait = min(next_heartbeat, next_sample, next_fast) - self._clock()
            if self._stop.wait(max(0.0, wait)):
                return

    def _sample_once(self) -> None:
        with self._sample_lock:
            if not self._sampling.is_set():
                return
            for task in self._before_sample:
                self._run(getattr(task, "__name__", repr(task)), task)
            if not self._run("sampler", self._sample):
                return
            for task in self._after_sample:
                self._run(getattr(task, "__name__", repr(task)), task)

    def _run_all(self, tasks: Sequence[Callable[[], Any]]) -> None:
        for task in tasks:
            self._run(getattr(task, "__name__", repr(task)), task)

    def _run(self, label: str, task: Callable[[], Any]) -> Any:
        try:
            result = task()
        except Exception:  # noqa: BLE001 — the signal thread must outlive any task error
            if label in self._failing:
                logger.debug("%s: %s failed again", self._name, label, exc_info=True)
            else:
                self._failing.add(label)
                logger.exception("%s: %s failed", self._name, label)
            return None
        self._failing.discard(label)
        return result
