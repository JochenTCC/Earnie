"""Spread between the grid sample mean and the grid counter per quarter hour.

The counter-vs-mean check (``integrations/loxone_meter_energy.py``) judges PV and flex
counters by the 30-s sample mean of the slot; the grid is exempt. This script measures,
for each quarter hour, the grid power from the import/export counters (linear
interpolation on the exact slot boundaries, knots at the push times) and the mean of the
30-s samples of the slot, and counts how often ``counter_mean_mismatch`` would fire.

Two sources:

* ``--samples-dir``: the raw sample log (``EARNIE_POWER_SAMPLE_LOG_DAYS``,
  ``runtime/power_samples/YYYY-MM-DD.jsonl``). Its ``ts`` is the daemon's local time,
  so ``--tz`` is required. A log written before the signal thread has the cycle gap;
  the ``max_step_s`` column shows it. The log carries no UTC time: in the repeated hour
  of the autumn clock change both passes map to the first one, so those slots are wrong.
* ``--feed-dir``: the Prod feed (``config/shadow_feed/feed-YYYY-MM-DD.jsonl``, also
  files filtered down to the grid rows). It holds every push, so the script builds the
  samples a gapless sampler would take: every ``--interval`` seconds the last pushed
  grid power and counters at or before that moment.

Usage::

    python -m scripts.evaluate_grid_counter_mean --samples-dir <runtime>/power_samples --tz Europe/Vienna
    python -m scripts.evaluate_grid_counter_mean --feed-dir <prod config>/shadow_feed [--csv out.csv]
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from integrations.loxone_meter_energy import (
    COUNTER_MISMATCH_MIN_SAMPLES,
    counter_mean_mismatch,
)

SLOT = timedelta(minutes=15)
# A boundary needs a counter knot this close on both sides, else the slot is skipped.
MAX_KNOT_GAP = timedelta(seconds=120)
FEED_KEYS = {
    "loxone:io:grid.meter.sens_grid_power_active": "power",
    "loxone:io:grid.meter.sens_grid_energy_import": "import",
    "loxone:io:grid.meter.sens_grid_energy_export": "export",
}


@dataclass(frozen=True)
class Sample:
    at: datetime  # UTC
    grid_kw: float
    import_kwh: float | None
    import_at: datetime | None  # UTC push time of the import counter value
    export_kwh: float | None
    export_at: datetime | None


@dataclass(frozen=True)
class SlotResult:
    start: datetime  # UTC
    sample_count: int
    max_step_s: float
    mean_kw: float
    counter_kw: float
    mismatch: bool

    @property
    def diff_kw(self) -> float:
        return self.counter_kw - self.mean_kw


def _utc(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp without zone: {raw!r}")
    return parsed.astimezone(timezone.utc)


def _optional_utc(raw: str | None) -> datetime | None:
    return None if raw is None else _utc(raw)


def _optional_float(raw) -> float | None:
    return None if raw is None else float(raw)


def read_sample_log(folder: Path, *, tz: ZoneInfo) -> list[Sample]:
    """Samples of all ``*.jsonl`` files in ``folder``, sorted by time."""
    samples: list[Sample] = []
    for path in sorted(folder.glob("*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{path}:{line_no}: invalid JSON ({exc})") from exc
                local = datetime.fromisoformat(row["ts"])
                if local.tzinfo is not None:
                    raise ValueError(f"{path}:{line_no}: ts carries a zone, expected local time")
                samples.append(
                    Sample(
                        at=local.replace(tzinfo=tz).astimezone(timezone.utc),
                        grid_kw=float(row["grid_kw"]),
                        import_kwh=_optional_float(row.get("grid_import_total_kwh")),
                        import_at=_optional_utc(row.get("grid_import_pushed_at")),
                        export_kwh=_optional_float(row.get("grid_export_total_kwh")),
                        export_at=_optional_utc(row.get("grid_export_pushed_at")),
                    )
                )
    samples.sort(key=lambda s: s.at)
    return samples


def read_feed_pushes(folder: Path) -> dict[str, list[tuple[datetime, float]]]:
    """``power`` / ``import`` / ``export`` → time-sorted ``(push time, value)``."""
    pushes: dict[str, list[tuple[datetime, float]]] = {name: [] for name in FEED_KEYS.values()}
    for path in sorted(folder.glob("*feed-*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for line_no, line in enumerate(handle, start=1):
                if "grid.meter.sens_grid_" not in line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{path}:{line_no}: invalid JSON ({exc})") from exc
                name = FEED_KEYS.get(str(row.get("key") or ""))
                if name is None or not row.get("ok"):
                    continue
                value = ((row.get("payload") or {}).get("LL") or {}).get("value")
                if value is None:
                    continue
                pushes[name].append((_utc(row["ts"]), float(value)))
    for rows in pushes.values():
        rows.sort(key=lambda item: item[0])
    return pushes


def _last_at_or_before(rows: list[tuple[datetime, float]], moment: datetime):
    idx = bisect.bisect_right(rows, moment, key=lambda item: item[0]) - 1
    return rows[idx] if idx >= 0 else None


def samples_from_feed(
    pushes: dict[str, list[tuple[datetime, float]]], *, interval_s: int
) -> list[Sample]:
    """The samples a gapless sampler would take every ``interval_s`` seconds."""
    power = pushes["power"]
    if not power:
        return []
    step = timedelta(seconds=interval_s)
    first = power[0][0]
    moment = first.replace(second=0, microsecond=0) + step
    end = power[-1][0]
    samples: list[Sample] = []
    while moment <= end:
        grid = _last_at_or_before(power, moment)
        imp = _last_at_or_before(pushes["import"], moment)
        exp = _last_at_or_before(pushes["export"], moment)
        if grid is not None:
            samples.append(
                Sample(
                    at=moment,
                    grid_kw=grid[1],
                    import_kwh=None if imp is None else imp[1],
                    import_at=None if imp is None else imp[0],
                    export_kwh=None if exp is None else exp[1],
                    export_at=None if exp is None else exp[0],
                )
            )
        moment += step
    return samples


def _knots(samples: list[Sample], *, export: bool) -> list[tuple[datetime, float]]:
    seen: dict[datetime, float] = {}
    for s in samples:
        at, value = (s.export_at, s.export_kwh) if export else (s.import_at, s.import_kwh)
        if at is not None and value is not None:
            seen[at] = value
    return sorted(seen.items())


def interpolate(knots: list[tuple[datetime, float]], moment: datetime) -> float | None:
    """Counter at ``moment`` from the knots on both sides; None without close knots."""
    idx = bisect.bisect_left(knots, moment, key=lambda item: item[0])
    if idx < len(knots) and knots[idx][0] == moment:
        return knots[idx][1]
    if idx == 0 or idx == len(knots):
        return None
    (t0, v0), (t1, v1) = knots[idx - 1], knots[idx]
    if moment - t0 > MAX_KNOT_GAP or t1 - moment > MAX_KNOT_GAP:
        return None
    frac = (moment - t0) / (t1 - t0)
    return v0 + (v1 - v0) * frac


def _net_counter(imp, exp, moment: datetime) -> float | None:
    value_imp = interpolate(imp, moment)
    if value_imp is None:
        return None
    if not exp:
        return value_imp
    value_exp = interpolate(exp, moment)
    return None if value_exp is None else value_imp - value_exp


def evaluate(samples: list[Sample]) -> tuple[list[SlotResult], dict[str, int]]:
    """Per quarter hour: sample mean vs counter power; plus the counts of skipped slots."""
    imp = _knots(samples, export=False)
    exp = _knots(samples, export=True)
    by_slot: dict[datetime, list[Sample]] = {}
    for s in samples:
        start = s.at.replace(minute=s.at.minute - s.at.minute % 15, second=0, microsecond=0)
        by_slot.setdefault(start, []).append(s)
    results: list[SlotResult] = []
    skipped = {"few_samples": 0, "no_counter": 0}
    dt_h = SLOT.total_seconds() / 3600.0
    for start in sorted(by_slot):
        slot_samples = by_slot[start]
        if len(slot_samples) < COUNTER_MISMATCH_MIN_SAMPLES:
            skipped["few_samples"] += 1
            continue
        c0 = _net_counter(imp, exp, start)
        c1 = _net_counter(imp, exp, start + SLOT)
        if c0 is None or c1 is None:
            skipped["no_counter"] += 1
            continue
        points = [start] + [s.at for s in slot_samples] + [start + SLOT]
        max_step = max((b - a).total_seconds() for a, b in zip(points, points[1:]))
        mean_kw = sum(s.grid_kw for s in slot_samples) / len(slot_samples)
        counter_kw = (c1 - c0) / dt_h
        results.append(
            SlotResult(
                start=start,
                sample_count=len(slot_samples),
                max_step_s=max_step,
                mean_kw=mean_kw,
                counter_kw=counter_kw,
                mismatch=counter_mean_mismatch(counter_kw, mean_kw),
            )
        )
    return results, skipped


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    low, high = math.floor(pos), math.ceil(pos)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def summary_lines(
    results: list[SlotResult], skipped: dict[str, int], *, worst: int, tz: ZoneInfo | None
) -> list[str]:
    lines = [
        f"slots evaluated: {len(results)}  skipped: "
        + ", ".join(f"{key} {count}" for key, count in skipped.items())
    ]
    if not results:
        return lines
    abs_diff = [abs(r.diff_kw) for r in results]
    signed = [r.diff_kw for r in results]
    rel = [
        abs(r.diff_kw) / max(abs(r.counter_kw), abs(r.mean_kw))
        for r in results
        if max(abs(r.counter_kw), abs(r.mean_kw)) > 0
    ]
    gapless = sum(1 for r in results if r.max_step_s <= 45.0)
    mismatches = [r for r in results if r.mismatch]
    lines += [
        f"slots with every step <= 45 s: {gapless} of {len(results)}",
        "|counter - mean| kW: "
        + "  ".join(
            f"p{int(q * 100)} {_quantile(abs_diff, q):.3f}" for q in (0.5, 0.9, 0.99)
        )
        + f"  max {max(abs_diff):.3f}",
        f"counter - mean kW: mean {sum(signed) / len(signed):+.3f}",
        "relative |diff| / larger: "
        + "  ".join(f"p{int(q * 100)} {_quantile(rel, q):.2f}" for q in (0.5, 0.9, 0.99)),
        f"mismatch (counter_mean_mismatch): {len(mismatches)} of {len(results)} slots "
        f"({100.0 * len(mismatches) / len(results):.2f} %)",
    ]
    ranked = sorted(results, key=lambda r: abs(r.diff_kw), reverse=True)[:worst]
    if ranked:
        lines.append(f"largest {len(ranked)} spreads (slot start, n, max step s, mean, counter):")
    for r in ranked:
        start = r.start.astimezone(tz) if tz else r.start
        flag = "  MISMATCH" if r.mismatch else ""
        lines.append(
            f"  {start:%Y-%m-%d %H:%M}  n={r.sample_count:3d}  step={r.max_step_s:5.0f}  "
            f"mean {r.mean_kw:7.3f}  counter {r.counter_kw:7.3f}{flag}"
        )
    return lines


def write_csv(path: Path, results: list[SlotResult]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ["slot_start_utc", "sample_count", "max_step_s", "mean_kw", "counter_kw", "mismatch"]
        )
        for r in results:
            writer.writerow(
                [
                    r.start.isoformat(),
                    r.sample_count,
                    f"{r.max_step_s:.0f}",
                    f"{r.mean_kw:.4f}",
                    f"{r.counter_kw:.4f}",
                    int(r.mismatch),
                ]
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--samples-dir", type=Path, help="raw sample log folder")
    source.add_argument("--feed-dir", type=Path, help="Prod feed folder (every push)")
    parser.add_argument("--tz", help="time zone of the raw log's ts (e.g. Europe/Vienna)")
    parser.add_argument("--interval", type=int, default=30, help="feed: sample interval in s")
    parser.add_argument("--worst", type=int, default=15, help="list this many largest spreads")
    parser.add_argument("--csv", type=Path, help="write one row per slot")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tz = ZoneInfo(args.tz) if args.tz else None
    if args.samples_dir is not None:
        if tz is None:
            parser.error("--samples-dir needs --tz (the log's ts is local time)")
        samples = read_sample_log(args.samples_dir, tz=tz)
    else:
        samples = samples_from_feed(read_feed_pushes(args.feed_dir), interval_s=args.interval)
    results, skipped = evaluate(samples)
    print(f"samples: {len(samples)}")
    for line in summary_lines(results, skipped, worst=args.worst, tz=tz):
        print(line)
    if args.csv is not None:
        write_csv(args.csv, results)
        print(f"csv: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
