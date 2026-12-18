"""Limits of this cycle's MILP solves: speed of the device and time before the tick."""
from __future__ import annotations

import logging

from optimizer import solver_index
from optimizer.live_solve import HARD_LIMIT_SEC, LiveSolveLimits, limits_for_device
from optimizer.start_scheduler import other_phases_sec
from runtime_store import cycle_duration_stats

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
logger = logging.getLogger("main")

_cap_warned = False


def current_limits() -> LiveSolveLimits:
    """Limits from the measured solver index and the measured cycles of this platform.

    Until the index is measured (first cycle on a device) the times of the reference device
    apply, as on every device before the index existed.
    """
    platform = cycle_duration_stats.platform_info()["id"]
    measured = solver_index.load(platform)
    try:
        records = cycle_duration_stats.load_records()
    except OSError as exc:
        logger.warning("cycle_stats nicht lesbar (%s) — Zeitbudget ohne Messwerte.", exc)
        records = []
    limits = limits_for_device(
        solver_index.REFERENCE_INDEX if measured is None else measured.index,
        other_phases_sec=other_phases_sec(records, platform=platform),
    )
    _warn_once_when_capped(limits)
    return limits


def _warn_once_when_capped(limits: LiveSolveLimits) -> None:
    global _cap_warned
    if limits.capped_by_budget and not _cap_warned:
        logger.warning(
            "MILP-Zeitgrenze auf %.0f s gekürzt: Dieses Gerät bräuchte bis zu %.0f s "
            "(Solver-Index %.1f), bis zum Takt bleibt nicht so viel Zeit. Schwierige Pläne "
            "können schlechter ausfallen.",
            limits.hard_sec,
            HARD_LIMIT_SEC * limits.solver_index,
            limits.solver_index,
        )
    _cap_warned = limits.capped_by_budget
