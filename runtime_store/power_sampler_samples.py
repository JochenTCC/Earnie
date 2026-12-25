"""Sample records of the power interval sampler: timestamps, ordering, slot matching, means.

Split from ``runtime_store.power_interval_sampler`` (pure move); state and locking stay there.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from data.live_consumption import STEADY_BASELOAD_WINDOW_SEC
from optimizer.schedule import QUARTER_HOUR_MINUTES, quarter_hour_slot_start


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat(timespec="seconds")


def _utc_instant(now: datetime | None) -> datetime:
    """The instant of a sample or close: the clock's UTC time without ``now``.

    ``datetime.now()`` cannot tell the two passes of the repeated autumn hour apart, so the
    instant comes from the UTC clock; a given naive ``now`` is a host clock time.
    """
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        from runtime_store.capacity_peak_store import host_aware

        now = host_aware(now)
    return now.astimezone(timezone.utc)


def _interval_start_instant(start: datetime, closed_at_utc: datetime) -> datetime:
    """Instant of a naive host-clock interval start closed at ``closed_at_utc``.

    In the repeated autumn hour the wall clock has two instants; the interval is the latest
    one that does not lie after the close.
    """
    from runtime_store.capacity_peak_store import host_aware

    candidates = sorted(
        {host_aware(start.replace(fold=fold)).astimezone(timezone.utc) for fold in (0, 1)}
    )
    before = [moment for moment in candidates if moment <= closed_at_utc]
    return before[-1] if before else candidates[0]


def _sample_instant(sample: dict[str, Any]) -> datetime | None:
    raw = sample.get("ts_utc")
    if not raw:
        return None
    return datetime.fromisoformat(str(raw)).astimezone(timezone.utc)


def _sample_from_snapshot(
    snapshot: dict[str, Any],
    *,
    now: datetime,
    soc_percent: float | None,
    soc_percent_by_ess: dict[str, float] | None = None,
) -> dict[str, Any]:
    flex = snapshot.get("flex_kw") or {}
    sample: dict[str, Any] = {
        "ts": _iso(now),
        "pv_kw": float(snapshot.get("pv_kw") or 0.0),
        "grid_kw": float(snapshot.get("grid_kw") or 0.0),
        "battery_kw": float(snapshot.get("battery_kw") or 0.0),
        "house_kw": float(snapshot.get("house_kw") or 0.0),
        "baseload_kw": float(snapshot.get("baseload_kw") or 0.0),
        "flex_sum_kw": float(snapshot.get("flex_sum_kw") or 0.0),
        "flex_kw": {str(k): float(v) for k, v in flex.items()},
    }
    if soc_percent is not None:
        sample["soc_percent"] = float(soc_percent)
    if soc_percent_by_ess:
        sample["soc_percent_by_ess"] = {str(k): float(v) for k, v in soc_percent_by_ess.items()}
    return sample


def _append_sample(state: dict[str, Any], sample: dict[str, Any]) -> None:
    """Add ``sample`` in time order.

    A tick stores its sample after its live reads, so the cycle's decision sample can come
    in between with a later time; start and end values of a slot (SoC, import window) and
    ``latest_sample`` need the samples in time order.
    """
    samples = list(state.get("samples") or [])
    at = _sample_instant(sample)
    index = len(samples)
    if at is not None:
        while index > 0:
            before = _sample_instant(samples[index - 1])
            if before is None or before <= at:
                break
            index -= 1
    samples.insert(index, sample)
    state["samples"] = samples


def _samples_in_interval(
    samples: list[dict[str, Any]],
    interval_start: datetime,
    *,
    start_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Samples of ``[interval_start, +QH)``: by instant where sample and interval have one,
    else by wall clock (older samples; both passes of the repeated hour match there)."""
    start = interval_start.replace(tzinfo=None) if interval_start.tzinfo else interval_start
    end = start + timedelta(minutes=QUARTER_HOUR_MINUTES)
    end_utc = None if start_utc is None else start_utc + timedelta(minutes=QUARTER_HOUR_MINUTES)
    matched: list[dict[str, Any]] = []
    for sample in samples:
        instant = _sample_instant(sample)
        if instant is not None and start_utc is not None:
            if start_utc <= instant < end_utc:
                matched.append(sample)
            continue
        ts = _parse_ts(sample.get("ts"))
        if ts is None:
            continue
        if start <= ts < end:
            matched.append(sample)
    return matched


def _max_sample_gap_sec(
    samples: list[dict[str, Any]],
    interval_start: datetime,
    *,
    start_utc: datetime | None = None,
) -> float | None:
    """Longest stretch of ``[interval_start, +QH)`` without a sample, slot edges included.

    By instant where every sample has one (as ``_samples_in_interval`` matches them), else by
    wall clock; ``None`` without samples or when a sample has no time.
    """
    if not samples:
        return None
    span = timedelta(minutes=QUARTER_HOUR_MINUTES)
    instants = [_sample_instant(sample) for sample in samples]
    if start_utc is not None and all(instant is not None for instant in instants):
        points = [start_utc, *sorted(instants), start_utc + span]
    else:
        start = interval_start.replace(tzinfo=None) if interval_start.tzinfo else interval_start
        stamps = [_parse_ts(sample.get("ts")) for sample in samples]
        if any(stamp is None for stamp in stamps):
            return None
        points = [start, *sorted(stamps), start + span]
    return max((later - earlier).total_seconds() for earlier, later in zip(points, points[1:]))


def _mean_float(samples: list[dict[str, Any]], key: str) -> float:
    values = [float(s.get(key) or 0.0) for s in samples]
    return round(sum(values) / len(values), 3)


def _mean_flex(samples: list[dict[str, Any]]) -> dict[str, float]:
    keys: set[str] = set()
    for sample in samples:
        keys.update((sample.get("flex_kw") or {}).keys())
    means: dict[str, float] = {}
    for key in sorted(keys):
        values = [float((s.get("flex_kw") or {}).get(key) or 0.0) for s in samples]
        means[str(key)] = round(sum(values) / len(values), 3)
    return means


def _closing_slot_start(
    interval_start: datetime, closed_at_utc: datetime
) -> tuple[datetime, datetime]:
    """``(naive wall-clock slot start, its UTC instant)`` of the slot to close."""
    start = quarter_hour_slot_start(interval_start)
    if start.tzinfo is not None:
        return start.replace(tzinfo=None), start.astimezone(timezone.utc)
    return start, _interval_start_instant(start, closed_at_utc)


def _drop_up_to_closed_slot(
    state: dict[str, Any],
    samples: list[dict[str, Any]],
    *,
    end: datetime,
    start_utc: datetime,
) -> None:
    """Keep only samples and anchors after the closed slot.

    Also drops what lies before the closed slot: samples and anchors of slots no cycle closed
    (restart, skipped cycle) are never asked for again. The last minutes stay apart in
    ``closed_samples`` for ``recent_samples`` (a regular cycle closes the slot before it plans).
    """
    end_utc = start_utc + timedelta(minutes=QUARTER_HOUR_MINUTES)
    since = end_utc - timedelta(seconds=STEADY_BASELOAD_WINDOW_SEC)
    state["closed_samples"] = [
        sample
        for sample in samples
        if (at := _sample_instant(sample)) is not None and since <= at < end_utc
    ]
    state["samples"] = [
        sample for sample in samples if _sample_after_slot(sample, end=end, end_utc=end_utc)
    ]
    state["energy_anchors"] = {
        key: anchor
        for key, anchor in (state.get("energy_anchors") or {}).items()
        if (_parse_ts(key) or end) >= end
    }
    # The boundary at ``end`` closed this slot and opened the next (its anchor holds it).
    state["energy_boundaries"] = {
        key: readings
        for key, readings in (state.get("energy_boundaries") or {}).items()
        if (_parse_ts(key) or end) > end
    }


def _sample_after_slot(sample: dict[str, Any], *, end: datetime, end_utc: datetime) -> bool:
    """By instant where the sample has one, else by wall clock; unparsable samples stay."""
    instant = _sample_instant(sample)
    if instant is not None:
        return instant >= end_utc
    ts = _parse_ts(sample.get("ts"))
    return ts is None or ts >= end
