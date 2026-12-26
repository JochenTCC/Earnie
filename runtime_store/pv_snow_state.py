"""Persisted PV snow switch state (``planes``, ``history``). Design: internal doc ``pv-snow-switch``."""
from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

FILENAME = "pv_snow_state.json"
HISTORY_MAX = 50
SAFETY_DURATION = timedelta(days=14)

REASON_MEASURED_SHARE = "measured_share"
REASON_FROST_FREE_DAY = "frost_free_day"
REASON_TIME_LIMIT = "time_limit"
REASON_MANUAL = "manual"
REASON_PLANE_REMOVED = "plane_removed"

_NEW_FIELDS = ("frost_day", "last_temp_slot", "planned_end", "planned_end_reason")


def _path() -> str:
    return runtime_path(FILENAME)


def empty_state() -> dict[str, Any]:
    return {"planes": {}, "history": []}


def _parse_ts(value: Any, *, field: str, plane: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{FILENAME}: Fläche '{plane}' ohne '{field}'.")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"{FILENAME}: '{field}' von '{plane}' ohne Zeitzone.")
    return parsed


def _upgrade_legacy_entry(entry: dict[str, Any], plane: str) -> None:
    entry.setdefault("last_counted_slot", None)
    if "frost_day" not in entry:
        since = _parse_ts(entry.get("since"), field="since", plane=plane)
        entry["until"] = (since + SAFETY_DURATION).isoformat()
        for key in _NEW_FIELDS:
            entry.setdefault(key, None)


def _validate_frost_day(frost_day: Any, plane: str) -> None:
    if frost_day is None:
        return
    if not (
        isinstance(frost_day, dict)
        and isinstance(frost_day.get("date"), str)
        and isinstance(frost_day.get("frost"), bool)
        and isinstance(frost_day.get("samples"), int)
    ):
        raise ValueError(
            f"{FILENAME}: 'frost_day' von '{plane}' braucht date, frost, samples."
        )
    try:
        date.fromisoformat(frost_day["date"])
    except ValueError as exc:
        raise ValueError(
            f"{FILENAME}: 'frost_day.date' von '{plane}' ist kein ISO-Datum "
            f"({frost_day['date']!r})."
        ) from exc


def _validate_entry(plane: str, entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ValueError(f"{FILENAME}: Eintrag '{plane}' muss ein Objekt sein.")
    entry = dict(entry)
    factor = entry.get("factor")
    if not isinstance(factor, (int, float)) or not 0.0 <= float(factor) <= 1.0:
        raise ValueError(f"{FILENAME}: Faktor von '{plane}' muss in [0, 1] liegen.")
    _parse_ts(entry.get("since"), field="since", plane=plane)
    _parse_ts(entry.get("until"), field="until", plane=plane)
    if not isinstance(entry.get("good_cycles"), int):
        raise ValueError(f"{FILENAME}: 'good_cycles' von '{plane}' fehlt.")
    _upgrade_legacy_entry(entry, plane)
    for key in _NEW_FIELDS:
        if key not in entry:
            raise ValueError(f"{FILENAME}: '{key}' von '{plane}' fehlt.")
    for key in ("last_counted_slot", "last_temp_slot", "planned_end"):
        if entry[key] is not None:
            _parse_ts(entry[key], field=key, plane=plane)
    _validate_frost_day(entry["frost_day"], plane)
    return entry


def _validate(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{FILENAME}: muss ein Objekt sein.")
    planes = raw.get("planes")
    history = raw.get("history")
    if not isinstance(planes, dict) or not isinstance(history, list):
        raise ValueError(f"{FILENAME}: 'planes' (Objekt) und 'history' (Liste) fehlen.")
    out: dict[str, Any] = {}
    for plane, entry in planes.items():
        out[plane] = _validate_entry(plane, entry)
    return {"planes": out, "history": list(history)}


def load_state() -> dict[str, Any]:
    """Current state, empty without file; ``ValueError`` or ``OSError`` for a broken file."""
    path = _path()
    if not os.path.isfile(path):
        return empty_state()
    with open(path, encoding="utf-8") as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{FILENAME}: kein gültiges JSON ({exc}).") from exc
    return _validate(raw)


def save_state(state: dict[str, Any]) -> None:
    from runtime_store.migration.io_util import write_json_atomic

    payload = _validate(state)
    payload["history"] = payload["history"][-HISTORY_MAX:]
    write_json_atomic(Path(_path()), payload)


def plane_until(entry: dict[str, Any], plane: str) -> datetime:
    return _parse_ts(entry.get("until"), field="until", plane=plane)


def plane_since(entry: dict[str, Any], plane: str) -> datetime:
    return _parse_ts(entry.get("since"), field="since", plane=plane)


def activate(
    state: dict[str, Any],
    planes: list[str],
    *,
    now: datetime,
    set_by: str,
    factor: float = 0.0,
) -> dict[str, Any]:
    """Copy of ``state`` with ``planes`` marked snow-covered at ``factor``, with an end time ``until``."""
    if not planes:
        raise ValueError("Schnee-Schalter: keine PV-Fläche gewählt.")
    if now.tzinfo is None:
        raise ValueError("Schnee-Schalter: Zeitpunkte brauchen eine Zeitzone.")
    out = {"planes": dict(state["planes"]), "history": list(state["history"])}
    for plane in planes:
        out["planes"][plane] = {
            "factor": float(factor),
            "since": now.isoformat(),
            "until": (now + SAFETY_DURATION).isoformat(),
            "set_by": set_by,
            "good_cycles": 0,
            "last_counted_slot": None,
            "frost_day": None,
            "last_temp_slot": None,
            "planned_end": None,
            "planned_end_reason": None,
        }
    return out


def release(
    state: dict[str, Any],
    planes: list[str],
    *,
    now: datetime,
    reason: str,
) -> dict[str, Any]:
    """End the entries of ``planes`` and append them to the history."""
    out = {"planes": dict(state["planes"]), "history": list(state["history"])}
    for plane in planes:
        entry = out["planes"].pop(plane, None)
        if entry is None:
            continue
        out["history"].append(
            {
                "plane": plane,
                "since": entry["since"],
                "ended": now.isoformat(),
                "reason": reason,
            }
        )
    out["history"] = out["history"][-HISTORY_MAX:]
    return out


def expire(
    state: dict[str, Any], *, now: datetime, known_planes: set[str]
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """(state, [(plane, reason)]) with expired or no longer configured planes released."""
    ended: list[tuple[str, str]] = []
    out = state
    for plane, entry in sorted(state["planes"].items()):
        if plane not in known_planes:
            logger.warning(
                "PV-Schnee-Schalter: Fläche '%s' ist nicht mehr konfiguriert — beendet.",
                plane,
            )
            out = release(out, [plane], now=now, reason=REASON_PLANE_REMOVED)
            ended.append((plane, REASON_PLANE_REMOVED))
        elif plane_until(entry, plane) <= now:
            out = release(out, [plane], now=now, reason=REASON_TIME_LIMIT)
            ended.append((plane, REASON_TIME_LIMIT))
    return out, ended


def active_factors(state: dict[str, Any], *, now: datetime) -> dict[str, float]:
    """Plane id → factor for entries whose ``until`` lies in the future."""
    return {
        plane: float(entry["factor"])
        for plane, entry in state["planes"].items()
        if plane_until(entry, plane) > now
    }


def merge_daemon_result(
    fresh: dict[str, Any], base: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """``fresh`` with the daemon's change ``base`` to ``result`` applied; UI changes win."""
    planes = {k: dict(v) for k, v in fresh["planes"].items()}
    history = list(fresh["history"])
    seen = {json.dumps(h, sort_keys=True) for h in base["history"]}
    added = [h for h in result["history"] if json.dumps(h, sort_keys=True) not in seen]
    for plane, old in base["planes"].items():
        cur = planes.get(plane)
        if cur is None or cur.get("since") != old.get("since"):
            continue
        new = result["planes"].get(plane)
        if new is None:
            planes.pop(plane)
            history.extend(
                h
                for h in added
                if h.get("plane") == plane and h.get("since") == old.get("since")
            )
        else:
            planes[plane] = dict(new)
    return {"planes": planes, "history": history[-HISTORY_MAX:]}
