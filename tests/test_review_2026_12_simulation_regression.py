"""Scenario Explorer run and its log files (review December 2026, SIM-2, 5, 8, 9)."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest

from simulation import backtesting_log as log
from simulation import backtesting_progress as bp


def test_sim2_a_failing_scenario_stops_the_others(tmp_path, monkeypatch):
    from scripts import run_backtesting as rb

    progress = str(tmp_path / "progress")
    bp.prepare_progress_dir(progress)
    started = []

    def worker(name, *_args, **_kwargs):
        started.append(name)
        if name == "s0":
            raise ValueError("kein Tarif")
        for _ in range(500):  # like the hours of a simulation
            if bp.worker_cancel_requested(bp.worker_progress_path(progress, name)):
                raise bp.BacktestingCancelled(name)
            time.sleep(0.01)
        return name, pd.DataFrame(), None, [], []

    class LatePool(ThreadPoolExecutor):
        """A busy machine (CI): the stopped workers are free before the queue is emptied."""

        def shutdown(self, wait=True, *, cancel_futures=False):
            time.sleep(0.2)
            super().shutdown(wait=wait, cancel_futures=cancel_futures)

    monkeypatch.setattr(rb, "ProcessPoolExecutor", LatePool)
    monkeypatch.setattr(rb, "_run_scenario_worker", worker)
    begin = time.monotonic()
    with pytest.raises(RuntimeError, match="kein Tarif"):
        rb._run_parallel_backtesting(
            [], {f"s{n}": {} for n in range(8)}, {}, pd.Timestamp("2026-01-01"),
            pd.Timestamp("2026-01-31"), None, 2, "sunrise_window", "perfect", None, None,
            progress_file=progress, ladder_specs=[],
        )
    assert time.monotonic() - begin < 4.0
    assert len(started) < 8
    assert not bp.cancel_requested(progress)  # the next run must not find it


def test_sim5_progress_is_written_about_once_a_second(tmp_path, monkeypatch, capsys):
    from scripts import run_backtesting as rb

    clock, written = [100.0], []
    monkeypatch.setattr(rb.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rb, "_write_progress_file", lambda _path, doc: written.append(doc["current"]))
    report = rb._make_progress_printer("Historisch", str(tmp_path / "p.json"))
    for current in range(1, 1001):
        clock[0] += 0.01
        report(current, 1000)
    assert written[0] == 1 and written[-1] == 1000
    assert len(written) <= 12
    assert capsys.readouterr().out.count("\r") == len(written)


def _save(log_dir, cost: float) -> None:
    from simulation.engine import PlausibilityReport

    index = pd.date_range("2025-06-01", periods=2, freq="h")
    log.save_backtesting_log(
        {"live": pd.DataFrame({"sim_cost": [cost, cost]}, index=index)},
        {"live": "Live"},
        {"live": PlausibilityReport()},
        {"start": "2025-06-01", "end": "2025-06-01", "horizon_mode": "sunrise_window"},
        log_dir=str(log_dir),
        booked_consumption={},
    )


def test_sim8_an_interrupted_save_keeps_the_last_pair(tmp_path, monkeypatch):
    _save(tmp_path, 1.0)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    def crash(*_args, **_kwargs):
        raise RuntimeError("crash")

    monkeypatch.setattr(log, "_attach_critical_cases", crash)
    with pytest.raises(RuntimeError, match="crash"):
        _save(tmp_path, 2.0)
    assert {name: (tmp_path / name).read_bytes() for name in before} == before


@pytest.mark.parametrize(("slots", "slot_h"), [(96, 0.25), (24, 1.0)])
def test_sim9_the_load_shift_note_counts_kwh(slots, slot_h):
    from ui.backtesting_results_helpers import _series_slot_h
    from ui.backtesting_scenario_consumption import detect_period_timing_shift

    stamps = [
        str(stamp) for stamp in pd.date_range("2026-01-01", periods=slots, freq=f"{int(slot_h * 60)}min")
    ]
    assert _series_slot_h(stamps) == slot_h
    per_hour = round(1 / slot_h)

    def series(hour: int, kwh: float) -> dict[str, list[float]]:
        """``kwh`` within the one hour ``hour``."""
        return {"pool": [kwh if n // per_hour == hour else 0.0 for n in range(slots)]}

    def shifted(first, second) -> bool:
        return detect_period_timing_shift(first, second, slot_h=slot_h)

    assert shifted(series(2, 4.0), series(12, 4.5))  # 0.5 kWh apart, 8.5 kWh moved
    assert not shifted(series(2, 4.0), series(12, 5.5))  # 1.5 kWh apart
    assert not shifted(series(2, 2.0), series(12, 2.0))  # only 4 kWh moved
