"""Planning clock for the Live cycle (EarlyStart P1).

A regular cycle may start ``lead`` seconds before its quarter-hour tick ``T``
and must plan for slot ``[T, T+15)``. Inside :func:`planning_anchor` every
planning-relevant "now" (slot start, current hour, today's date, forecast
start) reads :func:`planning_now`, which returns ``max(real now, T)``: frozen
at ``T`` until the tick, real time afterwards (a late cycle stays in slot T).

Outside an anchor — UI, backtesting, out-of-band runs, tests —
:func:`planning_now` is plain ``datetime.now(tz)``.

Measurements keep the real clock on purpose (PV integral, power-interval
sampler, cons_data samples, API rate-limit guards, write timestamps).

Spec: ``docs/dev/done/early-start-scheduling.md`` §4.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Iterator

# Aware UTC instant of the tick the running cycle plans for, or None.
_anchor: ContextVar[datetime | None] = ContextVar("earnie_planning_anchor", default=None)
# Exact instant for offline replay. Unlike the anchor, this may lie in the past.
_frozen: ContextVar[datetime | None] = ContextVar("earnie_planning_frozen", default=None)


def _to_utc(moment: datetime) -> datetime:
    """Naive values are system-local, like ``datetime.now()``."""
    return moment.astimezone(timezone.utc)


def _to_local_naive(moment: datetime) -> datetime:
    """System-local naive time with its ``fold`` (``astimezone()`` drops it)."""
    return datetime.fromtimestamp(moment.timestamp())


def shift_elapsed(moment: datetime, seconds: float) -> datetime:
    """``moment`` plus elapsed seconds, also across a change of the clock (summer/winter time).

    ``moment + timedelta`` counts on the wall clock and is an hour off in those nights.
    """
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
    """Make :func:`planning_now` return ``moment``, including when it is in the past.

    Offline replay uses this so a recorded cycle still counts as "today" for
    delivered energy and forecast alignment. ``None`` keeps the real clock.
    """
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
    """``datetime.now(tz)``, but never before the anchored tick.

    A :func:`planning_freeze` wins over the anchor so replay stays on the
    recorded instant.
    """
    frozen = _frozen.get()
    if frozen is not None:
        return _frozen_now(frozen, tz)
    real = datetime.now(tz)
    anchor = _anchor.get()
    if anchor is None or _to_utc(real) >= anchor:
        return real
    return _to_local_naive(anchor) if tz is None else anchor.astimezone(tz)


# --- Refresh-ahead for in-process caches (EarlyStart prefetch) -------------

# Epoch seconds until which a cache entry must still be valid, or None.
_valid_until: ContextVar[float | None] = ContextVar("earnie_cache_valid_until", default=None)


@contextmanager
def cache_valid_until(moment: datetime | None) -> Iterator[None]:
    """Within this block, cache entries expiring before ``moment`` count as stale.

    The prefetch after a commit uses it so entries that would expire before the
    next cycle are refreshed now, in the idle time, instead of during the cycle.
    """
    token = _valid_until.set(None if moment is None else _to_utc(moment).timestamp())
    try:
        yield
    finally:
        _valid_until.reset(token)


def cache_entry_fresh(
    stored_at_epoch: float, ttl_sec: float, *, now_epoch: float | None = None
) -> bool:
    """True when an entry stored at ``stored_at_epoch`` is valid now — and, inside
    :func:`cache_valid_until`, still at that moment.

    ``now_epoch``: the clock the cache stamped its entries with (default ``time.time()``).
    """
    reference = time.time() if now_epoch is None else now_epoch
    until = _valid_until.get()
    if until is not None and until > reference:
        reference = until
    return reference - stored_at_epoch < ttl_sec


def cache_lookahead_sec() -> float:
    """Seconds from now to the moment of :func:`cache_valid_until`, 0 outside of it.

    For waits kept on another clock (a pause after a failed load): one that ends within this
    span would end before the next cycle has read its inputs, so the prefetch retries now.
    """
    until = _valid_until.get()
    return 0.0 if until is None else max(0.0, until - time.time())
