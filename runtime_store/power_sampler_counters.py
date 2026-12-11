"""Energy and import counters of the power interval sampler.

Open anchors and the counter overlay of a closed slot, the too-coarse / mismatched counter
record and the import counter knots interpolated on the quarter-hour boundaries. Split from
``runtime_store.power_interval_sampler`` (pure move); state and locking stay there.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from optimizer.schedule import QUARTER_HOUR_MINUTES, quarter_hour_slot_start
from optimizer.slot_duration import DEFAULT_DT_H
from runtime_store.power_sampler_samples import _iso, _parse_ts

# Same logger name as before the split: log records keep their source.
logger = logging.getLogger("runtime_store.power_interval_sampler")

# Shorter import windows (a restart late in the slot) say too little about the quarter hour.
MIN_IMPORT_WINDOW_SEC = 5 * 60
GRID_IMPORT_SOURCE_COUNTER = "counter"
GRID_IMPORT_SOURCE_MEAN = "mean"
# Key in the grid readings: when the import counter's latest value arrived (inbox ``last_ts``).
IMPORT_PUSHED_AT_KEY = "total_pushed_at"
# Since when the import counter holds its value (inbox ``changed_ts``) and how often it changes
# (``change_ema_s``). Carriers repeat unchanged values, so the push time alone does not say that
# the counter stood still until the read (an HA integration that reports every few minutes).
IMPORT_CHANGED_AT_KEY = "total_changed_at"
IMPORT_CHANGE_INTERVAL_KEY = "total_change_interval_s"
# Widest gap between two counter knots that a slot boundary is interpolated across. The signal
# thread samples every 30 s, also while a cycle runs; a counter that reports only every few
# minutes (HA integrations) still leaves gaps that long. Longer gaps are restarts or outages.
MAX_BOUNDARY_GAP_SEC = 5 * 60
# Import counter knots older than this are dropped on every tick with a counter read.
IMPORT_KNOT_MAX_AGE = timedelta(hours=1)


# Last energy reading of a tick or close (``{"ts", "readings"}``) and the counter readings
# interpolated on slot boundaries (``{boundary: readings}``): the end of one slot and the
# start of the next.
ENERGY_LAST_KEY = "energy_last"
ENERGY_BOUNDARIES_KEY = "energy_boundaries"
_COUNTER_KEYS = ("total", "total_neg")


def _interpolate_channel(
    before: Any, after: dict[str, Any], share: float, *, span_h: float
) -> dict[str, Any]:
    """``after`` with its counters moved back to ``share`` of the way from ``before``.

    A counter too coarse for a quarter hour keeps its raw reading, so the coarse check still
    sees it (an interpolated value shows fine decimals). So does a counter that went back or
    jumped implausibly (reset, rescale): split on the boundary, both slots would see half of
    it; raw, only the ending slot does (review of 47f98f74).
    """
    from integrations.loxone_meter_energy import (
        counter_delta_implausible,
        counter_readings_too_coarse,
        mono_delta_kwh,
    )

    out = dict(after)
    if not isinstance(before, dict):
        return out
    for key in _COUNTER_KEYS:
        earlier, later = before.get(key), after.get(key)
        if earlier is None or later is None or counter_readings_too_coarse(earlier, later):
            continue
        delta = mono_delta_kwh(earlier, later)
        if delta is None or counter_delta_implausible(delta, dt_h=span_h):
            continue
        out[key] = float(earlier) + (float(later) - float(earlier)) * share
    return out


def _interpolate_readings(
    before: dict[str, Any], after: dict[str, Any], share: float, *, span_h: float
) -> dict[str, Any]:
    """``after`` interpolated back from ``before`` (``span_h`` hours earlier) by ``share``."""
    out: dict[str, Any] = {}
    for channel, read in after.items():
        if channel == "flex" and isinstance(read, dict):
            flex_before = before.get("flex") if isinstance(before.get("flex"), dict) else {}
            out["flex"] = {
                cid: _interpolate_channel(flex_before.get(cid), flex_read, share, span_h=span_h)
                for cid, flex_read in read.items()
                if isinstance(flex_read, dict)
            }
        elif isinstance(read, dict):
            out[channel] = _interpolate_channel(before.get(channel), read, share, span_h=span_h)
        else:
            out[channel] = read
    return out


def _boundary_readings(
    state: dict[str, Any],
    boundary: datetime,
    *,
    moment: datetime,
    readings: dict[str, Any],
) -> dict[str, Any] | None:
    """Counters at ``boundary``, linear between the last reading and ``readings`` at ``moment``.

    ``None`` unless the last reading lies before the boundary and ``moment`` after it, at most
    ``MAX_BOUNDARY_GAP_SEC`` apart (a restart or outage keeps the raw readings).
    """
    last = state.get(ENERGY_LAST_KEY)
    if not isinstance(last, dict) or not isinstance(last.get("readings"), dict):
        return None
    last_at = _parse_ts(last.get("ts"))
    if last_at is None or not last_at <= boundary <= moment:
        return None
    span = (moment - last_at).total_seconds()
    if span > MAX_BOUNDARY_GAP_SEC:
        return None
    share = 1.0 if span <= 0 else (boundary - last_at).total_seconds() / span
    return _interpolate_readings(last["readings"], readings, share, span_h=span / 3600.0)


def _note_energy_reading(
    state: dict[str, Any], *, moment: datetime, readings: dict[str, Any]
) -> None:
    last_at = _parse_ts((state.get(ENERGY_LAST_KEY) or {}).get("ts"))
    # A tick that read before a close but stores after it must not move the last reading back.
    if last_at is None or moment >= last_at:
        state[ENERGY_LAST_KEY] = {"ts": _iso(moment), "readings": readings}


def _store_boundary(
    state: dict[str, Any], boundary: datetime, readings: dict[str, Any]
) -> dict[str, Any]:
    """Keep the first value found for ``boundary``; it also opens the slot that starts there."""
    key = _iso(boundary)
    boundaries = dict(state.get(ENERGY_BOUNDARIES_KEY) or {})
    stored = boundaries.setdefault(key, readings)
    state[ENERGY_BOUNDARIES_KEY] = boundaries
    anchors = dict(state.get("energy_anchors") or {})
    anchors.setdefault(key, {"open": stored, "open_ts": key})
    state["energy_anchors"] = anchors
    return stored


def _note_energy_open_anchor(
    state: dict[str, Any],
    *,
    moment: datetime,
    readings: dict[str, Any] | None,
) -> None:
    """Open the slot of ``moment`` at its start boundary, else at this first reading in it."""
    if not readings:
        return
    slot = quarter_hour_slot_start(moment)
    slot = slot.replace(tzinfo=None) if slot.tzinfo else slot
    at_start = _boundary_readings(state, slot, moment=moment, readings=readings)
    if at_start is not None:
        _store_boundary(state, slot, at_start)
    key = _iso(slot)
    anchors = dict(state.get("energy_anchors") or {})
    if key not in anchors:
        anchors[key] = {"open": readings, "open_ts": _iso(moment)}
        state["energy_anchors"] = anchors
    _note_energy_reading(state, moment=moment, readings=readings)


def _end_readings_at_boundary(
    state: dict[str, Any],
    *,
    slot_end: datetime,
    end_readings: dict[str, Any] | None,
    closed_at: datetime,
) -> dict[str, Any] | None:
    """Counters at ``slot_end``: from a tick after the boundary, else between the last reading
    and the close; the close's own reading when neither is near enough."""
    stored = (state.get(ENERGY_BOUNDARIES_KEY) or {}).get(_iso(slot_end))
    if isinstance(stored, dict):
        if end_readings:
            _note_energy_reading(state, moment=closed_at, readings=end_readings)
        return stored
    if not end_readings:
        return end_readings
    at_end = _boundary_readings(state, slot_end, moment=closed_at, readings=end_readings)
    _note_energy_reading(state, moment=closed_at, readings=end_readings)
    if at_end is None:
        return end_readings
    return _store_boundary(state, slot_end, at_end)


def _overlay_energy_counters(
    closed: dict[str, Any],
    *,
    interval_start: datetime,
    state: dict[str, Any],
    end_readings: dict[str, Any] | None,
    closed_at: datetime,
) -> dict[str, Any]:
    from integrations.loxone_meter_energy import (
        flex_energy_meter_config,
        load_live_profile_consumers,
        overlay_counter_on_closed,
    )

    end_readings = _end_readings_at_boundary(
        state,
        slot_end=interval_start + timedelta(minutes=QUARTER_HOUR_MINUTES),
        end_readings=end_readings,
        closed_at=closed_at,
    )
    key = _iso(interval_start)
    anchors = dict(state.get("energy_anchors") or {})
    open_payload = anchors.pop(key, None)
    state["energy_anchors"] = anchors
    open_readings = None
    if isinstance(open_payload, dict):
        raw_open = open_payload.get("open")
        if isinstance(raw_open, dict):
            open_readings = raw_open
    flex_sources = {
        str(key): "mean" for key in (closed.get("flex_kw") or {})
    }
    if not open_readings:
        out = dict(closed)
        out["ist_power_source"] = {
            "pv": "mean",
            "grid": "mean",
            "battery": "mean",
            "house": "mean",
            "baseload": "mean",
            "flex": flex_sources,
        }
        return out
    flex_cfg = flex_energy_meter_config(load_live_profile_consumers())
    out = overlay_counter_on_closed(
        closed,
        open_readings=open_readings,
        end_readings=end_readings,
        dt_h=DEFAULT_DT_H,
        flex_meter_config=flex_cfg,
    )
    _record_coarse_counters(state, out, closed_at=closed_at)
    return out


def _record_coarse_counters(
    state: dict[str, Any],
    closed: dict[str, Any],
    *,
    closed_at: datetime,
) -> None:
    """Keep too-coarse and mismatched counters for the EHAL-Com warnings.

    ``coarse_counters`` holds ``{channel: last seen}``; ``mismatched_counters`` also the
    counter and mean power of that slot. A channel whose counter is used again (source
    ``counter``) is dropped from ``coarse_counters`` at once, from ``mismatched_counters``
    only when the slot's mean judged the counter: a slot with too few samples (restart)
    keeps the counter unjudged, which says nothing about whether it matches.
    """
    from integrations.loxone_meter_energy import mean_judges_counter

    judged = mean_judges_counter(closed)
    seen = dict(state.get("coarse_counters") or {})
    mismatched = dict(state.get("mismatched_counters") or {})
    sources = closed.get("ist_power_source") or {}
    counted = [ch for ch in ("pv", "grid") if sources.get(ch) == "counter"]
    counted += [
        f"flex:{cid}" for cid, source in (sources.get("flex") or {}).items() if source == "counter"
    ]
    for channel in counted:
        seen.pop(channel, None)
        if judged:
            mismatched.pop(channel, None)
    for channel in closed.get("coarse_counters") or []:
        seen[str(channel)] = _iso(closed_at)
    for channel, values in (closed.get("mismatched_counters") or {}).items():
        mismatched[str(channel)] = {"seen": _iso(closed_at), **dict(values)}
    state["coarse_counters"] = seen
    state["mismatched_counters"] = mismatched


def _grid_import_from_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Import only, as the capacity charge bills it: export inside the slot does not offset it."""
    imports = [max(float(s.get("grid_kw") or 0.0), 0.0) for s in samples]
    return {
        "grid_import_kw": round(sum(imports) / len(imports), 3),
        "grid_import_source": GRID_IMPORT_SOURCE_MEAN,
        "grid_import_start": samples[0].get("ts"),
        "grid_import_end": samples[-1].get("ts"),
    }


def _parse_push_ts(value: Any) -> datetime | None:
    """The inbox ``last_ts`` (aware UTC) on the sampler's clock (naive system-local)."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


def _import_knots(state: dict[str, Any]) -> list[tuple[datetime, float]]:
    knots = [(_parse_ts(t), float(v)) for t, v in (state.get("import_knots") or [])]
    return sorted((t, v) for t, v in knots if t is not None)


def _note_import_knot(
    state: dict[str, Any],
    *,
    moment: datetime,
    readings: dict[str, Any] | None,
) -> None:
    """Remember where the import counter stood, for the interpolation on the slot boundaries.

    A read at ``moment`` says the counter had its value since it changed and still had it one
    change interval before ``moment``: a source that reports every few minutes may already hold
    a newer value it has not sent. Until two changes were seen the read places only the change.
    Without a change time (older inbox or feed) the value counts from its push time up to
    ``moment``. A newer value that holds since before earlier reads (Shadow reads Prod's feed
    late) replaces what those reads said.
    """
    from integrations.loxone_meter_energy import CHANNEL_GRID

    grid = (readings or {}).get(CHANNEL_GRID) or {}
    if grid.get("total") is None:
        return
    total = float(grid["total"])
    oldest = moment - IMPORT_KNOT_MAX_AGE
    knots = [(t, v) for t, v in _import_knots(state) if t >= oldest]
    changed = _parse_push_ts(grid.get(IMPORT_CHANGED_AT_KEY))
    read_at: datetime | None = moment
    if changed is not None:
        since: datetime | None = changed
        interval = grid.get(IMPORT_CHANGE_INTERVAL_KEY)
        read_at = (
            None if interval is None else max(changed, moment - timedelta(seconds=float(interval)))
        )
    else:
        since = _parse_push_ts(grid.get(IMPORT_PUSHED_AT_KEY))
    if since is not None and since <= moment:
        knots = [(t, v) for t, v in knots if not (t >= since and v < total)]
        knots.append((since, total))
    if read_at is not None:
        knots.append((read_at, total))
    knots.sort(key=lambda knot: knot[0])
    state["import_knots"] = [[_iso(t), v] for t, v in knots]


def _counter_at(
    knots: list[tuple[datetime, float]], moment: datetime
) -> tuple[float, float, float] | None:
    """Counter at ``moment``, linear between the knots around it.

    Returns ``(value, gap seconds of the bracket, raw value of the nearer knot)``; ``None``
    when no knot lies on one side of ``moment``.
    """
    before = [(t, v) for t, v in knots if t <= moment]
    after = [(t, v) for t, v in knots if t >= moment]
    if not before or not after:
        return None
    (t0, v0), (t1, v1) = before[-1], after[0]
    gap = (t1 - t0).total_seconds()
    if gap <= 0:
        return v0, 0.0, v0
    share = (moment - t0).total_seconds() / gap
    return v0 + (v1 - v0) * share, gap, v0 if share <= 0.5 else v1


def _grid_import_from_counter(
    state: dict[str, Any],
    *,
    interval_start: datetime,
) -> dict[str, Any] | None:
    """Import counter interpolated on the quarter-hour boundaries by the times of its values.

    Field test 2026-11-23: dividing by the time between the first read in the slot and the
    close read missed the start of the slot whenever the cycle paused the sampler. Where no
    counter value lies before the start (restart in the slot) or after the end, the window
    starts or ends at the nearest value and must still span ``MIN_IMPORT_WINDOW_SEC``.
    ``None`` without such a window, on a counter reset or an implausible delta.
    """
    from integrations.loxone_meter_energy import (
        counter_delta_implausible,
        counter_readings_too_coarse,
    )

    slot_end = interval_start + timedelta(minutes=QUARTER_HOUR_MINUTES)
    knots = _import_knots(state)
    inside_slot = [(t, v) for t, v in knots if interval_start <= t <= slot_end]
    if not inside_slot:
        return None
    # A boundary is interpolated only between knots at most MAX_BOUNDARY_GAP_SEC apart;
    # across a longer gap (restart, outage) the window starts / ends at the nearest knot
    # inside the slot instead (review 2026-11-30: 3.8 kW instead of 1.0 kW after an outage).
    start_at, at_start = interval_start, _counter_at(knots, interval_start)
    # The gap reported is the bracket around the boundary, also when it was too wide to use.
    start_gap = at_start[1] if at_start is not None else 0.0
    if at_start is None or at_start[1] > MAX_BOUNDARY_GAP_SEC:
        start_at, value = inside_slot[0]
        at_start = (value, 0.0, value)
    end_at, at_end = slot_end, _counter_at(knots, slot_end)
    end_gap = at_end[1] if at_end is not None else 0.0
    if at_end is None or at_end[1] > MAX_BOUNDARY_GAP_SEC:
        end_at, value = inside_slot[-1]
        at_end = (value, 0.0, value)
    seconds = (end_at - start_at).total_seconds()
    if seconds < MIN_IMPORT_WINDOW_SEC:
        logger.warning(
            "power_interval_sampler: counter window %.0f s from %s — import stays on mean.",
            max(seconds, 0.0),
            _iso(start_at),
        )
        return None
    inside = [v for t, v in knots if start_at <= t <= end_at]
    values = [at_start[0], *inside, at_end[0]]
    if any(later < earlier - 1e-6 for earlier, later in zip(values, values[1:])):
        logger.warning(
            "power_interval_sampler: import counter went back in %s — import stays on mean.",
            _iso(interval_start),
        )
        return None
    if counter_readings_too_coarse(at_start[2], at_end[2]):
        # Warned once in overlay_counter_on_closed (``coarse_counters``).
        return None
    delta = max(at_end[0] - at_start[0], 0.0)
    if counter_delta_implausible(delta, dt_h=seconds / 3600.0):
        # Warned in overlay_counter_on_closed (``implausible_counters``).
        return None
    return {
        "grid_import_kw": round(delta / (seconds / 3600.0), 3),
        "grid_import_source": GRID_IMPORT_SOURCE_COUNTER,
        "grid_import_start": _iso(start_at),
        "grid_import_end": _iso(end_at),
        "grid_import_gap_sec": round(max(start_gap, end_gap)),
    }


def _prune_import_knots(state: dict[str, Any], slot_end: datetime) -> None:
    """Keep the last knot at or before ``slot_end``: it brackets the next slot's start."""
    knots = _import_knots(state)
    before = [t for t, _ in knots if t <= slot_end]
    keep_from = before[-1] if before else None
    state["import_knots"] = [
        [_iso(t), v] for t, v in knots if keep_from is None or t >= keep_from
    ]
