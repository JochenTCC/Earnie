"""Evaluate Earnie-Box measurement runs from ``scripts/box_measure/collect.sh``.

Standard library only, so it runs on the Pi without the Earnie venv as well as on a PC.

Usage::

    python -m scripts.box_measure_report <stage-dir> [<stage-dir> ...]
        [--endurance-tbw 40] [--swap-baseline <stage-dir>] [--json]

Each stage directory holds ``meta.json`` and ``samples.csv`` plus, when available,
``proc_mem.csv``, ``docker_stats.jsonl``, ``pidstat_io.txt``, ``fatrace.txt``,
``edge_cycle.csv``, ``cycles.jsonl`` (Earnie cycle timing) and ``recorder/cycles_*.jsonl.gz``
(Earnie cycle recorder with one solver record per MILP solve).

The acceptance check uses proposed box acceptance criteria (not decided yet). Plan cost
versus a PC and UI response times are not part of this report: they need a recorder replay
on both machines and a browser measurement. Out-of-memory kills and missed quarter hours are
not part of it either: check the kernel log and the recorder.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import statistics
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SECTOR_BYTES = 512
DAY_SEC = 86400.0

MIN_LIFETIME_YEARS = 10.0
MAX_SWAP_RATIO = 2.0
MAX_SOLVE_P95_SEC = 3.0
MAX_INEXACT_SHARE = 0.05
MAX_EDGE_CYCLE_RATIO = 2.0
DEFAULT_AMPLIFICATION = (2.0, 10.0)

_FATRACE_RE = re.compile(r"^\S+\s+(?P<comm>.+?)\((?P<pid>\d+)\):\s+(?P<kind>\S+)\s+(?P<path>.+)$")
_SIZE_RE = re.compile(r"^\s*([0-9.]+)\s*([A-Za-z]*)\s*$")
_SIZE_UNITS = {
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
}


class MeasureError(ValueError):
    """A stage directory is missing data the report cannot do without."""


@dataclass
class StageReport:
    name: str
    model: str | None
    page_size: int | None
    duration_h: float
    # Write load
    device_bytes_per_day: float | None = None
    device_write_ops_per_day: float | None = None
    fs_bytes_per_day: float | None = None
    top_writers_kb: list[tuple[str, float]] = field(default_factory=list)
    top_files: list[tuple[str, int]] = field(default_factory=list)
    # Memory
    mem_total_mb: float | None = None
    mem_available_min_mb: float | None = None
    mem_available_min_fraction: float | None = None
    psi_some_avg10_max: float | None = None
    swap_used_max_mb: float | None = None
    swap_in_bytes_per_day: float | None = None
    swap_out_bytes_per_day: float | None = None
    swap_in_interval_share: float | None = None
    major_faults_per_day: float | None = None
    device_read_bytes_per_day: float | None = None
    cpu_system_sec_per_day: float | None = None
    kswapd_cpu_sec_per_day: float | None = None
    container_mem_peak_mb: dict[str, float] = field(default_factory=dict)
    process_hwm_mb: dict[str, float] = field(default_factory=dict)
    # Thermal
    temp_max_c: float | None = None
    throttled_flags: int | None = None
    # Performance
    cycles: int = 0
    phase_stats: dict[str, dict[str, float]] = field(default_factory=dict)
    solves: int = 0
    solve_elapsed: dict[str, float] = field(default_factory=dict)
    time_limit_hits: int = 0
    inexact_solves: int = 0
    edge_cycle: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def _distribution(values: list[float]) -> dict[str, float]:
    return {
        "n": float(len(values)),
        "p50": statistics.median(values),
        "p95": _percentile(values, 0.95),
        "max": max(values),
    }


def _float(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    return float(value)


def parse_size(text: str) -> float:
    """``312.5MiB`` → bytes (``docker stats`` MemUsage parts)."""
    match = _SIZE_RE.match(text)
    if not match:
        raise MeasureError(f"unreadable size: {text!r}")
    number, unit = match.groups()
    factor = _SIZE_UNITS.get(unit.lower() or "b")
    if factor is None:
        raise MeasureError(f"unknown size unit: {text!r}")
    return float(number) * factor


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _load_meta(stage_dir: Path) -> dict[str, Any]:
    meta_path = stage_dir / "meta.json"
    if not meta_path.is_file():
        raise MeasureError(f"{stage_dir}: meta.json missing")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("end_epoch") is None:
        raise MeasureError(f"{stage_dir}: run not finished (meta.json has no end_epoch)")
    return meta


def _apply_samples(report: StageReport, rows: list[dict[str, str]]) -> None:
    if len(rows) < 2:
        raise MeasureError(f"{report.name}: fewer than two samples")
    first, last = rows[0], rows[-1]
    span_sec = float(last["epoch"]) - float(first["epoch"])
    if span_sec <= 0:
        raise MeasureError(f"{report.name}: samples cover no time")
    per_day = DAY_SEC / span_sec
    sectors = float(last["sectors_written"]) - float(first["sectors_written"])
    report.device_bytes_per_day = sectors * SECTOR_BYTES * per_day
    ops = float(last["writes_completed"]) - float(first["writes_completed"])
    report.device_write_ops_per_day = ops * per_day
    fs_first, fs_last = _float(first.get("fs_lifetime_kb")), _float(last.get("fs_lifetime_kb"))
    if fs_first is not None and fs_last is not None:
        report.fs_bytes_per_day = (fs_last - fs_first) * 1024 * per_day
    else:
        report.notes.append("no ext4 lifetime_write_kbytes (root filesystem not ext4?)")

    totals = [_float(r["mem_total_kb"]) for r in rows]
    avail = [v for v in (_float(r["mem_available_kb"]) for r in rows) if v is not None]
    if totals[0] and avail:
        report.mem_total_mb = totals[0] / 1024
        report.mem_available_min_mb = min(avail) / 1024
        report.mem_available_min_fraction = min(avail) / totals[0]
    psi = [v for v in (_float(r.get("psi_some_avg10")) for r in rows) if v is not None]
    if psi:
        report.psi_some_avg10_max = max(psi)
    temps = [v for v in (_float(r.get("temp_c")) for r in rows) if v is not None]
    if temps:
        report.temp_max_c = max(temps)
    flags = [r.get("throttled", "").strip() for r in rows]
    flags = [f for f in flags if f]
    if flags:
        combined = 0
        for value in flags:
            combined |= int(value, 16)
        report.throttled_flags = combined
    else:
        report.notes.append("no vcgencmd data (temperature, throttling)")


def _increase(rows: list[dict[str, str]], column: str) -> float | None:
    first, last = _float(rows[0].get(column)), _float(rows[-1].get(column))
    return None if first is None or last is None else last - first


def _apply_swap(report: StageReport, rows: list[dict[str, str]], meta: dict[str, Any]) -> None:
    per_day = DAY_SEC / (float(rows[-1]["epoch"]) - float(rows[0]["epoch"]))
    used = [float(r["swap_total_kb"]) - float(r["swap_free_kb"]) for r in rows if r["swap_total_kb"] and r["swap_free_kb"]]
    if used:
        report.swap_used_max_mb = max(used) / 1024
    sectors_read = _increase(rows, "sectors_read")
    if sectors_read is not None:
        report.device_read_bytes_per_day = sectors_read * SECTOR_BYTES * per_day

    swapped_in, swapped_out = _increase(rows, "swap_in_pages"), _increase(rows, "swap_out_pages")
    if swapped_in is None or swapped_out is None:
        report.notes.append("no swap counters (recorded by an older collect.sh, or a kernel without swap)")
    else:
        page = float(meta["page_size"])
        report.swap_in_bytes_per_day = swapped_in * page * per_day
        report.swap_out_bytes_per_day = swapped_out * page * per_day
        counts = [v for v in (_float(r["swap_in_pages"]) for r in rows) if v is not None]
        report.swap_in_interval_share = sum(b > a for a, b in zip(counts, counts[1:])) / (len(counts) - 1)
    faults = _increase(rows, "major_faults")
    if faults is not None:
        report.major_faults_per_day = faults * per_day
    system, kswapd = _increase(rows, "cpu_system_ticks"), _increase(rows, "kswapd_ticks")
    if system is not None:
        report.cpu_system_sec_per_day = system / float(meta["clk_tck"]) * per_day
    if kswapd is not None:
        report.kswapd_cpu_sec_per_day = kswapd / float(meta["clk_tck"]) * per_day


def _apply_proc_mem(report: StageReport, path: Path) -> None:
    if not path.is_file():
        return
    for row in _read_csv(path):
        hwm = _float(row.get("vmhwm_kb"))
        if hwm is None:
            continue
        name = row["name"]
        report.process_hwm_mb[name] = max(report.process_hwm_mb.get(name, 0.0), hwm / 1024)


def _apply_docker(report: StageReport, path: Path) -> None:
    if not path.is_file():
        report.notes.append("no docker stats")
        return
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        stats = json.loads(line).get("stats") or {}
        usage, name = stats.get("MemUsage"), stats.get("Name")
        if not usage or not name:
            skipped += 1
            continue
        used = parse_size(usage.split("/")[0]) / 1024**2
        report.container_mem_peak_mb[name] = max(report.container_mem_peak_mb.get(name, 0.0), used)
    if skipped:
        report.notes.append(f"{skipped} docker stats lines without MemUsage or Name skipped")


def parse_pidstat(text: str, interval_sec: float) -> dict[str, float]:
    """kB written per command over the run, from ``pidstat -d -h`` output."""
    written: dict[str, float] = {}
    columns: list[str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            header = line.lstrip("#").split()
            if "kB_wr/s" in header:
                columns = header
            continue
        if columns is None:
            continue
        parts = line.split()
        offset = columns.index("kB_wr/s") - len(columns)
        if len(parts) < -offset:
            continue
        try:
            rate = float(parts[offset])
        except ValueError:
            continue
        command = parts[-1]
        written[command] = written.get(command, 0.0) + rate * interval_sec
    return written


def parse_fatrace(text: str) -> dict[str, int]:
    """Write events per path from ``fatrace -f W -t`` output."""
    counts: dict[str, int] = {}
    for line in text.splitlines():
        match = _FATRACE_RE.match(line.strip())
        if not match or "W" not in match.group("kind"):
            continue
        path = match.group("path")
        counts[path] = counts.get(path, 0) + 1
    return counts


def _apply_io_tools(report: StageReport, stage_dir: Path, meta: dict[str, Any]) -> None:
    tools = meta.get("tools") or {}
    pidstat_path = stage_dir / "pidstat_io.txt"
    if pidstat_path.is_file():
        written = parse_pidstat(pidstat_path.read_text(encoding="utf-8"), float(meta["interval_sec"]))
        report.top_writers_kb = sorted(written.items(), key=lambda kv: kv[1], reverse=True)[:8]
    elif not tools.get("pidstat"):
        report.notes.append("pidstat not installed: no writes per process (apt install sysstat)")
    fatrace_path = stage_dir / "fatrace.txt"
    if fatrace_path.is_file():
        counts = parse_fatrace(fatrace_path.read_text(encoding="utf-8"))
        report.top_files = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:15]


def _apply_cycles(report: StageReport, path: Path) -> None:
    if not path.is_file():
        return
    phases: dict[str, list[float]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        report.cycles += 1
        for name, sec in (row.get("phases_sec") or {}).items():
            phases.setdefault(str(name), []).append(float(sec))
    for name in ("total", "milp_live"):
        if phases.get(name):
            report.phase_stats[name] = _distribution(phases[name])


def parse_utc_offset(text: str) -> timezone:
    """``+0100`` → ``timezone(+1 h)``."""
    if not re.fullmatch(r"[+-]\d{4}", text or ""):
        raise MeasureError(f"unreadable UTC offset: {text!r}")
    sign = -1 if text.startswith("-") else 1
    return timezone(sign * timedelta(hours=int(text[1:3]), minutes=int(text[3:5])))


def _window(report: StageReport, meta: dict[str, Any]) -> tuple[datetime, datetime, timezone]:
    offset = meta.get("earnie_utc_offset")
    if not offset:
        raise MeasureError(
            f"{report.name}: recorder data without earnie_utc_offset in meta.json "
            "(collect.sh --earnie-utc-offset)"
        )
    end_offset = meta.get("earnie_utc_offset_end")
    if end_offset and end_offset != offset:
        report.notes.append(
            f"UTC offset of Earnie changed during the run ({offset} → {end_offset}, DST): "
            "solver records near the window edges may be off by the difference"
        )
    start = datetime.fromtimestamp(int(meta["start_epoch"]), tz=timezone.utc)
    end = datetime.fromtimestamp(int(meta["end_epoch"]), tz=timezone.utc)
    return start, end, parse_utc_offset(offset)


def _recorder_entries(report: StageReport, path: Path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)
    except (EOFError, gzip.BadGzipFile) as exc:
        report.notes.append(f"{path.name}: truncated, read up to the cut ({exc})")


_SINGLE_RUN = "single_run"
_SINGLE_RUN_EXACT_STOP = "optimal"
_SINGLE_RUN_LIMIT_STOPS = ("limit", "no_result")
_EXACT_TWO_STAGE = ("strict", "strict_unlimited")
_TWO_STAGE = (*_EXACT_TWO_STAGE, "strict_incumbent", "gap")
_STATUS_WITH_PLAN = "Optimal"


def _add_solver_records(report: StageReport, records: list[dict[str, Any]], elapsed: list[float]) -> None:
    for record in records:
        stage = record.get("stage")
        if stage == _SINGLE_RUN:
            if record.get("elapsed_sec") is not None:
                elapsed.append(float(record["elapsed_sec"]))
            if record.get("stop") in _SINGLE_RUN_LIMIT_STOPS:
                report.time_limit_hits += 1
            inexact = record.get("stop") != _SINGLE_RUN_EXACT_STOP
        elif stage in _TWO_STAGE:
            if record.get("strict_elapsed_sec") is not None:
                elapsed.append(float(record["strict_elapsed_sec"]))
            if record.get("strict_time_limit_hit"):
                report.time_limit_hits += 1
            inexact = stage not in _EXACT_TWO_STAGE
        else:
            raise MeasureError(
                f"{report.name}: solver record with unknown stage {stage!r}: teach box_measure_report this format"
            )
        if "final_status" not in record:
            raise MeasureError(f"{report.name}: solver record without final_status (stage {stage!r})")
        report.solves += 1
        if inexact or record["final_status"] != _STATUS_WITH_PLAN:
            report.inexact_solves += 1


def _apply_recorder(report: StageReport, recorder_dir: Path, meta: dict[str, Any]) -> None:
    files = sorted(recorder_dir.glob("cycles_*.jsonl.gz")) if recorder_dir.is_dir() else []
    if not files:
        return
    start, end, local = _window(report, meta)
    elapsed: list[float] = []
    for path in files:
        for entry in _recorder_entries(report, path):
            stamp = entry.get("timestamp")
            if not stamp:
                continue
            moment = datetime.fromisoformat(stamp)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=local)
            if start <= moment <= end:
                _add_solver_records(report, (entry.get("outputs") or {}).get("solver") or [], elapsed)
    if elapsed:
        report.solve_elapsed = _distribution(elapsed)


def _apply_edge(report: StageReport, path: Path) -> None:
    if not path.is_file():
        return
    values = [v for v in (_float(r.get("value")) for r in _read_csv(path)) if v is not None]
    if not values:
        report.notes.append("edge_cycle.csv has no values (channel name or auth wrong?)")
        return
    stats = _distribution(values)
    median = stats["p50"]
    stats["over_2x_median"] = float(sum(1 for v in values if median > 0 and v > 2 * median))
    report.edge_cycle = stats


def analyze_stage(stage_dir: Path) -> StageReport:
    meta = _load_meta(stage_dir)
    samples_path = stage_dir / "samples.csv"
    if not samples_path.is_file():
        raise MeasureError(f"{stage_dir}: samples.csv missing")
    duration_h = (float(meta["end_epoch"]) - float(meta["start_epoch"])) / 3600
    report = StageReport(
        name=str(meta.get("stage") or stage_dir.name),
        model=meta.get("model"),
        page_size=meta.get("page_size"),
        duration_h=duration_h,
    )
    if duration_h < 24:
        report.notes.append(f"run shorter than 24 h ({duration_h:.1f} h): daily figures are extrapolated")
    samples = _read_csv(samples_path)
    _apply_samples(report, samples)
    _apply_swap(report, samples, meta)
    _apply_proc_mem(report, stage_dir / "proc_mem.csv")
    _apply_docker(report, stage_dir / "docker_stats.jsonl")
    _apply_io_tools(report, stage_dir, meta)
    _apply_cycles(report, stage_dir / "cycles.jsonl")
    _apply_recorder(report, stage_dir / "recorder", meta)
    _apply_edge(report, stage_dir / "edge_cycle.csv")
    return report


def lifetime_years(bytes_per_day: float, endurance_tbw: float, amplification: float) -> float:
    if bytes_per_day <= 0:
        return float("inf")
    return endurance_tbw * 1e12 / (bytes_per_day * amplification * 365)


def _swap_per_day(report: StageReport) -> float | None:
    if report.swap_in_bytes_per_day is None or report.swap_out_bytes_per_day is None:
        return None
    return report.swap_in_bytes_per_day + report.swap_out_bytes_per_day


def _swap_acceptance(report: StageReport, baseline: StageReport | None) -> tuple[str, str, str]:
    name = "swap <= 2x baseline"
    swapped = _swap_per_day(report)
    if swapped is None:
        return name, "n/a", "no swap counters"
    if baseline is None:
        return name, "n/a", "pass --swap-baseline"
    reference = _swap_per_day(baseline)
    if reference is None:
        return name, "n/a", f"no swap counters in baseline {baseline.name}"
    extrapolated = ", extrapolated" if baseline.duration_h < 24 else ""
    detail = (
        f"{_per_day_mb(swapped)} vs. {_per_day_mb(reference)} "
        f"({baseline.name}, {baseline.duration_h:.1f} h{extrapolated}); "
        f"intervals with swap-in: {report.swap_in_interval_share:.0%}"
    )
    return name, "PASS" if swapped <= MAX_SWAP_RATIO * reference else "CHECK", detail


def acceptance(
    report: StageReport, endurance_tbw: float | None, swap_baseline: StageReport | None = None
) -> list[tuple[str, str, str]]:
    """(criterion, PASS/FAIL/CHECK/n/a, detail) for the proposed box acceptance criteria."""
    rows: list[tuple[str, str, str]] = []
    if endurance_tbw is None or report.device_bytes_per_day is None:
        rows.append(("SD lifetime >= 10 y", "n/a", "pass --endurance-tbw"))
    else:
        worst = lifetime_years(report.device_bytes_per_day, endurance_tbw, max(DEFAULT_AMPLIFICATION))
        verdict = "PASS" if worst >= MIN_LIFETIME_YEARS else "FAIL"
        rows.append(("SD lifetime >= 10 y", verdict, f"{worst:.1f} y at amplification {max(DEFAULT_AMPLIFICATION):g}"))
    rows.append(_swap_acceptance(report, swap_baseline))
    if not report.solve_elapsed:
        rows.append(("solve p95 < 3 s", "n/a", "no solver records"))
    else:
        p95 = report.solve_elapsed["p95"]
        rows.append(("solve p95 < 3 s", "PASS" if p95 < MAX_SOLVE_P95_SEC else "FAIL", f"p95 {p95:.2f} s"))
    if report.solves == 0:
        rows.append(("not exact <= 5 %", "n/a", "no solver records"))
    else:
        share = report.inexact_solves / report.solves
        rows.append(("not exact <= 5 %", "PASS" if share <= MAX_INEXACT_SHARE else "FAIL", f"{share:.1%} of {report.solves}"))
    if not report.edge_cycle:
        rows.append(("Edge cycle <= 2x median", "n/a", "no --edge-channel data"))
    else:
        over = int(report.edge_cycle["over_2x_median"])
        rows.append(("Edge cycle <= 2x median", "PASS" if over == 0 else "FAIL", f"{over} samples above"))
    if report.throttled_flags is None:
        rows.append(("no throttling", "n/a", "no vcgencmd data"))
    else:
        rows.append(("no throttling", "PASS" if report.throttled_flags == 0 else "FAIL", f"flags 0x{report.throttled_flags:x}"))
    return rows


def _mb(value: float | None) -> str:
    return "–" if value is None else f"{value:.0f} MB"


def _per_day_mb(value: float | None) -> str:
    return "–" if value is None else f"{value / 1e6:.1f} MB/day"


def _swap_lines(r: StageReport) -> list[str]:
    lines = []
    if r.swap_used_max_mb is not None:
        lines.append(f"- in use, max: {_mb(r.swap_used_max_mb)}")
    if r.swap_in_bytes_per_day is not None:
        lines.append(
            f"- swapped in {_per_day_mb(r.swap_in_bytes_per_day)}, out {_per_day_mb(r.swap_out_bytes_per_day)}; "
            f"intervals with swap-in: {r.swap_in_interval_share:.0%}"
        )
    if r.major_faults_per_day is not None:
        lines.append(f"- major page faults: {r.major_faults_per_day:,.0f}/day")
    if r.device_read_bytes_per_day is not None:
        lines.append(f"- read from the card: {_per_day_mb(r.device_read_bytes_per_day)}")
    if r.cpu_system_sec_per_day is not None:
        lines.append(f"- CPU time in the kernel: {r.cpu_system_sec_per_day:,.0f} s/day")
    if r.kswapd_cpu_sec_per_day is not None:
        lines.append(f"- CPU time of kswapd: {r.kswapd_cpu_sec_per_day:,.0f} s/day")
    return ["", "Swap and its cost:", "", *lines] if lines else []


def format_markdown(
    reports: list[StageReport], endurance_tbw: float | None, swap_baseline: StageReport | None = None
) -> str:
    out: list[str] = ["# Earnie-Box measurement", ""]
    out.append("| Stage | Hours | Device writes | Write ops/day | FS writes | MemAvailable min | Temp max |")
    out.append("|---|---|---|---|---|---|---|")
    for r in reports:
        ops = "–" if r.device_write_ops_per_day is None else f"{r.device_write_ops_per_day:,.0f}"
        frac = "" if r.mem_available_min_fraction is None else f" ({r.mem_available_min_fraction:.0%})"
        temp = "–" if r.temp_max_c is None else f"{r.temp_max_c:.1f} °C"
        out.append(
            f"| {r.name} | {r.duration_h:.1f} | {_per_day_mb(r.device_bytes_per_day)} | {ops} | "
            f"{_per_day_mb(r.fs_bytes_per_day)} | {_mb(r.mem_available_min_mb)}{frac} | {temp} |"
        )
    for r in reports:
        out += ["", f"## Stage {r.name}", ""]
        out.append(f"Model: {r.model or '?'} · page size {r.page_size or '?'} · RAM {_mb(r.mem_total_mb)}")
        if endurance_tbw is not None and r.device_bytes_per_day:
            spans = ", ".join(
                f"{lifetime_years(r.device_bytes_per_day, endurance_tbw, a):.1f} y at ×{a:g}"
                for a in DEFAULT_AMPLIFICATION
            )
            out.append(f"SD lifetime ({endurance_tbw:g} TBW): {spans}")
        if r.top_writers_kb:
            out += ["", "Writes per process (pidstat):", ""]
            out += [f"- {cmd}: {kb / 1024:.1f} MB" for cmd, kb in r.top_writers_kb]
        if r.top_files:
            out += ["", "Most written files (fatrace):", ""]
            out += [f"- {path}: {count}" for path, count in r.top_files]
        if r.container_mem_peak_mb or r.process_hwm_mb:
            out += ["", "Memory peaks:", ""]
            out += [f"- container {name}: {_mb(mb)}" for name, mb in sorted(r.container_mem_peak_mb.items())]
            out += [f"- process {name} (VmHWM): {_mb(mb)}" for name, mb in sorted(r.process_hwm_mb.items())]
        if r.psi_some_avg10_max is not None:
            out.append(f"- memory pressure (PSI some avg10) max: {r.psi_some_avg10_max:.2f} %")
        out += _swap_lines(r)
        if r.phase_stats or r.solves:
            out += ["", "Performance:", ""]
            for name, s in r.phase_stats.items():
                out.append(f"- cycle phase {name}: p50 {s['p50']:.2f} s, p95 {s['p95']:.2f} s, max {s['max']:.2f} s (n={int(s['n'])})")
            if r.solve_elapsed:
                s = r.solve_elapsed
                out.append(f"- solve time: p50 {s['p50']:.2f} s, p95 {s['p95']:.2f} s, max {s['max']:.2f} s")
            if r.solves:
                out.append(
                    f"- solves: {r.solves}, stopped at a time limit {r.time_limit_hits}, "
                    f"not proven optimal {r.inexact_solves}"
                )
        if r.edge_cycle:
            e = r.edge_cycle
            out.append(f"- Edge cycle: p50 {e['p50']:.0f}, max {e['max']:.0f}, above 2× median {int(e['over_2x_median'])}")
        out += ["", "Acceptance (proposed criteria):", "", "| Criterion | Result | Detail |", "|---|---|---|"]
        out += [f"| {c} | {v} | {d} |" for c, v, d in acceptance(r, endurance_tbw, swap_baseline)]
        if r.notes:
            out += ["", "Notes:", ""]
            out += [f"- {n}" for n in r.notes]
    out += ["", "Not covered here: plan cost versus a PC (recorder replay), UI response times, out-of-memory kills, missed quarter hours."]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage_dirs", nargs="+", type=Path, help="directories written by collect.sh")
    parser.add_argument("--endurance-tbw", type=float, help="SD card write endurance in TB (datasheet)")
    parser.add_argument("--swap-baseline", type=Path, help="stage directory of the small house to compare swap with")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    args = parser.parse_args(argv)
    try:
        reports = [analyze_stage(path) for path in args.stage_dirs]
        baseline = analyze_stage(args.swap_baseline) if args.swap_baseline else None
    except (MeasureError, OSError, json.JSONDecodeError) as exc:
        print(f"box_measure_report: {exc}", file=sys.stderr)
        return 1
    if args.json:
        payload = [
            {**asdict(r), "acceptance": acceptance(r, args.endurance_tbw, baseline)} for r in reports
        ]
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(format_markdown(reports, args.endurance_tbw, baseline), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
