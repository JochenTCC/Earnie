"""Heat pump run state per heat pump (``heat_pump_runs.json``), HeatControl § 8.7.

The logic is in ``optimizer.heat_pump_runs``; this module reads and writes the file and books
the three events of a Live cycle:

- ``book_closed_interval``: each closed quarter hour (``closed_interval.flex_kw``) counts
  starts and run lengths; a slot of a new day closes the old one (logged, kept as
  ``previous_day``).
- ``mark_cycle_start``: the live power at the cycle start (is a run going, since when). Called
  before the cycle recorder takes its start state, so a replay sees the same run state.
- ``record_sent_targets``: the store target each heat pump was sent this cycle.

The Live plan reads ``plan_run_inputs`` (pulse limit counts today's starts, a started run is
held to its target).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any

from optimizer import heat_pump_runs as runs
from runtime_store.file_metadata import stamp_payload, strip_metadata
from runtime_store.persist_paths import heat_pump_runs_file

logger = logging.getLogger(__name__)

_SCHEMA = 1


def _path(path: str | None) -> str:
    return path or heat_pump_runs_file()


def load(path: str | None = None) -> dict[str, dict[str, Any]]:
    """Entries per heat pump id; empty when the file does not exist yet."""
    target = _path(path)
    if not os.path.isfile(target) or os.path.getsize(target) == 0:
        return {}
    with open(target, encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict) or not isinstance(raw.get("by_consumer", {}), dict):
        raise ValueError(f"heat_pump_run_store: {target} has no by_consumer object")
    return dict(strip_metadata(raw).get("by_consumer") or {})


def _save(entries: dict[str, dict[str, Any]], path: str | None) -> None:
    target = _path(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{target}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(
            stamp_payload({"by_consumer": entries}, schema_version=_SCHEMA), handle, indent=2
        )
    os.replace(tmp, target)


def book_closed_interval(
    closed: dict[str, Any] | None,
    heat_pump_ids: list[str],
    *,
    slot_minutes: float,
    path: str | None = None,
) -> dict[str, runs.DaySummary]:
    """Book a closed slot for each heat pump; returns the days it closed, by heat pump."""
    if not closed or not heat_pump_ids:
        return {}
    flex = closed.get("flex_kw") or {}
    day = datetime.fromisoformat(str(closed["interval_start"])).date().isoformat()
    entries = load(path)
    finished: dict[str, runs.DaySummary] = {}
    for cid in heat_pump_ids:
        if cid not in flex:
            # Not measured in this slot: no start or stop can be told, the slot is skipped.
            continue
        entry, closed_day = runs.book_closed_slot(
            entries.get(cid), day, float(flex[cid] or 0.0), slot_minutes
        )
        if closed_day is not None:
            entry["previous_day"] = closed_day.as_dict()
            finished[cid] = closed_day
            summary = closed_day.as_dict()
            logger.info(
                "Wärmepumpe %s: Tag %s mit %d Starts, Laufzeit im Median %s min (%d Läufe).",
                cid,
                summary["day"],
                summary["starts"],
                "–" if summary["median_run_min"] is None else f"{summary['median_run_min']:.0f}",
                summary["runs"],
            )
        entries[cid] = entry
    _save(entries, path)
    return finished


def mark_cycle_start(
    live_kw_by_id: dict[str, float | None],
    now: datetime,
    *,
    path: str | None = None,
) -> None:
    """Live power of each heat pump at the cycle start (``None`` = not measured)."""
    if not live_kw_by_id:
        return
    entries = load(path)
    day = now.date().isoformat()
    for cid, power_kw in live_kw_by_id.items():
        entries[cid] = runs.mark_cycle_start(entries.get(cid), day, power_kw, now)
    _save(entries, path)


def record_sent_targets(
    targets_c: dict[str, float], now: datetime, *, path: str | None = None
) -> None:
    if not targets_c:
        return
    entries = load(path)
    day = now.date().isoformat()
    for cid, target in targets_c.items():
        entries[cid] = runs.record_sent_target(entries.get(cid), day, float(target or 0.0))
    _save(entries, path)


def plan_run_inputs(cid: str, now: datetime, *, path: str | None = None) -> runs.PlanRunInputs:
    return runs.plan_run_inputs(load(path).get(cid), now.date().isoformat(), now)


def day_metrics(
    cid: str, now: datetime, slot_minutes: float, *, path: str | None = None
) -> dict[str, Any]:
    """Starts and median run of today so far (open run included) and of the previous day."""
    entry = load(path).get(cid)
    if not entry:
        return {"today": None, "previous_day": None}
    today = now.date().isoformat()
    return {
        "today": (
            runs.day_summary(entry, slot_minutes).as_dict()
            if str(entry.get("day")) == today
            else None
        ),
        "previous_day": entry.get("previous_day"),
    }
