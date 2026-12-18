"""Solver index: frozen benchmark set, measurement, storage, limits of the Live cycle."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import pulp
import pytest

from live_cycle import solve_limits
from optimizer import solver_index
from optimizer.solver_benchmark_set import CASES, build_case
from optimizer.start_scheduler import other_phases_sec
from runtime_store import cycle_duration_stats
from ui import solver_performance_view


@pytest.fixture
def index_file(tmp_path, monkeypatch):
    path = tmp_path / "solver_index.json"
    monkeypatch.setattr(solver_index, "index_path", lambda: path)
    monkeypatch.setattr(cycle_duration_stats, "platform_info", lambda: {"id": "dev"})
    monkeypatch.setattr(cycle_duration_stats, "stats_path", lambda: tmp_path / "cycle_stats.jsonl")
    monkeypatch.setattr(solve_limits, "_cap_warned", False)
    monkeypatch.setattr(solver_index, "_last_failure", None)
    return path


def _result(index: float = 2.2, platform: str = "dev", **extra) -> solver_index.SolverIndex:
    return solver_index.SolverIndex(index, platform, "2026-12-18T17:00:00", (1.0,) * len(CASES), **extra)


def _cycle(milp: float | None, total: float, **extra) -> dict:
    start = datetime(2026, 12, 18, 12, 0)
    return {
        "tick": start.isoformat(), "trigger": "quarter_hour", "outcome": "ok", "platform": "dev",
        "events": [], "started_at": start.isoformat(),
        "ready_at": (start + timedelta(seconds=total)).isoformat(), "milp_sec": milp, **extra,
    }


def test_benchmark_set_is_frozen():
    """The reference times belong to these optima: a changed model needs a new SET_VERSION."""
    case = CASES[4]
    prob = build_case(case)
    prob.solve(pulp.HiGHS(msg=False, threads=1))
    assert pulp.value(prob.objective) == pytest.approx(-52.0835, abs=0.01)
    assert [(c.seed, c.slots, c.grid_limit_kw) for c in CASES] == [
        (1, 96, 4.0), (2, 96, 4.0), (5, 96, 4.0), (6, 96, 4.0),
        (2, 144, 4.0), (2, 96, 6.0), (5, 96, 6.0), (6, 96, 6.0),
    ]


def test_index_is_the_geometric_mean_of_the_ratios():
    times = [c.reference_sec * (4.0 if i % 2 else 1.0) for i, c in enumerate(CASES)]
    assert solver_index.index_from_seconds(times) == pytest.approx(2.0)
    with pytest.raises(ValueError, match="benchmark models"):
        solver_index.index_from_seconds([1.0])


def test_measure_takes_the_faster_of_two_rounds(monkeypatch):
    rounds = iter([c.reference_sec * 3 for c in CASES] + [c.reference_sec * 2 for c in CASES])
    monkeypatch.setattr(solver_index, "_solve_seconds", lambda case: next(rounds))
    result = solver_index.measure("dev")
    assert result.index == pytest.approx(2.0)
    assert result.lower_bound is False


def test_slow_device_is_measured_once_and_marked(monkeypatch):
    calls = []
    monkeypatch.setattr(
        solver_index, "_solve_seconds",
        lambda case: calls.append(case) or solver_index.CASE_TIME_LIMIT_SEC,
    )
    assert solver_index.measure("dev").lower_bound is True
    assert len(calls) == len(CASES)


def test_index_is_stored_per_platform(index_file):
    solver_index.save(_result())
    assert solver_index.load("dev") == _result()
    assert solver_index.load("other") is None


def test_index_of_another_set_is_measured_again(index_file):
    solver_index.save(_result())
    raw = json.loads(index_file.read_text(encoding="utf-8"))
    index_file.write_text(json.dumps({**raw, "set_version": 0}), encoding="utf-8")
    assert solver_index.load("dev") is None


@pytest.mark.parametrize("content", ["{", "[]", '{"set_version": 1, "platform": "dev", "index": -1}'])
def test_broken_index_file_is_reported(index_file, caplog, content):
    index_file.write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert solver_index.load("dev") is None
    assert "nicht lesbar" in caplog.text


def test_measured_only_once_and_only_with_enough_idle_time(index_file, monkeypatch):
    calls = []
    monkeypatch.setattr(solver_index, "measure", lambda platform: calls.append(platform) or _result())
    solver_index.measure_if_due(datetime.now() + timedelta(seconds=60))
    assert calls == []
    solver_index.measure_if_due(datetime.now() + timedelta(seconds=800))
    solver_index.measure_if_due(datetime.now() + timedelta(seconds=800))
    assert calls == ["dev"]
    assert solver_index.load("dev") is not None


def test_failed_measurement_is_not_repeated_after_every_cycle(index_file, monkeypatch):
    calls = []

    def failing(platform):
        calls.append(platform)
        raise RuntimeError("no result")

    monkeypatch.setattr(solver_index, "measure", failing)
    start_at = datetime.now() + timedelta(seconds=800)
    with pytest.raises(RuntimeError):
        solver_index.measure_if_due(start_at)
    solver_index.measure_if_due(start_at)
    assert calls == ["dev"]
    monkeypatch.setattr(solver_index, "_last_failure", datetime.now() - timedelta(hours=25))
    with pytest.raises(RuntimeError):
        solver_index.measure_if_due(start_at)


def test_model_without_a_solution_in_time_counts_with_the_limit(monkeypatch):
    monkeypatch.setattr(solver_index, "CASE_TIME_LIMIT_SEC", 0.001)
    assert solver_index._solve_seconds(CASES[0]) == 0.001


def test_other_phases_leave_out_the_solver_time():
    rows = [_cycle(milp=10.0, total=14.0) for _ in range(8)]
    assert other_phases_sec(rows, platform="dev") == pytest.approx(4.0)
    assert other_phases_sec(rows[:7], platform="dev") is None
    old = [_cycle(milp=None, total=14.0) for _ in range(20)]
    assert other_phases_sec(old, platform="dev") is None
    cold = [_cycle(milp=1.0, total=60.0, events=["cold_start"])]
    assert other_phases_sec(rows + cold, platform="dev") == pytest.approx(4.0)


def test_cycle_limits_use_index_and_records(index_file, caplog):
    assert solve_limits.current_limits().solver_index == 1.0
    solver_index.save(_result(index=4.0))
    cycle_duration_stats.stats_path().write_text(
        "".join(json.dumps(_cycle(milp=10.0, total=50.0)) + "\n" for _ in range(8)), encoding="utf-8"
    )
    with caplog.at_level(logging.WARNING, logger="main"):
        limits = solve_limits.current_limits()
        solve_limits.current_limits()
    assert limits.hard_sec == pytest.approx(50.0)
    assert caplog.text.count("MILP-Zeitgrenze auf 50 s gekürzt") == 1


def test_cycle_record_holds_solver_time_and_limit(index_file):
    with cycle_duration_stats.cycle_stats_session(trigger="quarter_hour", version="x"):
        cycle_duration_stats.note_solves(
            [{"elapsed_sec": 1.5, "stop": "quality"}, {"elapsed_sec": 2.0, "stop": "limit"}]
        )
    (row,) = cycle_duration_stats.load_records()
    assert row["milp_sec"] == pytest.approx(3.5)
    assert row["milp_limit_hit"] is True
    summary = cycle_duration_stats.milp_limit_summary(
        [row, _cycle(1.0, 2.0)], now=datetime.now(), window=timedelta(hours=24)
    )
    assert summary == {"cycles": 1, "limit_hit": 1}


def test_performance_view(index_file):
    now = datetime(2026, 12, 18, 13, 0)
    lines, warning = solver_performance_view.performance_lines(now)
    assert "noch nicht gemessen" in lines[0] and warning is None
    solver_index.save(_result())
    rows = [_cycle(1.0, 2.0, milp_limit_hit=i < 2) for i in range(20)]
    cycle_duration_stats.stats_path().write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    lines, warning = solver_performance_view.performance_lines(now)
    assert "2,2" in lines[0]
    assert lines[1].endswith("2 von 20")
    assert "2 von 20" in warning


def test_arm_core_type_tells_devices_apart(monkeypatch, tmp_path):
    """A Pi 4 and a Pi 5 both have no model name; the index must not move between them."""
    cpuinfo = tmp_path / "cpuinfo"
    real_path = cycle_duration_stats.Path
    monkeypatch.setattr(
        cycle_duration_stats, "Path",
        lambda value: cpuinfo if str(value) == "/proc/cpuinfo" else real_path(value),
    )
    models = set()
    for part in ("0xd08", "0xd0b"):
        cpuinfo.write_text(f"processor\t: 0\nCPU part\t: {part}\n", encoding="utf-8")
        models.add(cycle_duration_stats._cpu_model())
    assert len(models) == 2
