"""Shadow-feed mirror and overlay for Loxone push reads."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from ehal.push_signals import HEARTBEAT_ID
from runtime_store.loxone_push_parse import (
    SHADOW_FEED_SOURCE,
    parse_push_value,
)


def _shadow_feed_key(ehal_id: str) -> str:
    return f"loxone:io:{ehal_id}"


def _record_push_to_shadow_feed(
    ehal_id: str,
    text: str,
    *,
    parse_ok: bool,
    changed_ts: str | None = None,
    change_ema_s: float | None = None,
) -> None:
    try:
        from runtime_store.shadow.hooks import record_transport

        entry: dict[str, Any] = {"value": text}
        if changed_ts is not None:
            entry["changed_ts"] = changed_ts
        if change_ema_s is not None:
            entry["change_ema_s"] = change_ema_s
        record_transport(
            _shadow_feed_key(ehal_id),
            ok=parse_ok,
            payload={"LL": entry},
            error=None if parse_ok else "parse_failed",
        )
    except Exception:  # noqa: BLE001 — recorder must never break Prod
        pass


def _inbox_row_from_shadow_feed(ehal_id: str) -> dict[str, Any] | None:
    record = _shadow_feed_record(ehal_id)
    if not isinstance(record, dict):
        return None
    payload = record.get("payload")
    raw = _raw_from_payload(payload)
    if not raw:
        if record.get("ok"):
            return None
        return {
            "value": None,
            "raw": "",
            "parse_ok": False,
            "last_ts": record.get("ts"),
            "count": 1,
            "source": SHADOW_FEED_SOURCE,
        }
    value = parse_push_value(raw) if record.get("ok", True) else None
    row = {
        "value": value,
        "raw": raw,
        "parse_ok": value is not None,
        "last_ts": record.get("ts")
        or datetime.now(timezone.utc).isoformat(),
        "count": 1,
        "source": SHADOW_FEED_SOURCE,
    }
    _copy_change_info(row, payload)
    return row


def _shadow_feed_record(ehal_id: str) -> Any:
    try:
        from runtime_store.shadow.mode import is_shadow_mode
        from runtime_store.shadow.hooks import lookup_record

        if not is_shadow_mode():
            return None
        return lookup_record(_shadow_feed_key(ehal_id), log_missing=False)
    except Exception:  # noqa: BLE001
        return None


def _raw_from_payload(payload: Any) -> str:
    if isinstance(payload, dict):
        return str((payload.get("LL") or {}).get("value") or "").strip()
    if payload is not None:
        return str(payload).strip()
    return ""


def _copy_change_info(row: dict[str, Any], payload: Any) -> None:
    entry = payload.get("LL") if isinstance(payload, dict) else None
    if isinstance(entry, dict):
        for key in ("changed_ts", "change_ema_s"):
            if entry.get(key) is not None:
                row[key] = entry[key]


def _shadow_feed_signals_for_read(ehal_id: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key_id in (ehal_id, HEARTBEAT_ID):
        row = _inbox_row_from_shadow_feed(key_id)
        if row is not None:
            out[key_id] = row
    if ehal_id not in out:
        try:
            from runtime_store.shadow.hooks import warn_missing_feed_key

            warn_missing_feed_key(_shadow_feed_key(ehal_id), "missing")
        except Exception:  # noqa: BLE001
            pass
    return out


def _shadow_feed_overlay_if_active(ehal_id: str) -> dict[str, dict[str, Any]]:
    try:
        from runtime_store.shadow.mode import is_shadow_mode

        if is_shadow_mode():
            return _shadow_feed_signals_for_read(ehal_id)
    except Exception:  # noqa: BLE001
        return {}
    return {}
