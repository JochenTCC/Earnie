"""Slot keys of logged times that keep the two passes of the repeated autumn hour apart.

The log wrote naive local times until 2.8: the two passes of 02:xx on the autumn DST night
cannot be told apart there. New entries carry the instant (history ``written_at_utc``,
sampler ``ts_utc``, closed interval ``interval_start_utc``). Readers key slots by the
instant; an old naive time inside the repeated hour is ambiguous and gets no slot (shown as
missing, no order-based guess). Decision 2026-11-30 (maintainer).
"""
from __future__ import annotations

from datetime import datetime, timezone, tzinfo

from optimizer.schedule import quarter_hour_slot_start
from optimizer.slot_duration import fixed_offset_local


def is_ambiguous_wall_clock(naive: datetime, zone: tzinfo) -> bool:
    """True inside the repeated autumn hour of ``zone``: both passes show this wall clock."""
    def _round_trips(fold: int) -> bool:
        aware = naive.replace(tzinfo=zone, fold=fold)
        back = aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        return back == naive

    return _round_trips(0) and _round_trips(1) and (
        naive.replace(tzinfo=zone, fold=0).utcoffset()
        != naive.replace(tzinfo=zone, fold=1).utcoffset()
    )


def parse_utc_instant(value: object) -> datetime | None:
    """An ISO time with offset as aware UTC; ``None`` when missing. A naive value fails loud."""
    if value is None or value == "":
        return None
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError(f"UTC-Zeitstempel ohne Offset: {value!r}")
    return moment.astimezone(timezone.utc)


def instant_slot_key(moment: datetime, zone: tzinfo) -> datetime:
    """Quarter-hour slot of an aware instant in fixed-offset local time of ``zone``.

    Fixed-offset keys keep both passes of the repeated hour distinct (``ZoneInfo`` datetimes
    with the same zone compare by wall clock and ignore ``fold``).
    """
    if moment.tzinfo is None:
        raise ValueError("instant_slot_key braucht eine timezone-aware Zeit.")
    return quarter_hour_slot_start(fixed_offset_local(moment, zone))


def utc_slot_key(moment: datetime) -> datetime:
    """Quarter-hour slot of an aware instant as aware UTC (matches any aware slot by instant)."""
    if moment.tzinfo is None:
        raise ValueError("utc_slot_key braucht eine timezone-aware Zeit.")
    return quarter_hour_slot_start(moment.astimezone(timezone.utc))
