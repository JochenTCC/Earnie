"""Slot keys of logged times that keep the two passes of the repeated autumn hour apart.

The log wrote naive local times until 2.8: the two passes of 02:xx on the autumn DST night
cannot be told apart there. New entries carry the instant (history ``written_at_utc``,
sampler ``ts_utc``, closed interval ``interval_start_utc``). Readers key slots by the
instant; an old naive time inside the repeated hour is ambiguous and gets no slot (shown as
missing, no order-based guess). Decision 2026-11-30 (maintainer).
"""
from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from typing import Any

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


def _host_offset(naive: datetime, fold: int) -> object:
    # Imported here and called through the module so tests can patch ``host_aware``.
    from runtime_store import capacity_peak_store

    return capacity_peak_store.host_aware(naive.replace(fold=fold)).utcoffset()


def host_instant(moment: datetime) -> datetime | None:
    """A logged time as aware UTC; ``None`` for a naive time inside the host's repeated hour.

    Earnie writes naive times with the host clock (``datetime.now()``), so a naive time is
    host-local, not planning-local: a ``TZ=UTC`` container for a plant in Europe/Vienna
    would otherwise shift every slot by 1-2 h. In the repeated autumn hour of the host zone
    a naive time names two instants (the earlier offset is the larger one there) and gets
    no instant (decision 2026-11-30: no order-based guess).
    """
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc)
    from runtime_store import capacity_peak_store

    if _host_offset(moment, 0) > _host_offset(moment, 1):  # type: ignore[operator]
        return None
    return capacity_peak_store.host_aware(moment).astimezone(timezone.utc)


def _parse_logged_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def log_entry_instant(entry: dict[str, Any]) -> datetime | None:
    """The instant of a log entry as aware UTC; ``None`` without a clear time.

    ``written_at_utc`` (the instant the daemon wrote) wins; else ``completed_at``, else
    ``written_at``, each read by :func:`host_instant` (naive = host clock). The one reader
    for the history chart, the cost analysis, the replay loader and the savings ledger.
    """
    instant = parse_utc_instant(entry.get("written_at_utc"))
    if instant is not None:
        return instant
    for key in ("completed_at", "written_at"):
        parsed = _parse_logged_time(entry.get(key))
        if parsed is not None:
            return host_instant(parsed)
    return None
