"""MILP solver options (HiGHS default; optional CBC). Two-stage: strict → gapRel."""
from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator, Literal

import pulp

from optimizer.cbc_events import maybe_record_strict_timing
from optimizer.live_solve import active_limits, relative_gap, solve_single_run
from runtime_store.env_vars import is_truthy, read_env

logger = logging.getLogger(__name__)

DEFAULT_CBC_GAP_REL = 0.10
DEFAULT_CBC_STRICT_TIME_LIMIT_SEC = 5.0
# Wall clock. The solve runs in the live cycle, so a stage without a limit could block it for good.
GAP_STAGE_TIME_LIMIT_SEC = 15.0
# Strict limit of the savings forecast (``optimizer.sim_costs``): its plan is only shown, the
# cycle's setpoints are already sent.
SAVINGS_STRICT_TIME_LIMIT_SEC = 3.0
DEFAULT_MILP_SOLVER: Literal["cbc", "highs"] = "highs"
VALID_MILP_SOLVERS = frozenset({"cbc", "highs"})

_CBC_ENV_SUFFIXES = (
    "CBC_GAP_REL",
    "CBC_GAP_ABS",
    "CBC_STRICT",
    "CBC_STRICT_TIME_LIMIT_SEC",
    "CBC_PRIMAL_TOLERANCE",
    "CBC_INTEGER_TOLERANCE",
)

ENV_GAP_REL = "EARNIE_CBC_GAP_REL"
ENV_GAP_ABS = "EARNIE_CBC_GAP_ABS"
ENV_STRICT_TIME_LIMIT = "EARNIE_CBC_STRICT_TIME_LIMIT_SEC"
ENV_MILP_SOLVER = "EARNIE_MILP_SOLVER"
HIGHS_THREADS = 1

_cbc_gap_rel_override: ContextVar[float | None] = ContextVar(
    "cbc_gap_rel_override",
    default=None,
)
_cbc_strict_time_limit_override: ContextVar[float | None] = ContextVar(
    "cbc_strict_time_limit_override",
    default=None,
)
_milp_solver_override: ContextVar[str | None] = ContextVar(
    "milp_solver_override",
    default=None,
)
# Per-solve records of ``solve_with_strict_fallback`` while a caller collects them (live cycle,
# recorder replay); ``None`` = not collecting.
_solve_log: ContextVar[list[dict[str, Any]] | None] = ContextVar("milp_solve_log", default=None)


def begin_solve_log() -> None:
    """Start collecting one record per ``solve_with_strict_fallback`` call (replaces a running log)."""
    _solve_log.set([])


def take_solve_log() -> list[dict[str, Any]]:
    """Return the collected solve records and stop collecting."""
    collected = _solve_log.get()
    _solve_log.set(None)
    return list(collected) if collected else []


def _append_solve_record(record: dict[str, Any]) -> None:
    collected = _solve_log.get()
    if collected is not None:
        collected.append(record)


def stopped_at_limit(prob: pulp.LpProblem) -> bool:
    """True when the solver returned a solution it did not prove optimal (time or iteration limit).

    PuLP reports such a stop as ``Optimal`` for HiGHS and CBC; only the solution status tells
    it apart (``LpSolutionIntegerFeasible`` instead of ``LpSolutionOptimal``).
    """
    return prob.status == pulp.LpStatusOptimal and prob.sol_status == pulp.LpSolutionIntegerFeasible


def incumbent_gap(prob: pulp.LpProblem, backend: str) -> float | None:
    """Relative MIP gap of the solution a stopped solve left in ``prob``; None when unknown.

    ``|objective − best bound| / |objective|`` from the HiGHS model, the measure HiGHS itself
    stops on (``mip_rel_gap``). Unknown for CBC (PuLP does not hand its bound back) and for an
    objective of 0 that the bound does not meet.
    """
    if backend != "highs":
        return None
    solver_model = getattr(prob, "solverModel", None)
    if solver_model is None:
        return None
    info = solver_model.getInfo()
    return relative_gap(float(info.objective_function_value), float(info.mip_dual_bound))


# Strict-stage status of a solve stopped at its time limit (PuLP calls it ``Optimal``).
STRICT_STATUS_TIME_LIMIT = "TimeLimit"
# ``stage`` of a solve whose plan is the strict stage's solution at its time limit.
STAGE_STRICT_INCUMBENT = "strict_incumbent"
STATUS_INFEASIBLE = pulp.LpStatus[pulp.LpStatusInfeasible]


def _objective_value(prob: pulp.LpProblem) -> float | None:
    if prob.status != pulp.LpStatusOptimal:
        return None
    value = pulp.value(prob.objective)
    return None if value is None else round(float(value), 4)


def _read_optional_float_env(suffix: str) -> float | None:
    raw = read_env(suffix)
    if not raw:
        return None
    return float(raw)


def _is_strict_cbc_mode() -> bool:
    return is_truthy("CBC_STRICT")


def resolve_cbc_gap_rel() -> float:
    """Relativer MIP-Gap für Stufe 2 (und Default ohne Strict-Versuch)."""
    if _is_strict_cbc_mode():
        return DEFAULT_CBC_GAP_REL
    env_gap = _read_optional_float_env("CBC_GAP_REL")
    if env_gap is not None:
        return env_gap
    ctx_gap = _cbc_gap_rel_override.get()
    if ctx_gap is not None:
        return ctx_gap
    return DEFAULT_CBC_GAP_REL


def resolve_cbc_strict_time_limit_sec() -> float:
    """Zeitlimit für Strict-Stufe; 0 = Strict-Versuch überspringen."""
    if _is_strict_cbc_mode():
        return 0.0
    env_limit = _read_optional_float_env("CBC_STRICT_TIME_LIMIT_SEC")
    if env_limit is not None:
        return max(0.0, float(env_limit))
    ctx_limit = _cbc_strict_time_limit_override.get()
    if ctx_limit is not None:
        return max(0.0, float(ctx_limit))
    return DEFAULT_CBC_STRICT_TIME_LIMIT_SEC


def set_cbc_gap_rel_override(gap_rel: float | None) -> Token:
    return _cbc_gap_rel_override.set(gap_rel)


def reset_cbc_gap_rel_override(token: Token) -> None:
    _cbc_gap_rel_override.reset(token)


def set_cbc_strict_time_limit_override(seconds: float | None) -> Token:
    return _cbc_strict_time_limit_override.set(seconds)


def reset_cbc_strict_time_limit_override(token: Token) -> None:
    _cbc_strict_time_limit_override.reset(token)


@contextmanager
def strict_time_limit_at_most(seconds: float) -> Iterator[None]:
    """Cap the strict limit of the solves inside at ``seconds``; a shorter limit in force stays.

    ``EARNIE_CBC_STRICT_TIME_LIMIT_SEC`` and strict mode (``EARNIE_CBC_STRICT``) take precedence,
    as for every override of the strict limit.
    """
    token = set_cbc_strict_time_limit_override(
        min(float(seconds), resolve_cbc_strict_time_limit_sec())
    )
    try:
        yield
    finally:
        reset_cbc_strict_time_limit_override(token)


def _normalize_milp_solver(raw: str) -> Literal["cbc", "highs"]:
    name = raw.strip().lower()
    if name not in VALID_MILP_SOLVERS:
        raise ValueError(
            f"Unknown MILP solver {raw!r}; expected one of {sorted(VALID_MILP_SOLVERS)}."
        )
    return name  # type: ignore[return-value]


def resolve_milp_solver() -> Literal["cbc", "highs"]:
    """Env EARNIE_MILP_SOLVER first, then SE ContextVar, else HiGHS default."""
    env_raw = read_env("MILP_SOLVER")
    if env_raw:
        return _normalize_milp_solver(env_raw)
    ctx = _milp_solver_override.get()
    if ctx:
        return _normalize_milp_solver(ctx)
    return DEFAULT_MILP_SOLVER


def set_milp_solver_override(solver: str | None) -> Token:
    return _milp_solver_override.set(solver)


def reset_milp_solver_override(token: Token) -> None:
    _milp_solver_override.reset(token)


def _require_highs_available() -> None:
    solver = pulp.HiGHS(msg=False)
    if not solver.available():
        raise RuntimeError(
            "MILP solver 'highs' selected but HiGHS is not available. "
            "Install with: pip install highspy  (or pip install -e \".[highs]\")"
        )


def build_highs_solver_cmd(
    *,
    msg: bool = False,
    strict: bool = False,
    gap_rel: float | None = None,
    time_limit: float | None = None,
) -> pulp.LpSolver:
    """Build PuLP HiGHS (highspy) solver; threads=1 for fair SE multi-worker runs."""
    _require_highs_available()
    kwargs: dict[str, Any] = {"msg": msg, "threads": HIGHS_THREADS}
    if time_limit is not None and time_limit > 0:
        kwargs["timeLimit"] = time_limit
    gap_abs = _read_optional_float_env("CBC_GAP_ABS")
    if gap_abs is not None:
        kwargs["gapAbs"] = gap_abs
    if not strict:
        kwargs["gapRel"] = resolve_cbc_gap_rel() if gap_rel is None else gap_rel
    return pulp.HiGHS(**kwargs)


def _append_env_options(settings: dict[str, Any]) -> None:
    gap_abs = _read_optional_float_env("CBC_GAP_ABS")
    if gap_abs is not None:
        settings["gapAbs"] = gap_abs
    options: list[str] = []
    primal = _read_optional_float_env("CBC_PRIMAL_TOLERANCE")
    if primal is not None:
        options.append(f"primalTolerance={primal}")
    integer = _read_optional_float_env("CBC_INTEGER_TOLERANCE")
    if integer is not None:
        options.append(f"integerTolerance={integer}")
    if options:
        settings["options"] = options


def build_cbc_solver_cmd(
    *,
    msg: bool = False,
    strict: bool = False,
    gap_rel: float | None = None,
    time_limit: float | None = None,
) -> pulp.PULP_CBC_CMD:
    settings: dict[str, Any] = {"msg": msg}
    if time_limit is not None and time_limit > 0:
        settings["timeLimit"] = time_limit
    if strict:
        _append_env_options(settings)
        return pulp.PULP_CBC_CMD(**settings)

    settings["gapRel"] = resolve_cbc_gap_rel() if gap_rel is None else gap_rel
    _append_env_options(settings)
    return pulp.PULP_CBC_CMD(**settings)


def cbc_solver_settings_resolved() -> dict[str, Any]:
    """Effektive Einstellungen für Stufe 2 inkl. Strict-Zeitlimit."""
    settings: dict[str, Any] = {
        "gapRel": resolve_cbc_gap_rel(),
        "strict_time_limit_sec": resolve_cbc_strict_time_limit_sec(),
    }
    gap_abs = _read_optional_float_env("CBC_GAP_ABS")
    if gap_abs is not None:
        settings["gapAbs"] = gap_abs
    if _is_strict_cbc_mode():
        settings["strict"] = True
    return settings


def cbc_solver_settings_from_env() -> dict[str, Any]:
    """Nur explizite Env-Overrides (für Diagnose/Benchmarks)."""
    if _is_strict_cbc_mode():
        return {"strict": True}
    settings: dict[str, Any] = {}
    gap_rel = _read_optional_float_env("CBC_GAP_REL")
    if gap_rel is not None:
        settings["gapRel"] = gap_rel
    limit = _read_optional_float_env("CBC_STRICT_TIME_LIMIT_SEC")
    if limit is not None:
        settings["strict_time_limit_sec"] = limit
    gap_abs = _read_optional_float_env("CBC_GAP_ABS")
    if gap_abs is not None:
        settings["gapAbs"] = gap_abs
    return settings


def _build_solver_cmd(
    *,
    backend: Literal["cbc", "highs"],
    msg: bool = False,
    strict: bool = False,
    gap_rel: float | None = None,
    time_limit: float | None = None,
) -> pulp.LpSolver:
    if backend == "highs":
        return build_highs_solver_cmd(
            msg=msg,
            strict=strict,
            gap_rel=gap_rel,
            time_limit=time_limit,
        )
    return build_cbc_solver_cmd(
        msg=msg,
        strict=strict,
        gap_rel=gap_rel,
        time_limit=time_limit,
    )


def solve_with_strict_fallback(
    prob: pulp.LpProblem,
    *,
    msg: bool = False,
    verbose: bool = False,
) -> str:
    """
    Zweistufig: kurzer Strict-Lauf, bei fehlender Optimalität Fallback auf gapRel.
    EARNIE_CBC_STRICT=1: nur Strict ohne Limit (Benchmarks).
    Backend: resolve_milp_solver() → highs (default) or cbc.

    A strict stage stopped at its time limit is not proven optimal, although PuLP reports it
    as ``Optimal`` (``stopped_at_limit``). Its solution is used when its gap to the best bound
    is within ``gapRel`` (``incumbent_gap``; stage ``strict_incumbent``, event ``strict_slow``):
    that is the gap stage's own criterion, and the gap stage would start from nothing and
    return the first solution inside it, usually a worse one. Such a plan depends on CPU speed
    and load; the solve log marks it (``strict_time_limit_hit``, ``strict_incumbent_gap``).

    Without a solution inside ``gapRel`` at the limit (none, a wider gap, or a gap that is not
    known, as with CBC) the gap stage solves again with ``gapRel`` (``strict_fallback``,
    ``strict_status`` ``TimeLimit``) and its plan is used; it ends on the gap, so the plan is
    reproducible unless the gap stage itself reaches ``GAP_STAGE_TIME_LIMIT_SEC``
    (``gap_time_limit_hit`` in the solve log). Without any solution within that limit the status
    is not ``Optimal``.

    A strict stage that proves the model ``Infeasible`` ends the solve: the gap stage could not
    find a solution either.

    The Live cycle solves in one run instead (``optimizer.live_solve``). The two stages remain
    for CBC, whose run PuLP cannot end on a rule, and for an explicit strict limit
    (``EARNIE_CBC_STRICT_TIME_LIMIT_SEC``).
    """
    backend = resolve_milp_solver()
    record: dict[str, Any] = {"backend": backend}

    if _is_strict_cbc_mode():
        return _solve_strict_unlimited(prob, backend, msg, record)

    live_limits = active_limits()
    if (
        live_limits is not None
        and backend == "highs"
        and _read_optional_float_env("CBC_STRICT_TIME_LIMIT_SEC") is None
    ):
        status, single_run = solve_single_run(
            prob, live_limits, gap_rel=resolve_cbc_gap_rel(), msg=msg
        )
        record.update(single_run, objective=_objective_value(prob))
        _append_solve_record(record)
        return status

    strict_limit = resolve_cbc_strict_time_limit_sec()
    gap_rel = resolve_cbc_gap_rel()

    if strict_limit > 0:
        status = _solve_strict_stage(
            prob, backend, msg, record, strict_limit=strict_limit, gap_rel=gap_rel
        )
        if status is not None:
            return status
        if verbose:
            label = "HiGHS" if backend == "highs" else "CBC"
            print(
                f"{label} strict ({strict_limit:.1f} s) Status {record['strict_status']} "
                f"→ Fallback gapRel={gap_rel * 100:.1f}%"
            )
    return _solve_gap_stage(prob, backend, msg, record, gap_rel=gap_rel)


def _solve_strict_unlimited(
    prob: pulp.LpProblem, backend: str, msg: bool, record: dict[str, Any]
) -> str:
    """``EARNIE_CBC_STRICT=1``: one strict solve without a time limit (benchmarks)."""
    t0 = time.perf_counter()
    prob.solve(_build_solver_cmd(backend=backend, msg=msg, strict=True))
    status = pulp.LpStatus[prob.status]
    record.update(
        stage="strict_unlimited",
        strict_elapsed_sec=round(time.perf_counter() - t0, 3),
        final_status=status,
        objective=_objective_value(prob),
    )
    _append_solve_record(record)
    return status


def _solve_strict_stage(
    prob: pulp.LpProblem,
    backend: str,
    msg: bool,
    record: dict[str, Any],
    *,
    strict_limit: float,
    gap_rel: float,
) -> str | None:
    """Strict stage with time limit; the final status, or ``None`` when the gap stage must run."""
    t0 = time.perf_counter()
    prob.solve(
        _build_solver_cmd(
            backend=backend,
            msg=msg,
            strict=True,
            time_limit=strict_limit,
        )
    )
    elapsed = time.perf_counter() - t0
    limit_hit = stopped_at_limit(prob)
    status = STRICT_STATUS_TIME_LIMIT if limit_hit else pulp.LpStatus[prob.status]
    gap_at_limit = incumbent_gap(prob, backend) if limit_hit else None
    keep_incumbent = gap_at_limit is not None and gap_at_limit <= gap_rel
    record.update(
        strict_limit_sec=strict_limit,
        strict_elapsed_sec=round(elapsed, 3),
        strict_status=status,
        strict_time_limit_hit=limit_hit,
    )
    if limit_hit:
        record["strict_incumbent_gap"] = (
            None if gap_at_limit is None else round(gap_at_limit, 5)
        )
    if status == STATUS_INFEASIBLE:
        # Proven: a wider gap cannot make the model feasible, a second solve only costs time.
        record.update(stage="strict", final_status=status, objective=None)
        _append_solve_record(record)
        return status
    maybe_record_strict_timing(
        strict_limit_sec=strict_limit,
        strict_elapsed_sec=elapsed,
        strict_status=status,
        gap_rel=gap_rel,
        time_limit_hit=limit_hit,
        incumbent_gap=gap_at_limit,
        incumbent_kept=keep_incumbent,
    )
    if status == "Optimal":
        record.update(stage="strict", final_status=status, objective=_objective_value(prob))
        _append_solve_record(record)
        return status
    if keep_incumbent:
        final_status = pulp.LpStatus[prob.status]
        record.update(
            stage=STAGE_STRICT_INCUMBENT,
            final_status=final_status,
            objective=_objective_value(prob),
        )
        _append_solve_record(record)
        return final_status
    return None


def _solve_gap_stage(
    prob: pulp.LpProblem, backend: str, msg: bool, record: dict[str, Any], *, gap_rel: float
) -> str:
    """Gap stage: solve with ``gapRel`` up to ``GAP_STAGE_TIME_LIMIT_SEC``."""
    t0 = time.perf_counter()
    prob.solve(
        _build_solver_cmd(
            backend=backend,
            msg=msg,
            gap_rel=gap_rel,
            time_limit=GAP_STAGE_TIME_LIMIT_SEC,
        )
    )
    final_status = pulp.LpStatus[prob.status]
    record.update(
        stage="gap",
        gap_rel=gap_rel,
        gap_elapsed_sec=round(time.perf_counter() - t0, 3),
        gap_time_limit_hit=stopped_at_limit(prob),
        final_status=final_status,
        objective=_objective_value(prob),
    )
    _append_solve_record(record)
    return final_status


def clear_cbc_solver_env() -> None:
    for suffix in _CBC_ENV_SUFFIXES:
        os.environ.pop(f"EARNIE_{suffix}", None)
    os.environ.pop("EARNIE_MILP_SOLVER", None)


def apply_cbc_solver_env(
    *,
    gap_rel: float | None = None,
    gap_abs: float | None = None,
    strict: bool = False,
    strict_time_limit_sec: float | None = None,
    primal_tolerance: float | None = None,
    integer_tolerance: float | None = None,
) -> None:
    clear_cbc_solver_env()
    if strict:
        os.environ["EARNIE_CBC_STRICT"] = "1"
    if gap_rel is not None:
        os.environ["EARNIE_CBC_GAP_REL"] = str(gap_rel)
    if gap_abs is not None:
        os.environ["EARNIE_CBC_GAP_ABS"] = str(gap_abs)
    if strict_time_limit_sec is not None:
        os.environ["EARNIE_CBC_STRICT_TIME_LIMIT_SEC"] = str(strict_time_limit_sec)
    if primal_tolerance is not None:
        os.environ["EARNIE_CBC_PRIMAL_TOLERANCE"] = str(primal_tolerance)
    if integer_tolerance is not None:
        os.environ["EARNIE_CBC_INTEGER_TOLERANCE"] = str(integer_tolerance)
