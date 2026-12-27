"""The Live cycle's MILP solve."""
from __future__ import annotations

import logging
import math
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Iterator

import pulp

from optimizer.start_scheduler import LEAD_MAX_SEC

logger = logging.getLogger(__name__)

# Seconds on the reference device.
QUALITY_AFTER_SEC = 1.0
ACCEPT_AFTER_SEC = 5.0
HARD_LIMIT_SEC = 20.0
QUALITY_GAP = 0.01
BOOTSTRAP_OTHER_PHASES_SEC = 30.0

STAGE_SINGLE_RUN = "single_run"
STOP_OPTIMAL = "optimal"
STOP_QUALITY = "quality"
STOP_ACCEPT = "accept"
STOP_LIMIT = "limit"
STOP_NO_RESULT = "no_result"


@dataclass(frozen=True)
class LiveSolveLimits:
    """When the solves of one Live cycle may stop."""

    quality_after_sec: float
    accept_after_sec: float
    hard_sec: float
    solver_index: float
    capped_by_budget: bool = False


_limits: ContextVar[LiveSolveLimits | None] = ContextVar("live_solve_limits", default=None)
# ``time.perf_counter`` seconds.
_deadline: ContextVar[float] = ContextVar("live_solve_deadline", default=math.inf)


def limits_for_device(
    solver_index: float, *, other_phases_sec: float | None = None
) -> LiveSolveLimits:
    """Limits for a device with ``solver_index``."""
    if not (math.isfinite(solver_index) and solver_index > 0):
        raise ValueError(f"solver_index must be a positive number, got {solver_index!r}")
    scale = max(1.0, solver_index)
    other = BOOTSTRAP_OTHER_PHASES_SEC if other_phases_sec is None else other_phases_sec
    budget = max(ACCEPT_AFTER_SEC, LEAD_MAX_SEC - other)
    hard = min(HARD_LIMIT_SEC * scale, budget)
    return LiveSolveLimits(
        quality_after_sec=min(QUALITY_AFTER_SEC * scale, hard),
        accept_after_sec=min(ACCEPT_AFTER_SEC * scale, hard),
        hard_sec=hard,
        solver_index=solver_index,
        capped_by_budget=hard < HARD_LIMIT_SEC * scale,
    )


@contextmanager
def live_solve_limits(limits: LiveSolveLimits) -> Iterator[None]:
    """Use ``limits`` for the solves inside."""
    limits_token = _limits.set(limits)
    deadline_token = _deadline.set(time.perf_counter() + limits.hard_sec)
    try:
        yield
    finally:
        _deadline.reset(deadline_token)
        _limits.reset(limits_token)


def active_limits() -> LiveSolveLimits | None:
    return _limits.get()


def relative_gap(primal: float, bound: float) -> float | None:
    """Relative gap of a solution; None while unknown."""
    if not (math.isfinite(primal) and math.isfinite(bound)):
        return None
    diff = abs(primal - bound)
    if not diff:
        return 0.0
    return diff / abs(primal) if primal else None


class _StopRule:
    def __init__(self, limits: LiveSolveLimits, gap_rel: float) -> None:
        self._limits = limits
        self._gap_rel = gap_rel
        self.reason: str | None = None

    def reason_for(self, elapsed_sec: float, gap: float | None) -> str | None:
        if gap is None:
            return None
        if elapsed_sec >= self._limits.quality_after_sec and gap <= min(QUALITY_GAP, self._gap_rel):
            return STOP_QUALITY
        if elapsed_sec >= self._limits.accept_after_sec and gap <= self._gap_rel:
            return STOP_ACCEPT
        return None

    def __call__(self, _callback_type, _message, data_out, data_in, _user_data) -> None:
        if self.reason is None:
            self.reason = self.reason_for(
                data_out.running_time,
                relative_gap(data_out.mip_primal_bound, data_out.mip_dual_bound),
            )
        if self.reason is not None:
            data_in.user_interrupt = 1


def _limits_for_next_solve(limits: LiveSolveLimits, remaining_sec: float) -> LiveSolveLimits:
    hard = max(limits.accept_after_sec, min(limits.hard_sec, remaining_sec))
    return replace(
        limits,
        quality_after_sec=min(limits.quality_after_sec, hard / 2),
        accept_after_sec=min(limits.accept_after_sec, hard / 2),
        hard_sec=hard,
    )


def solve_single_run(
    prob: pulp.LpProblem, limits: LiveSolveLimits, *, gap_rel: float, msg: bool = False
) -> tuple[str, dict[str, Any]]:
    """Solve ``prob`` once; the PuLP status and the record for the solve log."""
    import highspy

    from optimizer.cbc_solver import build_highs_solver_cmd, incumbent_gap, stopped_at_limit

    limits = _limits_for_next_solve(limits, _deadline.get() - time.perf_counter())
    rule = _StopRule(limits, gap_rel)
    solver = build_highs_solver_cmd(msg=msg, strict=True, time_limit=limits.hard_sec)
    solver.callbackTuple = (rule, None)
    solver.callbacksToActivate = [highspy.cb.HighsCallbackType.kCallbackMipInterrupt]
    t0 = time.perf_counter()
    prob.solve(solver)
    elapsed = time.perf_counter() - t0
    status = pulp.LpStatus[prob.status]
    gap = None
    if stopped_at_limit(prob):
        stop = rule.reason or STOP_LIMIT
        gap = incumbent_gap(prob, "highs")
    elif status == "Not Solved":
        at_limit = prob.solverModel.getModelStatus() == highspy.HighsModelStatus.kTimeLimit
        stop = STOP_LIMIT if at_limit else STOP_NO_RESULT
    else:
        stop = STOP_OPTIMAL
    record = {
        "stage": STAGE_SINGLE_RUN,
        "stop": stop,
        "elapsed_sec": round(elapsed, 3),
        "gap": None if gap is None else round(gap, 5),
        "gap_rel": gap_rel,
        "quality_after_sec": round(limits.quality_after_sec, 2),
        "accept_after_sec": round(limits.accept_after_sec, 2),
        "hard_limit_sec": round(limits.hard_sec, 2),
        "solver_index": round(limits.solver_index, 2),
        "final_status": status,
    }
    _log_stop(record)
    return status, record


def _log_stop(record: dict[str, Any]) -> None:
    if record["stop"] in (STOP_OPTIMAL, STOP_QUALITY):
        return
    if record["stop"] == STOP_NO_RESULT:
        logger.error("MILP ohne Ergebnis beendet (Solver-Status %s).", record["final_status"])
        return
    gap = record["gap"]
    logger.log(
        logging.WARNING if record["stop"] == STOP_LIMIT else logging.INFO,
        "MILP nach %.1f s beendet (%s): %s",
        record["elapsed_sec"],
        "Zeitgrenze" if record["stop"] == STOP_LIMIT else "Abstand klein genug",
        "keine Lösung" if record["final_status"] != "Optimal"
        else "Abstand zum Optimum unbekannt" if gap is None
        else f"Plan höchstens {gap * 100:.1f} % vom Optimum entfernt",
    )
