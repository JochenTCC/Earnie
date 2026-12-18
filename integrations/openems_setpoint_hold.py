"""Setpoints the OpenEMS REST controller has to get again before they lapse.

``Controller.Api.Rest.ReadWrite`` drops a written value after its ``apiTimeout`` (60 s by
default). Earnie writes once per cycle (15 min), so without a repeat the plant followed the
plan only in the first minute. The signal thread repeats the held values; when Earnie stops,
the repeat stops too and OpenEMS falls back to its own control.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)

# One cycle (15 min) plus room for a late plan. A cycle that hangs or keeps failing must not
# hold an old plan for longer: the values then lapse as if Earnie had stopped.
MAX_HOLD_SEC = 20 * 60.0

Target = tuple[str, str]


@dataclass
class SetpointHold:
    """Last successfully written value per (component, channel)."""

    clock: Callable[[], float] = time.monotonic
    # Held for a whole write or repeat: a repeat never sends a value the cycle just replaced.
    lock: threading.RLock = field(default_factory=threading.RLock)
    _values: dict[Target, tuple[float, float]] = field(default_factory=dict)
    _written: dict[Target, int] = field(default_factory=dict)
    _count: int = 0

    def note(self, target: Target, value: float) -> None:
        with self.lock:
            self._count += 1
            self._written[target] = self._count
            self._values[target] = (float(value), self.clock())

    def drop(self, target: Target) -> bool:
        """Forget one value; ``True`` when there was one."""
        with self.lock:
            return self._values.pop(target, None) is not None

    def mark(self) -> int:
        """Position in the write order, for :meth:`not_written_since`."""
        with self.lock:
            return self._count

    def not_written_since(self, mark: int) -> list[Target]:
        with self.lock:
            return [t for t in self._values if self._written[t] <= mark]

    def clear(self) -> None:
        with self.lock:
            self._values.clear()

    def current(self) -> dict[Target, float]:
        """Values to repeat; expired ones are dropped with a warning."""
        with self.lock:
            now = self.clock()
            expired = [t for t, (_, at) in self._values.items() if now - at > MAX_HOLD_SEC]
            for target in expired:
                value, _ = self._values.pop(target)
                logger.warning(
                    "OpenEMS: Sollwert %s/%s = %.0f seit %.0f min nicht erneuert — "
                    "wird nicht weiter wiederholt, OpenEMS regelt selbst.",
                    *target,
                    value,
                    MAX_HOLD_SEC / 60.0,
                )
            return {target: value for target, (value, _) in self._values.items()}
