"""The Live cycle's MILP solve: one run that stops on quality, then on time.

Outside this scope (scenario runs, savings forecast, regression) ``cbc_solver`` solves in its two
stages as before. Inside ``live_solve_limits`` HiGHS runs once and keeps what it has found:

* until ``quality_after_sec`` it only stops on the proven optimum, so an easy model always gets
  its best plan,
* from then on a proven gap of ``quality_gap`` is enough,
* from ``accept_after_sec`` on the gap of the former second stage (``gapRel``) is enough,
* at ``hard_sec`` the best solution found so far is the plan, whatever its gap.

The times are those of the reference device, multiplied by the solver index of this device
(``optimizer.solver_index``). Measurements and reasons: internal doc ``milp-time-limits-plan``.
"""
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

# Times on the reference device (solver index 1.0).
QUALITY_AFTER_SEC = 1.0
ACCEPT_AFTER_SEC = 5.0
HARD_LIMIT_SEC = 20.0
# From ``QUALITY_AFTER_SEC`` on. Not from the start: 1 % is up to 5 ct per plan, also for models
# that are solved to the optimum in 0.1 s (measured 2026-12-18).
QUALITY_GAP = 0.01
# Other phases of a cycle (reads, matrix) until the platform has measurements.
BOOTSTRAP_OTHER_PHASES_SEC = 30.0

STAGE_SINGLE_RUN = "single_run"
STOP_OPTIMAL = "optimal"
STOP_QUALITY = "quality"
STOP_ACCEPT = "accept"
STOP_LIMIT = "limit"
STOP_NO_RESULT = "no_result"


@dataclass(frozen=True)
class LiveSolveLimits:
    """When the solves of one Live cycle may stop; seconds count from the start of a solve."""

    quality_after_sec: float
    accept_after_sec: float
    hard_sec: float
    solver_index: float
    # True: the time before the tick, not the solver index, sets ``hard_sec``.
    capped_by_budget: bool = False


_limits: ContextVar[LiveSolveLimits | None] = ContextVar("live_solve_limits", default=None)
# Wall clock (``time.perf_counter``) at which the solves of this scope have to be finished.
_deadline: ContextVar[float] = ContextVar("live_solve_deadline", default=math.inf)


def limits_for_device(
    solver_index: float, *, other_phases_sec: float | None = None
) -> LiveSolveLimits:
    """Limits for a device with ``solver_index``.

    ``other_phases_sec``: what a cycle needs besides its solves (``None``: not measured yet).
    Solves and other phases have to fit into the longest early start (``LEAD_MAX_SEC``), so the
    hard limit is capped there. Not at the current lead: the lead follows the measured cycles,
    a solve cut off at the lead could never ask for a longer one.

    A device faster than the reference keeps the reference times: less time would only cost
    plan quality.
    """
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
    """Solves inside run once with ``limits``; all of them together end by ``hard_sec``,
    except that each solve gets at least its ``accept_after_sec``."""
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
    """``|objective − best bound| / |objective|``; None while one of them is unknown."""
    if not (math.isfinite(primal) and math.isfinite(bound)):
        return None
    diff = abs(primal - bound)
    if not diff:
        return 0.0
    return diff / abs(primal) if primal else None


class _StopRule:
    """HiGHS interrupt callback: ends the run once the current gap is good enough.

    Time is the solver's own clock, as for its time limit and for the solver index. PuLP builds
    the model before the run; that can take a while on a slow device and must not count.
    """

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
    """Limits of one solve when ``remaining_sec`` are left for the cycle's solves.

    The gap rules stay well before the hard limit, so a short solve can still end on a good
    plan instead of on time.
    """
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
