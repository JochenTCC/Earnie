"""Solver index: how much longer this device needs for a MILP than the reference device."""
from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pulp

from optimizer.solver_benchmark_set import CASES, SET_VERSION, BenchmarkCase, build_case
from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

INDEX_FILENAME = "solver_index.json"
REFERENCE_INDEX = 1.0
CASE_TIME_LIMIT_SEC = 30.0
SECOND_ROUND_MAX_SEC = 60.0
MIN_IDLE_SEC = len(CASES) * CASE_TIME_LIMIT_SEC + 60.0
RETRY_AFTER = timedelta(hours=24)

_last_failure: datetime | None = None


@dataclass(frozen=True)
class SolverIndex:
    index: float
    platform: str
    measured_at: str
    seconds: tuple[float, ...]
    lower_bound: bool = False


def index_path() -> Path:
    return Path(runtime_path(INDEX_FILENAME))


def index_from_seconds(seconds: list[float]) -> float:
    """Solver index from solve times (s)."""
    if len(seconds) != len(CASES):
        raise ValueError(f"{len(seconds)} times for {len(CASES)} benchmark models")
    logs = [math.log(sec / case.reference_sec) for sec, case in zip(seconds, CASES)]
    return math.exp(sum(logs) / len(logs))


def _solve_seconds(case: BenchmarkCase) -> float:
    from optimizer.cbc_solver import build_highs_solver_cmd

    prob = build_case(case)
    prob.solve(build_highs_solver_cmd(strict=True, time_limit=CASE_TIME_LIMIT_SEC))
    seconds = float(prob.solverModel.getRunTime())
    if seconds >= CASE_TIME_LIMIT_SEC:
        return CASE_TIME_LIMIT_SEC
    if prob.status != pulp.LpStatusOptimal:
        raise RuntimeError(
            f"benchmark model {case.seed}/{case.slots} ended with {pulp.LpStatus[prob.status]}"
        )
    return seconds


def measure(platform: str) -> SolverIndex:
    """Measure the solver index on this device."""
    seconds = [_solve_seconds(case) for case in CASES]
    if sum(seconds) <= SECOND_ROUND_MAX_SEC:
        seconds = [min(sec, _solve_seconds(case)) for sec, case in zip(seconds, CASES)]
    return SolverIndex(
        index=round(index_from_seconds(seconds), 2),
        platform=platform,
        measured_at=datetime.now().isoformat(timespec="seconds"),
        seconds=tuple(round(sec, 3) for sec in seconds),
        lower_bound=max(seconds) >= CASE_TIME_LIMIT_SEC,
    )


def save(result: SolverIndex, path: Path | None = None) -> None:
    target = path or index_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"set_version": SET_VERSION, **result.__dict__}, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, target)


def load(platform: str, path: Path | None = None) -> SolverIndex | None:
    """The index measured on ``platform`` with the current set; ``None``: measure (again)."""
    source = path or index_path()
    if not source.is_file():
        return None
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        if raw["set_version"] != SET_VERSION or raw["platform"] != platform:
            return None
        index = float(raw["index"])
        if not (math.isfinite(index) and index > 0):
            raise ValueError(f"index {index!r}")
        return SolverIndex(
            index=index,
            platform=platform,
            measured_at=str(raw["measured_at"]),
            seconds=tuple(float(sec) for sec in raw["seconds"]),
            lower_bound=bool(raw["lower_bound"]),
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("%s nicht lesbar (%s) — der Solver-Index wird neu gemessen.", source, exc)
        return None


def measure_if_due(start_at: datetime) -> SolverIndex | None:
    """Measure before ``start_at`` when this platform has no index yet."""
    global _last_failure
    from optimizer.cbc_solver import resolve_milp_solver
    from runtime_store.cycle_duration_stats import platform_info
    from runtime_store.planning_clock import elapsed_sec

    if resolve_milp_solver() != "highs":
        return None
    platform = platform_info()["id"]
    if load(platform) is not None:
        return None
    if _last_failure is not None and datetime.now() - _last_failure < RETRY_AFTER:
        return None
    idle = elapsed_sec(start_at, datetime.now())
    if idle < MIN_IDLE_SEC:
        logger.info(
            "Solver-Index noch nicht gemessen: nur %.0f s bis zum nächsten Start.", idle
        )
        return None
    try:
        result = measure(platform)
        save(result)
    except Exception:
        _last_failure = datetime.now()
        raise
    logger.info(
        "Solver-Index gemessen: %s%.2f (1,0 = Referenz-PC, 2,0 = doppelte Rechenzeit).",
        "mindestens " if result.lower_bound else "",
        result.index,
    )
    return result
