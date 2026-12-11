"""Peak of the total power flow in the Produktiv-Log (reference for the Monitor Sankey height)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from runtime_store import optimization_history
from runtime_store.slot_ist_powers import (
    closed_interval_usable,
    decision_snapshot,
    snapshot_from_closed_interval,
)

PEAK_WINDOW_DAYS = 7


def source_flow_kw(pv_kw: float, grid_kw: float, battery_kw: float) -> float:
    """Total flow = sum of the sources: PV + grid import + battery discharge (kW, each ≥ 0)."""
    return max(0.0, float(pv_kw)) + max(0.0, float(grid_kw)) + max(0.0, float(battery_kw))


def _entry_flows_kw(entry: dict[str, Any]) -> list[float]:
    """Flows of one log entry: the closed interval's mean and the snapshot at the decision."""
    snapshots = [decision_snapshot(entry)]
    closed = entry.get("closed_interval")
    if closed_interval_usable(closed):
        snapshots.append(snapshot_from_closed_interval(closed))
    return [
        source_flow_kw(snap["pv_kw"], snap["grid_kw"], snap["battery_kw"])
        for snap in snapshots
        if all(key in snap for key in ("pv_kw", "grid_kw", "battery_kw"))
    ]


def peak_source_flow_kw(*, now: datetime | None = None, days: int = PEAK_WINDOW_DAYS) -> float | None:
    """Highest total flow logged in the last ``days`` days; ``None`` without a usable entry.

    Raises ``optimization_history.HistoryReadError`` when the log cannot be read.
    """
    end = now or datetime.now(timezone.utc)
    entries = optimization_history.load_replay_entries_between(end - timedelta(days=days), end)
    flows = [flow for entry in entries for flow in _entry_flows_kw(entry)]
    peak = max(flows, default=0.0)
    return peak if peak > 0.0 else None
