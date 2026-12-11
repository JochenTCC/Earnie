"""Time helpers of the EU market features: planning timezone, hour slots, month chunks."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

import config


def planning_timezone() -> ZoneInfo:
    return ZoneInfo(config.get_planning_timezone())


def normalize_hour_slot(moment: datetime) -> datetime:
    tz = planning_timezone()
    if moment.tzinfo is None:
        aligned = moment.replace(tzinfo=tz)
    else:
        aligned = moment.astimezone(tz)
    return aligned.replace(minute=0, second=0, microsecond=0)


def month_ranges(start: date, end: date) -> list[tuple[date, date]]:
    """Teilt [start, end) in Monatsblöcke für API-Abrufe."""
    if end <= start:
        raise ValueError("end muss nach start liegen.")
    ranges: list[tuple[date, date]] = []
    cursor = start.replace(day=1)
    while cursor < end:
        next_month = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        chunk_end = min(next_month, end)
        chunk_start = max(cursor, start)
        if chunk_start < chunk_end:
            ranges.append((chunk_start, chunk_end))
        cursor = next_month
    return ranges


def _dedupe_hourly_mean(frame: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """Mittelt doppelte Stunden-Slots."""
    if frame.index.has_duplicates:
        return frame.groupby(level=0).mean()
    return frame
