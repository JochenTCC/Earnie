"""State of the day-ahead prices after the last fetch, for the cockpit warning.

``data.tared_live_market`` writes ``runtime/market_price_status.json`` on every fetch, also when no
source had a price: the cycle then aborts and leaves no run state the cockpit could read.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, time, timedelta
from typing import Any

from runtime_store.persist_paths import runtime_path
from settings.json_io import write_bytes_atomic

logger = logging.getLogger(__name__)

STATUS_FILENAME = "market_price_status.json"
# Tomorrow's auction is usually on every source by 13:30; before this hour its absence is normal.
TOMORROW_OVERDUE = time(14, 0)
# An older status says nothing about now (the cockpit reports a stopped main.py itself).
STATUS_MAX_AGE = timedelta(hours=2)

PROBLEM_UNAVAILABLE = "unavailable"
PROBLEM_MISSING = "missing"
PROBLEM_HOURLY = "hourly"


def status_path() -> str:
    return runtime_path(STATUS_FILENAME)


def save_status(
    *,
    checked_at: datetime,
    available: bool,
    hourly_last: str | None = None,
    missing_from: str | None = None,
    failed_sources: list[str] | None = None,
) -> None:
    """Write the status; a failed write is logged and never stops the planning cycle."""
    payload = {
        "checked_at": checked_at.isoformat(),
        "available": available,
        "hourly_last": hourly_last,
        "missing_from": missing_from,
        "failed_sources": failed_sources or [],
    }
    try:
        write_bytes_atomic(status_path(), json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    except OSError as exc:
        logger.warning("Preisstatus nicht geschrieben (%s): %s", status_path(), exc)


def load_status() -> dict[str, Any] | None:
    path = status_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        datetime.fromisoformat(payload["checked_at"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Preisstatus %s nicht lesbar: %s", path, exc)
        return None
    return payload


def current_problem(status: dict[str, Any] | None, now: datetime) -> str | None:
    """The problem the prices have at ``now`` (aware local time), worst first; ``None`` when fine."""
    if not status or now - datetime.fromisoformat(status["checked_at"]) > STATUS_MAX_AGE:
        return None
    if not status["available"]:
        return PROBLEM_UNAVAILABLE
    missing_from = status.get("missing_from")
    if missing_from:
        missing = datetime.fromisoformat(missing_from).astimezone(now.tzinfo)
        if missing.date() <= now.date() or now.time() >= TOMORROW_OVERDUE:
            return PROBLEM_MISSING
    hourly_last = status.get("hourly_last")
    if hourly_last and datetime.fromisoformat(hourly_last) + timedelta(minutes=15) > now:
        return PROBLEM_HOURLY
    return None
