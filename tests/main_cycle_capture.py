"""Cycle capture: everything one ``main._main_cycle`` run logs, writes and records.

Proof tool for refactors of the daemon cycle (design ``docs/dev/done/main-cycle-split.md`` §5):
take a capture of the three scenarios on the clean tree (baseline), edit, take it again,
compare — identical means the cycle logged, wrote, recorded and persisted the same.

The runs are ``tests.early_start_runner`` subprocesses with ``--cycle-capture`` on a
copy of one seed runtime (frozen clock, fixed telemetry, network blocked).

Usage::

    python -m tests.main_cycle_capture take OUT_DIR
    python -m tests.main_cycle_capture compare BASELINE_DIR OTHER_DIR

``take`` writes one normalized JSON per scenario; ``compare`` exits 1 on a difference.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from tests.early_start_equivalence import (
    ROOT,
    _runner_slot,
    diff,
    seed_runtime,
    shift,
    strip_volatile,
)

TZ = ZoneInfo("Europe/Vienna")
# Regular quarter hour, early start (lead 90 s) and an out-of-band run 5 min into the slot.
CAPTURE_TICK = datetime(2026, 10, 15, 15, 0, tzinfo=TZ)
SCENARIOS: dict[str, dict[str, Any]] = {
    "regular": {"frozen_shift": 0, "tick": False, "trigger": None},
    "early_start": {"frozen_shift": -90, "tick": True, "trigger": None},
    "out_of_band": {"frozen_shift": 5 * 60, "tick": False, "trigger": "request_optimize"},
}

# Log lines whose text carries wall-clock durations of the run itself.
_VOLATILE_LOG_PATTERNS = (
    re.compile(r"^cycle_timing: "),
    re.compile(r"\d+(\.\d+)?\s*(s|ms|sec)\b.*\b(elapsed|dauerte|took|Laufzeit)", re.IGNORECASE),
)
# Recorder / payload keys that carry durations of the run (solver timings).
_VOLATILE_KEY_RE = re.compile(r"elapsed|duration", re.IGNORECASE)


class _ListHandler(logging.Handler):
    def __init__(self, records: list) -> None:
        super().__init__(level=logging.DEBUG)
        self._records = records

    def emit(self, record: logging.LogRecord) -> None:
        self._records.append([record.name, record.levelname, record.getMessage()])


def install(main_module, capture: dict) -> None:
    """Record log lines and timer phase names of the cycle into ``capture``."""
    capture["logs"] = []
    capture["timer_phases"] = []
    root = logging.getLogger()
    root.addHandler(_ListHandler(capture["logs"]))
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)

    timer_cls = main_module.CycleTimer
    real_phase = timer_cls.phase

    def phase(self, name):
        capture["timer_phases"].append(name)
        return real_phase(self, name)

    timer_cls.phase = phase


def finish(main_module, capture: dict, runtime: Path) -> None:
    """Add the recorder line of the cycle and ``_last_closed_interval``."""
    capture["last_closed_interval"] = main_module._last_closed_interval
    segments = sorted((runtime / "recorder").glob("cycles_*.jsonl.gz"))
    lines: list[dict] = []
    for path in segments:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            lines += [json.loads(text) for text in handle if text.strip()]
    capture["recorder_line"] = lines[-1] if lines else None


def _drop_volatile_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _drop_volatile_keys(v) for k, v in value.items() if not _VOLATILE_KEY_RE.search(str(k))
        }
    if isinstance(value, list):
        return [_drop_volatile_keys(v) for v in value]
    return value


def _replace_paths(value: Any, runtime: str) -> Any:
    if isinstance(value, dict):
        return {k: _replace_paths(v, runtime) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_paths(v, runtime) for v in value]
    if isinstance(value, str):
        return value.replace(runtime, "<runtime>").replace(runtime.replace("\\", "/"), "<runtime>")
    return value


def normalize(capture: dict, runtime: Path | str) -> dict:
    """Capture without run-dependent values: wall-clock stamps, durations, runtime path."""
    out = dict(capture)
    out["logs"] = [
        line
        for line in capture.get("logs") or []
        if not any(p.search(line[2]) for p in _VOLATILE_LOG_PATTERNS)
    ]
    out = _drop_volatile_keys(strip_volatile(out))
    return _replace_paths(out, str(runtime))


def run_scenario(seed: Path, work_dir: Path, name: str) -> dict:
    """One runner subprocess with ``--cycle-capture`` on a copy of ``seed``; normalized."""
    spec = SCENARIOS[name]
    runtime = work_dir / name
    shutil.copytree(seed, runtime)
    out = work_dir / f"{name}.json"
    cmd = [
        sys.executable,
        "-m",
        "tests.early_start_runner",
        "--runtime",
        str(runtime),
        "--frozen",
        shift(CAPTURE_TICK, spec["frozen_shift"]).isoformat(),
        "--out",
        str(out),
        "--cycle-capture",
    ]
    if spec["tick"]:
        cmd += ["--tick", CAPTURE_TICK.isoformat()]
    if spec["trigger"]:
        cmd += ["--trigger", spec["trigger"]]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    with _runner_slot():
        proc = subprocess.run(
            cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8"
        )
    if proc.returncode != 0:
        raise RuntimeError(f"runner failed ({name}):\n{proc.stderr[-4000:]}")
    raw = json.loads(out.read_text(encoding="utf-8"))
    return normalize(raw, runtime)


def take(out_dir: Path, work_dir: Path) -> dict[str, dict]:
    """Seed once, run every scenario from a copy of the seed; write normalized captures."""
    out_dir.mkdir(parents=True, exist_ok=True)
    seed = seed_runtime(work_dir, CAPTURE_TICK)
    captures: dict[str, dict] = {}
    for name in SCENARIOS:
        captures[name] = run_scenario(seed, work_dir, name)
        (out_dir / f"{name}.json").write_text(
            json.dumps(captures[name], indent=1, sort_keys=True, ensure_ascii=False),
            encoding="utf-8",
        )
    return captures


def compare(a_dir: Path, b_dir: Path) -> list[str]:
    differences: list[str] = []
    for name in SCENARIOS:
        a = json.loads((a_dir / f"{name}.json").read_text(encoding="utf-8"))
        b = json.loads((b_dir / f"{name}.json").read_text(encoding="utf-8"))
        differences += [f"{name}{line}" for line in diff(a, b)]
    return differences


def main(argv: list[str] | None = None) -> int:
    import tempfile

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    take_p = sub.add_parser("take")
    take_p.add_argument("out_dir", type=Path)
    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("a_dir", type=Path)
    cmp_p.add_argument("b_dir", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "take":
        with tempfile.TemporaryDirectory(prefix="earnie_cycle_capture_") as work:
            take(args.out_dir, Path(work))
        print(f"cycle capture written to {args.out_dir}")
        return 0
    differences = compare(args.a_dir, args.b_dir)
    if differences:
        print("\n".join(differences[:60]))
        print(f"{len(differences)} difference(s)")
        return 1
    print("cycle captures identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
