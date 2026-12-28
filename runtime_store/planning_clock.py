"""Planning clock of the live cycle. Spec: internal doc ``early-start-scheduling``."""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Iterator

# Aware UTC instant of the tick the running cycle plans for, or None.
_anchor: ContextVar[datetime | None] = ContextVar("earnie_planning_anchor", default=None)
_frozen: ContextVar[datetime | None] = ContextVar("earnie_planning_frozen", default=None)


def _to_utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def _to_local_naive(moment: datetime) -> datetime:
    return datetime.fromtimestamp(moment.timestamp())


def shift_elapsed(moment: datetime, seconds: float) -> datetime:
    """``moment`` shifted by elapsed seconds, across clock changes; naive in gives system-local naive."""
    shifted = _to_utc(moment) + timedelta(seconds=float(seconds))
    if moment.tzinfo is None:
        return _to_local_naive(shifted)
    return shifted.astimezone(moment.tzinfo)


def elapsed_sec(later: datetime, earlier: datetime) -> float:
    """Seconds between two moments, also across a change of the clock."""
    return (_to_utc(later) - _to_utc(earlier)).total_seconds()


@contextmanager
def planning_anchor(tick: datetime | None) -> Iterator[None]:
    """Plan for ``tick`` within this block; ``None`` keeps the real clock."""
    token = _anchor.set(None if tick is None else _to_utc(tick))
    try:
        yield
    finally:
        _anchor.reset(token)


def anchored_tick() -> datetime | None:
    """The anchored tick as system-local naive datetime, or None."""
    anchor = _anchor.get()
    if anchor is None:
        return None
    return _to_local_naive(anchor)


@contextmanager
def planning_freeze(moment: datetime | None) -> Iterator[None]:
    """Make :func:`planning_now` return ``moment`` within this block; ``None`` keeps the real clock."""
    token = _frozen.set(None if moment is None else moment)
    try:
        yield
    finally:
        _frozen.reset(token)


def _frozen_now(moment: datetime, tz: tzinfo | None) -> datetime:
    if tz is None:
        if moment.tzinfo is None:
            return moment
        return moment.astimezone().replace(tzinfo=None)
    if moment.tzinfo is None:
        local = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return local.astimezone(tz)
    return moment.astimezone(tz)


def planning_now(tz: tzinfo | None = None) -> datetime:
    """``datetime.now(tz)``, never before the anchored tick; a :func:`planning_freeze` moment wins."""
    frozen = _frozen.get()
    if frozen is not None:
        return _frozen_now(frozen, tz)
    real = datetime.now(tz)
    anchor = _anchor.get()
    if anchor is None or _to_utc(real) >= anchor:
        return real
    return _to_local_naive(anchor) if tz is None else anchor.astimezone(tz)


# --- Refresh-ahead for in-process caches

# Epoch seconds until which a cache entry must still be valid, or None.
_valid_until: ContextVar[float | None] = ContextVar("earnie_cache_valid_until", default=None)


@contextmanager
def cache_valid_until(moment: datetime | None) -> Iterator[None]:
    """Within this block, cache entries expiring before ``moment`` count as stale."""
    token = _valid_until.set(None if moment is None else _to_utc(moment).timestamp())
    try:
        yield
    finally:
        _valid_until.reset(token)


def cache_needed_until() -> float | None:
    """The :func:`cache_valid_until` moment [epoch s], None outside of it."""
    return _valid_until.get()


def cache_entry_fresh(
    stored_at_epoch: float, ttl_sec: float, *, now_epoch: float | None = None
) -> bool:
    """True when an entry is within its TTL now and, inside :func:`cache_valid_until`, at that moment."""
    reference = time.time() if now_epoch is None else now_epoch
    until = _valid_until.get()
    if until is not None and until > reference:
        reference = until
    return reference - stored_at_epoch < ttl_sec


def cache_lookahead_sec() -> float:
    """Seconds from now to the :func:`cache_valid_until` moment, 0 outside of it or if past."""
    until = _valid_until.get()
    return 0.0 if until is None else max(0.0, until - time.time())
