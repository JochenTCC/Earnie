"""Signal thread: samples live inputs from daemon start to stop (internal doc ``signal-thread``).

Before, the power-interval sampler ticked only in the wait loop between cycles, so every cycle
left a gap of about 2 minutes per quarter hour in the samples. The signal thread runs the
sampler tick every ``sample_interval_sec`` whatever the main thread does; after a tick that
stored a sample it runs the ``after_sample`` tasks (shadow feed flush, idle-drain learner).
Before each tick it runs ``before_sample`` (repeat of the OpenEMS setpoints), whether or not the
sample works. It also refreshes the daemon heartbeat and runs the ``always`` tasks (release of
setpoints nobody renews), also while sampling is off.

The cycle and every other wait-loop task stay in the main thread. The thread runs in an empty
``contextvars`` context, so its reads never land in a cycle's push-read capture, planning
anchor or cycle timer.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from typing import Any, Callable, Sequence

logger = logging.getLogger(__name__)

THREAD_NAME = "earnie-signal"
# The heartbeat is stale after 180 s (``daemon_heartbeat.STALE_AFTER_SEC``), so two may be
# missed; more often only wears the SD card.
HEARTBEAT_INTERVAL_SEC = 60.0


class SignalThread:
    """Heartbeat always; sampler tick plus ``after_sample`` while sampling is on.

    Sampling starts off: the main loop turns it on once the setup gates pass and off while a
    gate holds the daemon (no live inputs to read then, and the config may be reloaded).
    """

    def __init__(
        self,
        *,
        sample: Callable[[], bool],
        before_sample: Sequence[Callable[[], Any]] = (),
        after_sample: Sequence[Callable[[], Any]] = (),
        heartbeat: Callable[[], Any],
        always: Sequence[Callable[[], Any]] = (),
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
        self._sample_interval = float(sample_interval_sec)
        self._heartbeat_interval = float(heartbeat_interval_sec)
        self._clock = clock
        self._name = name
        self._stop = threading.Event()
        self._sampling = threading.Event()
        # Held for a whole sampler run: pause_sampling() returns only after it.
        self._sample_lock = threading.Lock()
        self._failing: set[str] = set()
        self._thread: threading.Thread | None = None

    # -- lifecycle -------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError(f"{self._name} already runs")
        self._stop.clear()
        # An empty context, not a copy of the caller's (explicit: free-threaded builds copy it).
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
        while not self._stop.is_set():
            now = self._clock()
            if now >= next_heartbeat:
                self._run("heartbeat", self._heartbeat)
                for task in self._always:
                    self._run(getattr(task, "__name__", repr(task)), task)
                next_heartbeat = now + self._heartbeat_interval
            if now >= next_sample:
                self._sample_once()
                next_sample += self._sample_interval
                if next_sample <= now:
                    # Behind (a slow read): no burst of catch-up samples.
                    next_sample = now + self._sample_interval
            wait = min(next_heartbeat, next_sample) - self._clock()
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

    def _run(self, label: str, task: Callable[[], Any]) -> Any:
        """Run one task; an error is logged (in full once until it works again), never raised."""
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
