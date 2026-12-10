"""Cycle capture (``tests/main_cycle_capture.py``): normalization and determinism.

The capture is the proof tool for refactors of ``main._main_cycle``
(``docs/dev/done/main-cycle-split.md`` §5); it is only useful when two runs of the same
scenario on the same code give the same capture.
"""
from __future__ import annotations

import pytest

from tests import main_cycle_capture as mcc
from tests.early_start_equivalence import diff, seed_runtime


def test_normalize_drops_durations_wall_clock_and_runtime_path(tmp_path):
    runtime = tmp_path / "run"
    capture = {
        "logs": [
            ["cycle_timing", "INFO", "cycle_timing: total=1.234s slot=x | prepare=0.5s"],
            ["main", "INFO", f"saved to {runtime}\\state.json"],
        ],
        "recorder_line": {
            "timestamp": "2026-10-15T15:00:00",
            "outputs": {"solver": [{"stage": "strict", "strict_elapsed_sec": 0.4}]},
        },
    }
    out = mcc.normalize(capture, runtime)
    assert out["logs"] == [["main", "INFO", "saved to <runtime>\\state.json"]]
    assert out["recorder_line"] == {"outputs": {"solver": [{"stage": "strict"}]}}


def test_compare_reports_a_changed_log_line(tmp_path):
    import json

    a, b = tmp_path / "a", tmp_path / "b"
    for folder, text in ((a, "x"), (b, "y")):
        folder.mkdir()
        for name in mcc.SCENARIOS:
            (folder / f"{name}.json").write_text(
                json.dumps({"logs": [["main", "INFO", text]]}), encoding="utf-8"
            )
    differences = mcc.compare(a, b)
    assert len(differences) == len(mcc.SCENARIOS)
    assert all("/logs[0][2]" in line for line in differences)


@pytest.mark.slow
def test_same_scenario_twice_gives_the_same_capture(tmp_path):
    # ImportError: Windows Smart App Control may block time-machine's native extension.
    pytest.importorskip("time_machine", exc_type=ImportError)
    seed = seed_runtime(tmp_path, mcc.CAPTURE_TICK)
    first = mcc.run_scenario(seed, tmp_path / "one", "early_start")
    second = mcc.run_scenario(seed, tmp_path / "two", "early_start")
    assert first["writes"], "cycle wrote no setpoints"
    assert first["recorder_line"], "recorder wrote no cycle line"
    assert "hold" in first["timer_phases"]
    assert any(line[0] == "main" for line in first["logs"])
    differences = diff(first, second)
    assert not differences, "\n".join(differences[:30])
