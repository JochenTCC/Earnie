"""Inbox of hub push telemetry (``GET /ehal/telemetry/<EHAL-ID>/<value>``, runtime/ehal_push_inbox.json).

Import facade of ``push_inbox_file``, ``loxone_push_parse``, ``loxone_push_shadow_feed`` and
``push_signal_state``. Patch points here: ``expected_repeat_s``; calls within a sibling: patch the sibling.
"""
from __future__ import annotations

import atexit
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from ehal.qualified_ids import field_kind
from runtime_store.planning_clock import planning_now
from runtime_store.push_inbox_file import (  # noqa: F401  (re-exported)
    INBOX_FILENAME,
    INBOX_FILENAME_LEGACY,
    _inbox_path,
    _legacy_inbox_path,
    _load_inbox_from_path,
    _write_inbox,
    load_inbox,
)
from runtime_store.push_read_replay import (
    KIND_COUNTER,
    KIND_READY_BY_TIME,
    KIND_VALUE,
    note_push_read,
    replay_active,
    served_push_read,
)
from runtime_store.loxone_push_parse import (  # noqa: F401  (re-exported)
    HEARTBEAT_ID,
    REQUEST_OPTIMIZE_ID,
    SHADOW_FEED_SOURCE,
    _ID_PATTERN,
    _RETIRED_PLANT_FLAT_PUSH_IDS,
    _UNIT_SUFFIXES,
    is_valid_ehal_id,
    parse_push_value,
)
from runtime_store.loxone_push_parse import (  # noqa: F401  (re-exported)
    MAX_RAW_LEN,
)
from runtime_store.loxone_push_shadow_feed import (  # noqa: F401  (re-exported)
    _inbox_row_from_shadow_feed,
    _record_push_to_shadow_feed,
    _shadow_feed_key,
    _shadow_feed_overlay_if_active,
    _shadow_feed_signals_for_read,
)
from runtime_store.push_signal_state import (  # noqa: F401  (re-exported)
    BEFORE_OUTAGE,
    DEFAULT_REPEAT_S,
    LAST_KNOWN_MAX_S,
    POWER_KINDS,
    REPEAT_ENV,
    REPEAT_ENV_LEGACY,
    STARTUP_WAIT_MAX_S,
    STATE_DIGITAL_HELD,
    STATE_LAST_KNOWN,
    STATE_OK,
    STATE_READ_ERROR,
    STATE_UNKNOWN,
    STATE_UNREADABLE,
    STATE_ZERO_ASSUMED_NEVER,
    STATE_ZERO_ASSUMED_SILENT,
    STATE_ZERO_HELD,
    STATE_ZERO_HELD_NO_LINK,
    _derive_never_received,
    _hold_last_known,
    _is_energy_kind,
    _is_power_kind,
    _parse_ts,
    _resolve_received_value,
    age_seconds,
    derive_state,
    expected_repeat_s,
    is_stale,
    link_alive,
    lost_in_outage,
    push_outage,
    resolve_push_read,
    silent_power_is_zero,
)

logger = logging.getLogger(__name__)

INBOX_FLUSH_INTERVAL_S = 10.0
READY_BY_KIND = "get_evcs_ready_by_time"
_NO_ALARM_RAW = ("", "-")  # texts of a ready-by time without an alarm (a number: 0)
MAX_IDS = 200
_EMA_MIN_S = 0.5
_EMA_MAX_S = 3600.0
_EMA_WEIGHT = 0.3
_CHANGE_EMA_MIN_S = 1.0
_CHANGE_EMA_MAX_S = 900.0

_lock = threading.Lock()
_flush_lock = threading.Lock()
_memory: dict[str, dict[str, Any]] = {}
_last_known: dict[str, tuple[float, datetime]] = {}
_dirty = False
_dirty_path: str | None = None
_flush_timer: threading.Timer | None = None
_last_flush_mono = 0.0


def _cancel_flush_timer_unlocked() -> None:
    global _flush_timer
    if _flush_timer is not None:
        _flush_timer.cancel()
        _flush_timer = None


def _schedule_flush_unlocked() -> None:
    global _flush_timer
    if _flush_timer is not None:
        return
    if _last_flush_mono <= 0.0:
        delay = 0.0
    else:
        delay = max(0.0, INBOX_FLUSH_INTERVAL_S - (time.monotonic() - _last_flush_mono))
    timer = threading.Timer(delay, flush_inbox_now)
    timer.daemon = True
    _flush_timer = timer
    timer.start()


def _mark_dirty_unlocked() -> None:
    global _dirty, _dirty_path
    if not _dirty:
        _dirty_path = _inbox_path()
    _dirty = True
    _schedule_flush_unlocked()


def flush_inbox_now() -> None:
    """Write the in-process inbox to disk now; returns when everything recorded before is written."""
    global _dirty, _dirty_path, _last_flush_mono
    with _flush_lock:
        with _lock:
            if not _dirty:
                return
            snapshot = {k: dict(v) for k, v in _memory.items()}
            path = _dirty_path or _inbox_path()
            _dirty = False
            _dirty_path = None
            _cancel_flush_timer_unlocked()
            _last_flush_mono = time.monotonic()
        _write_inbox(snapshot, path)
        with _lock:
            if _dirty:
                _schedule_flush_unlocked()


def clear_inbox() -> None:
    """Delete all stored pushes, in memory and on disk."""
    global _dirty, _dirty_path, _last_flush_mono
    with _flush_lock, _lock:
        _cancel_flush_timer_unlocked()
        _dirty = False
        _dirty_path = None
        _last_flush_mono = 0.0
        _memory.clear()
        _last_known.clear()
        for path in (_inbox_path(), _legacy_inbox_path()):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning("ehal push inbox clear failed (%s): %s", path, exc)


def reset_memory_for_tests() -> None:
    """Clear the in-process cache and pending flush state (tests)."""
    global _dirty, _dirty_path, _last_flush_mono
    with _flush_lock, _lock:
        _cancel_flush_timer_unlocked()
        _dirty = False
        _dirty_path = None
        _last_flush_mono = 0.0
        _memory.clear()
        _last_known.clear()


def hydrate_memory_from_disk() -> None:
    """Load JSON into the in-process cache once (daemon start)."""
    with _lock:
        if _memory:
            return
        rows = load_inbox()
        _memory.update(rows)
        for ehal_id, row in rows.items():
            if row.get("parse_ok", True) and row.get("value") is not None:
                ts = _parse_ts(row.get("last_ts")) or datetime.now(timezone.utc)
                _last_known[ehal_id] = (float(row["value"]), ts)


atexit.register(flush_inbox_now)


def record_push(
    ehal_id: str,
    raw: str,
    peer: str = "",
    *,
    now: datetime | None = None,
) -> str:
    """Store one push; returns ``ok``, ``new``, ``bad_id``, ``bad_raw`` or ``full``."""
    if not is_valid_ehal_id(ehal_id):
        return "bad_id"
    text = str(raw if raw is not None else "").strip()
    if not _is_valid_raw(ehal_id, text):
        return "bad_raw"
    return record_parsed_push(ehal_id, text, parse_push_value(text), peer, now=now)


def record_parsed_push(
    ehal_id: str,
    raw: str,
    value: float | None,
    peer: str = "",
    *,
    now: datetime | None = None,
) -> str:
    """Store one push with its parsed value (``None``: not readable); ``ok``, ``new`` or ``full``."""
    text = raw[:MAX_RAW_LEN]
    stamp = now if now is not None else datetime.now(timezone.utc)
    with _lock:
        rows = dict(_memory) if _memory else load_inbox()
        if ehal_id != REQUEST_OPTIMIZE_ID and push_outage(rows, now=stamp):
            rows = {eid: {**old, BEFORE_OUTAGE: True} for eid, old in rows.items()}
            _memory.update(rows)
            _last_known.clear()
        row = rows.get(ehal_id)
        is_new = row is None
        if is_new:
            if len(rows) >= MAX_IDS:
                return "full"
            row = {"first_ts": stamp.isoformat(), "count": 0, "interval_ema_s": None}
        _note_no_alarm(ehal_id, row, text)
        _note_value_change(row, value, stamp)
        _note_push_interval(row, stamp)
        row.update(
            {
                "raw": text,
                "value": value,
                "parse_ok": value is not None,
                "last_ts": stamp.isoformat(),
                "count": int(row.get("count") or 0) + 1,
                "peer": str(peer or "").strip() or "?",
            }
        )
        row.pop(BEFORE_OUTAGE, None)
        rows[ehal_id] = row
        _memory[ehal_id] = dict(row)
        if value is not None:
            _last_known[ehal_id] = (float(value), stamp)
        _mark_dirty_unlocked()
    _record_push_to_shadow_feed(
        ehal_id,
        text,
        parse_ok=value is not None,
        changed_ts=row.get("changed_ts"),
        change_ema_s=row.get("change_ema_s"),
    )
    _record_grid_phase_log(ehal_id, value, text, stamp)
    if is_new:
        logger.info("loxone push inbox: new signal %s (peer %s)", ehal_id, row["peer"])
    return "new" if is_new else "ok"


def _is_valid_raw(ehal_id: str, text: str) -> bool:
    if not text:
        return field_kind(ehal_id) == READY_BY_KIND
    return len(text) <= MAX_RAW_LEN


def _note_no_alarm(ehal_id: str, row: dict[str, Any], text: str) -> None:
    if text not in _NO_ALARM_RAW or field_kind(ehal_id) != READY_BY_KIND:
        return
    _last_known.pop(ehal_id, None)
    if row.get("raw") not in _NO_ALARM_RAW:
        logger.info("EHAL push: '%s' ist leer — kein Wecker gestellt", ehal_id)


def _note_push_interval(row: dict[str, Any], stamp: datetime) -> None:
    previous = _parse_ts(row.get("last_ts"))
    if previous is None:
        return
    delta = (stamp - previous).total_seconds()
    if _EMA_MIN_S <= delta <= _EMA_MAX_S:
        ema = row.get("interval_ema_s")
        row["interval_ema_s"] = round(
            delta if ema is None else (1 - _EMA_WEIGHT) * float(ema) + _EMA_WEIGHT * delta,
            2,
        )


def _note_value_change(row: dict[str, Any], value: float | None, stamp: datetime) -> None:
    if value is None or row.get("value") == value:
        return
    previous_changed = _parse_ts(row.get("changed_ts"))
    if previous_changed is not None:
        delta = (stamp - previous_changed).total_seconds()
        if _CHANGE_EMA_MIN_S <= delta <= _CHANGE_EMA_MAX_S:
            ema = row.get("change_ema_s")
            row["change_ema_s"] = round(
                delta if ema is None else (1 - _EMA_WEIGHT) * float(ema) + _EMA_WEIGHT * delta,
                2,
            )
    row["changed_ts"] = stamp.isoformat()


def _record_grid_phase_log(ehal_id: str, value: float | None, text: str, stamp: datetime) -> None:
    from runtime_store.grid_phase_log import record

    record(ehal_id, value, text, stamp)


def memory_snapshot() -> dict[str, dict[str, Any]]:
    """Copy of the in-process inbox (daemon); falls back to disk when empty."""
    with _lock:
        if _memory:
            return {k: dict(v) for k, v in _memory.items()}
    return load_inbox()


HUB_WRITE_FAILURE_HOLD_FACTOR = 3.0


def hub_write_failure_age_s(*, now: datetime | None = None) -> float | None:
    """Age [s] of a still active hub report of an unapplied setpoint, else ``None``."""
    from ehal.push_signals import HUB_WRITE_FAILED_ID

    row = memory_snapshot().get(HUB_WRITE_FAILED_ID)
    if not isinstance(row, dict):
        return None
    stamp = _parse_ts(row.get("last_ts"))
    if stamp is None:
        return None
    current = now if now is not None else datetime.now(timezone.utc)
    age = (current - stamp).total_seconds()
    if age > HUB_WRITE_FAILURE_HOLD_FACTOR * expected_repeat_s():
        return None
    return max(0.0, age)


def read_control_receipt(
    ehal_id: str,
    *,
    now: datetime | None = None,
) -> tuple[float | None, str, str | None]:
    """``(value, state label, last_ts)`` of a control receipt of any age; never received: value ``None``."""
    eid = str(ehal_id or "").strip()
    if not eid or not is_valid_ehal_id(eid):
        return None, STATE_READ_ERROR, None
    ref = now if now is not None else datetime.now(timezone.utc)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        row = signals.get(eid)
    if row is None or not str(row.get("last_ts") or "").strip():
        return None, "nie empfangen", None
    last_ts = str(row.get("last_ts") or "").strip() or None
    age = age_seconds(row, now=ref)
    age_txt = f"vor {int(age)} s" if age is not None else last_ts
    if not row.get("parse_ok", True) or row.get("value") is None:
        return None, f"Nicht lesbar ({age_txt})", last_ts
    return float(row["value"]), f"OK ({age_txt})", last_ts


def read_push_value(
    ehal_id: str,
    *,
    now: datetime | None = None,
    repeat_s: float | None = None,
) -> tuple[float | None, str]:
    """``(value, state)`` for the optimizer; value ``None`` when there is no usable value."""
    eid = str(ehal_id or "").strip()
    if not eid or not is_valid_ehal_id(eid):
        return None, STATE_READ_ERROR
    replayed, served = served_push_read(KIND_VALUE, eid)
    if replayed:
        return served[0], served[1]
    ref = now if now is not None else datetime.now(timezone.utc)
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        row = signals.get(eid)
        if lost_in_outage(signals, eid, now=ref):
            state, value = STATE_READ_ERROR, None
        else:
            state, value = resolve_push_read(
                eid,
                row,
                link=link_alive(signals, repeat_s=repeat_s, now=ref),
                repeat_s=repeat_s,
                now=ref,
                last_known=_last_known.get(eid),
                silent_zero=silent_power_is_zero(),
            )
        if value is not None and state in (
            STATE_ZERO_ASSUMED_SILENT,
            STATE_ZERO_ASSUMED_NEVER,
            STATE_OK,
            STATE_ZERO_HELD,
            STATE_DIGITAL_HELD,
        ):
            _last_known[eid] = (float(value), ref)
    note_push_read(KIND_VALUE, eid, [value, state])
    return value, state


def read_push_counter(
    ehal_id: str,
    *,
    now: datetime | None = None,
    repeat_s: float | None = None,
) -> float | None:
    """Fresh cumulative counter, or ``None`` when missing or stale."""
    eid = str(ehal_id or "").strip()
    if not eid or not is_valid_ehal_id(eid):
        return None
    replayed, served = served_push_read(KIND_COUNTER, eid)
    if replayed:
        return served
    value = _read_push_counter_live(eid, now=now, repeat_s=repeat_s)
    note_push_read(KIND_COUNTER, eid, value)
    return value


def push_last_ts(ehal_id: str) -> str | None:
    """ISO time of the signal's latest value (``last_ts``), or ``None`` without a row."""
    eid = str(ehal_id or "").strip()
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        row = signals.get(eid)
    if row is None or row.get("last_ts") is None:
        return None
    return str(row["last_ts"])


def push_change_info(ehal_id: str) -> tuple[str | None, float | None]:
    """``(changed_ts, mean change interval [s])`` of the signal; either may be ``None``."""
    eid = str(ehal_id or "").strip()
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        row = signals.get(eid)
    if row is None or row.get("changed_ts") is None:
        return None, None
    ema = row.get("change_ema_s")
    return str(row["changed_ts"]), None if ema is None else float(ema)


def _read_push_counter_live(
    eid: str,
    *,
    now: datetime | None,
    repeat_s: float | None,
) -> float | None:
    ref = now if now is not None else datetime.now(timezone.utc)
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        row = signals.get(eid)
        if row is None:
            return None
        if not row.get("parse_ok", True) or row.get("value") is None:
            return None
        if is_stale(row, repeat_s=repeat_s, now=ref):
            return None
        return float(row["value"])


def read_push_ready_by_time(
    ehal_id: str,
    *,
    now: datetime | None = None,
    repeat_s: float | None = None,
    last_known_max_s: float = LAST_KNOWN_MAX_S,
) -> str | float | None:
    """Ready-by time as Unix/Loxone number or fresh raw text, else ``None``."""
    eid = str(ehal_id or "").strip()
    if not eid or not is_valid_ehal_id(eid):
        return None
    replayed, served = served_push_read(KIND_READY_BY_TIME, eid)
    if replayed:
        return served
    value = _read_push_ready_by_time_live(
        eid, now=now, repeat_s=repeat_s, last_known_max_s=last_known_max_s
    )
    note_push_read(KIND_READY_BY_TIME, eid, value)
    return value


def _read_push_ready_by_time_live(
    eid: str,
    *,
    now: datetime | None,
    repeat_s: float | None,
    last_known_max_s: float,
) -> str | float | None:
    ref = now if now is not None else datetime.now(timezone.utc)
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        if lost_in_outage(signals, eid, now=ref):
            return None
        row = signals.get(eid)
        held = _last_known.get(eid)
        if row is not None and not is_stale(row, repeat_s=repeat_s, now=ref):
            return _fresh_ready_by_time(row)
        _state, value = _hold_last_known(held, now=ref, max_age_s=last_known_max_s)
    if value is not None and value > 0:
        return float(value)
    if row is None or not _alarm_outlives_its_pushes():
        return None
    return _held_ready_by_time(eid, row, now=now)


def _alarm_outlives_its_pushes() -> bool:
    from integrations import ehal_live

    return not ehal_live.is_ha_backend()


def _silent_alarm_is_off(
    signals: dict[str, dict[str, Any]],
    row: dict[str, Any],
    held: tuple[float, datetime] | None,
    *,
    now: datetime,
) -> bool:
    if _alarm_outlives_its_pushes() or not is_stale(row, now=now):
        return False
    return _hold_last_known(held, now=now)[1] is None and link_alive(signals, now=now)


def push_says_no_alarm(ehal_id: str, *, now: datetime | None = None) -> bool:
    """True when the smarthome has no alarm set for a ready-by time; False in replay."""
    eid = str(ehal_id or "").strip()
    if replay_active() or not eid or not is_valid_ehal_id(eid):
        return False
    feed_overlay = _shadow_feed_overlay_if_active(eid)
    with _lock:
        signals = dict(_memory) if _memory else load_inbox()
        if feed_overlay:
            signals = {**signals, **feed_overlay}
        row = signals.get(eid)
        held = _last_known.get(eid)
    if row is None:
        return False
    ref = now if now is not None else datetime.now(timezone.utc)
    if _silent_alarm_is_off(signals, row, held, now=ref):
        return True
    if row.get("parse_ok", True) and row.get("value") is not None:
        return float(row["value"]) <= 0
    return str(row.get("raw") or "").strip() in _NO_ALARM_RAW


def _fresh_ready_by_time(row: dict[str, Any]) -> str | float | None:
    if row.get("parse_ok", True) and row.get("value") is not None:
        number = float(row["value"])
        return number if number > 0 else None
    raw = str(row.get("raw") or "").strip()
    if not raw:
        return None
    return _ready_by_text_across_midnight(raw, _parse_ts(row.get("last_ts")))


def _held_ready_by_time(eid: str, row: dict[str, Any], *, now: datetime | None) -> float | None:
    import config
    from optimizer.charging_schedule import parse_loxone_ready_by_time

    received = _parse_ts(row.get("last_ts"))
    number = row.get("value")
    if received is None or (number is not None and float(number) <= 0):
        return None
    tz = ZoneInfo(config.get_planning_timezone())
    planned = planning_now(tz) if now is None else now
    raw = str(row.get("raw") or "") if number is None else float(number)
    deadline = parse_loxone_ready_by_time(raw, received.astimezone(tz))
    if deadline is None or deadline <= planned:
        return None
    if str(raw).lower().startswith("heute") and deadline.date() != received.astimezone(tz).date():
        return None
    logger.info(
        "EHAL push: '%s' seit %s ohne neuen Wert — Fertig-Zeit %s gilt weiter",
        eid,
        received.astimezone(tz).strftime("%d.%m. %H:%M"),
        deadline.strftime("%d.%m. %H:%M"),
    )
    return deadline.timestamp()


def _ready_by_text_across_midnight(raw: str, received: datetime | None) -> str | float:
    import config
    from optimizer.charging_schedule import parse_loxone_relative_ready_by

    if received is None:
        return raw
    tz = ZoneInfo(config.get_planning_timezone())
    planned, received = planning_now(tz), received.astimezone(tz)
    if received.date() >= planned.date():
        return raw
    deadline = parse_loxone_relative_ready_by(raw, received)
    if deadline is None or deadline <= planned:
        return raw
    return deadline.timestamp()


def wait_for_push_link(
    *,
    timeout_s: float = STARTUP_WAIT_MAX_S,
    poll_s: float = 0.5,
    now_fn=None,
    sleep_fn=None,
) -> bool:
    """Block until ``link_alive`` or ``timeout_s``. Returns True when the link is up."""
    import time as _time

    sleep = sleep_fn or _time.sleep
    clock = now_fn or (lambda: datetime.now(timezone.utc))
    deadline = clock().timestamp() + float(timeout_s)
    while clock().timestamp() < deadline:
        signals = memory_snapshot()
        if link_alive(signals, now=clock()):
            logger.info("loxone push: link alive (heartbeat/analog) before first run")
            return True
        sleep(poll_s)
    logger.warning(
        "loxone push: no link within %.0fs — continuing (reads may use last-known / errors)",
        timeout_s,
    )
    return False


_link_was_alive: bool | None = None


def log_link_transition(*, now: datetime | None = None) -> None:
    """Emit a log line when the Miniserver push link appears or drops."""
    global _link_was_alive
    ref = now if now is not None else datetime.now(timezone.utc)
    alive = link_alive(memory_snapshot(), now=ref)
    if _link_was_alive is None:
        _link_was_alive = alive
        return
    if alive and not _link_was_alive:
        logger.warning("loxone push: link restored")
    elif not alive and _link_was_alive:
        logger.warning("loxone push: link lost (no fresh non-zero push within stale limit)")
    _link_was_alive = alive
