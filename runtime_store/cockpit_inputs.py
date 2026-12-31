"""Cockpit inputs, planned trips and the smarthome values (runtime file). Design: internal docs ``cockpit-inputs``, ``cockpit-trips``."""
from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

FILENAME = "cockpit_inputs.json"
SCHEMA_VERSION = 2
_VERSION_WITHOUT_TRIPS = 1

KIND_READY_BY = "get_evcs_ready_by_time"
KIND_LIMIT_SOC = "get_evcs_limit_soc"
KIND_SOC_MIN_IMMEDIATE = "get_evcs_soc_min_immediate"
EV_INPUT_KINDS = (KIND_READY_BY, KIND_LIMIT_SOC, KIND_SOC_MIN_IMMEDIATE)
ABSENT_QID = "sens_absent_mode"
_CONVERTED_TRIP = {"id": "v1", "label": "Reise"}


def ev_qid(ev_id: str, kind: str) -> str:
    """Qualified ID of an EV input (``ev.<Kennung>.<kind>``)."""
    from ehal.qualified_ids import qualified_consumer_id

    if kind not in EV_INPUT_KINDS:
        raise ValueError(f"Keine Cockpit-Eingabe: {kind!r}")
    return qualified_consumer_id(str(ev_id), "ev", kind)


def signal_kind(qid: str) -> str:
    """Field kind of a signal key; ValueError for an unknown key."""
    parts = str(qid).split(".")
    if len(parts) == 3 and parts[0] == "ev" and parts[1] and parts[2] in EV_INPUT_KINDS:
        return parts[2]
    raise ValueError(f"{FILENAME}: unbekanntes Signal {qid!r}.")


def _path() -> str:
    from runtime_store.persist_paths import runtime_path

    return runtime_path(FILENAME)


def empty_state() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "signals": {}, "trips": []}


# --- validation


def parse_ts(value: Any, *, what: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{FILENAME}: {what} fehlt.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{FILENAME}: {what} ist kein Zeitpunkt ({value!r}).") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{FILENAME}: {what} ohne Zeitzone ({value!r}).")
    return parsed


def _validate_value(kind: str, value: Any, *, what: str) -> None:
    if kind == KIND_READY_BY:
        parse_ts(value, what=what)
    elif isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise ValueError(f"{FILENAME}: {what} muss eine Zahl von 0 bis 100 sein ({value!r}).")


def _validate_cockpit(qid: str, kind: str, entry: Any) -> None:
    if entry is None:
        return
    if not isinstance(entry, dict):
        raise ValueError(f"{FILENAME}: cockpit von {qid!r} muss ein Objekt sein.")
    _validate_value(kind, entry.get("value"), what=f"cockpit.value von {qid!r}")
    parse_ts(entry.get("set_at"), what=f"cockpit.set_at von {qid!r}")
    parse_ts(entry.get("expires_at"), what=f"cockpit.expires_at von {qid!r}")


def _validate_smarthome(qid: str, kind: str, entry: Any) -> None:
    if entry is None:
        return
    if not isinstance(entry, dict):
        raise ValueError(f"{FILENAME}: smarthome von {qid!r} muss ein Objekt sein.")
    no_alarm = "no_alarm_since" in entry
    if no_alarm:
        if kind != KIND_READY_BY:
            raise ValueError(f"{FILENAME}: {qid!r} kennt kein smarthome.no_alarm_since.")
        parse_ts(entry["no_alarm_since"], what=f"smarthome.no_alarm_since von {qid!r}")
    if not (no_alarm and entry.get("value") is None):
        _validate_value(kind, entry.get("value"), what=f"smarthome.value von {qid!r}")
    parse_ts(entry.get("read_at"), what=f"smarthome.read_at von {qid!r}")
    if "changed_at" not in entry:
        raise ValueError(f"{FILENAME}: smarthome.changed_at von {qid!r} fehlt.")
    if entry["changed_at"] is not None:
        parse_ts(entry["changed_at"], what=f"smarthome.changed_at von {qid!r}")


def _trip_moments(trip: dict[str, Any]) -> tuple[datetime, datetime]:
    return (
        parse_ts(trip.get("start"), what=f"start der Reise {trip.get('id')!r}"),
        parse_ts(trip.get("end"), what=f"end der Reise {trip.get('id')!r}"),
    )


def _checked_trip(trip: Any) -> dict[str, Any]:
    if not isinstance(trip, dict) or set(trip) != {"id", "label", "start", "end"}:
        raise ValueError(f"{FILENAME}: eine Reise braucht genau 'id', 'label', 'start' und 'end'.")
    for key in ("id", "label"):
        if not isinstance(trip[key], str) or not trip[key].strip():
            raise ValueError(f"{FILENAME}: {key} einer Reise fehlt.")
    start, end = _trip_moments(trip)
    if end.timestamp() <= start.timestamp():
        raise ValueError("Die Rückkehr muss nach der Abreise liegen.")
    return dict(trip)


def _validate_trips(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError(f"{FILENAME}: 'trips' (Liste) fehlt.")
    trips = sorted(map(_checked_trip, raw), key=lambda trip: _trip_moments(trip)[0].timestamp())
    if len({trip["id"] for trip in trips}) != len(trips):
        raise ValueError(f"{FILENAME}: eine Reise-ID steht doppelt.")
    for earlier, later in zip(trips, trips[1:]):
        if _trip_moments(later)[0].timestamp() < _trip_moments(earlier)[1].timestamp():
            raise ValueError(
                f"Die Reisen „{earlier['label']}“ und „{later['label']}“ überschneiden sich."
            )
    return trips


def _with_trips(raw: dict[str, Any]) -> dict[str, Any]:
    signals = raw.get("signals")
    if not isinstance(signals, dict) or ABSENT_QID not in signals:
        return {**raw, "schema_version": SCHEMA_VERSION, "trips": []}
    entry = signals[ABSENT_QID]
    if not isinstance(entry, dict) or "cockpit" not in entry or entry.get("smarthome", "") is not None:
        raise ValueError(f"{FILENAME}: {ABSENT_QID!r} braucht 'cockpit' und einen leeren 'smarthome'.")
    absence = entry["cockpit"]
    trips = []
    if absence is not None:
        if not isinstance(absence, dict) or absence.get("value") is not True:
            raise ValueError(f"{FILENAME}: cockpit.value von {ABSENT_QID!r} muss true sein.")
        trips = [
            {**_CONVERTED_TRIP, "start": absence.get("set_at"), "end": absence.get("expires_at")}
        ]
    return {
        "schema_version": SCHEMA_VERSION,
        "signals": {qid: value for qid, value in signals.items() if qid != ABSENT_QID},
        "trips": trips,
    }


def validate_state(raw: Any) -> dict[str, Any]:
    """Checked copy of a state in the current version; ValueError names the first problem."""
    if not isinstance(raw, dict):
        raise ValueError(f"{FILENAME}: muss ein Objekt sein.")
    if raw.get("schema_version") == _VERSION_WITHOUT_TRIPS:
        raw = _with_trips(raw)
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"{FILENAME}: unbekannte schema_version {raw.get('schema_version')!r} "
            f"(erwartet {SCHEMA_VERSION})."
        )
    signals = raw.get("signals")
    if not isinstance(signals, dict):
        raise ValueError(f"{FILENAME}: 'signals' (Objekt) fehlt.")
    out: dict[str, Any] = {}
    for qid, entry in signals.items():
        kind = signal_kind(qid)
        if not isinstance(entry, dict) or "cockpit" not in entry or "smarthome" not in entry:
            raise ValueError(f"{FILENAME}: {qid!r} braucht 'cockpit' und 'smarthome'.")
        _validate_cockpit(qid, kind, entry["cockpit"])
        _validate_smarthome(qid, kind, entry["smarthome"])
        out[qid] = {
            "cockpit": None if entry["cockpit"] is None else dict(entry["cockpit"]),
            "smarthome": None if entry["smarthome"] is None else dict(entry["smarthome"]),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "signals": out,
        "trips": _validate_trips(raw.get("trips")),
    }


def load_state() -> dict[str, Any]:
    """Current state, empty without a file; a broken file raises ``ValueError`` or ``OSError``."""
    path = _path()
    if not os.path.isfile(path):
        return empty_state()
    with open(path, encoding="utf-8") as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{FILENAME}: kein gültiges JSON ({exc}).") from exc
    return validate_state(raw)


def save_state(state: dict[str, Any]) -> None:
    from runtime_store.migration.io_util import write_json_atomic

    write_json_atomic(Path(_path()), validate_state(state))


def reset_file() -> None:
    """Replace a broken file by an empty state (offered by the Cockpit after a load error)."""
    from runtime_store.migration.io_util import write_json_atomic

    write_json_atomic(Path(_path()), empty_state())


# --- Cockpit writes


def _copy(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "signals": {
            qid: {
                "cockpit": None if e["cockpit"] is None else dict(e["cockpit"]),
                "smarthome": None if e["smarthome"] is None else dict(e["smarthome"]),
            }
            for qid, e in state["signals"].items()
        },
        "trips": [dict(trip) for trip in state["trips"]],
    }


def set_cockpit(
    state: dict[str, Any], qid: str, value: Any, *, now: datetime, expires_at: datetime
) -> dict[str, Any]:
    """State with a new Cockpit write for ``qid`` (an exception until ``expires_at``)."""
    kind = signal_kind(qid)
    if now.tzinfo is None or expires_at.tzinfo is None:
        raise ValueError("Cockpit-Eingabe: Zeitpunkte brauchen eine Zeitzone.")
    if expires_at.timestamp() <= now.timestamp():
        raise ValueError("Cockpit-Eingabe: das Ende liegt nicht in der Zukunft.")
    stored = value.isoformat() if isinstance(value, datetime) else value
    _validate_value(kind, stored, what=f"Wert für {qid!r}")
    out = _copy(state)
    entry = out["signals"].setdefault(qid, {"cockpit": None, "smarthome": None})
    entry["cockpit"] = {
        "value": stored,
        "set_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
    }
    return out


def clear_cockpit(state: dict[str, Any], qid: str) -> dict[str, Any]:
    """State without the Cockpit entry of ``qid`` (back to the smarthome / standard value)."""
    signal_kind(qid)
    out = _copy(state)
    entry = out["signals"].get(qid)
    if entry is not None:
        entry["cockpit"] = None
    return out


def add_trip(
    state: dict[str, Any], label: str, *, start: datetime, end: datetime, now: datetime
) -> dict[str, Any]:
    """State with a new trip; ValueError when it lies in the past or overlaps another one."""
    if start.tzinfo is None or end.tzinfo is None or now.tzinfo is None:
        raise ValueError("Reise: Zeitpunkte brauchen eine Zeitzone.")
    if start.timestamp() < now.timestamp():
        raise ValueError("Die Abreise liegt in der Vergangenheit.")
    out = _copy(state)
    out["trips"].append(
        {
            "id": uuid.uuid4().hex[:8],
            "label": label,
            "start": start.isoformat(),
            "end": end.isoformat(),
        }
    )
    return validate_state(out)


def move_trip_end(
    state: dict[str, Any], trip_id: str, end: datetime, *, now: datetime
) -> dict[str, Any]:
    """State with a new return of the trip ``trip_id``."""
    if end.tzinfo is None:
        raise ValueError("Reise: Zeitpunkte brauchen eine Zeitzone.")
    if end.timestamp() <= now.timestamp():
        raise ValueError("Die Rückkehr liegt in der Vergangenheit.")
    out = _copy(state)
    for trip in out["trips"]:
        if trip["id"] == trip_id:
            trip["end"] = end.isoformat()
            return validate_state(out)
    raise ValueError("Diese Reise gibt es nicht mehr.")


def start_trip_now(state: dict[str, Any], trip_id: str, *, now: datetime) -> dict[str, Any]:
    """State in which the planned trip ``trip_id`` starts at ``now``."""
    if now.tzinfo is None:
        raise ValueError("Reise: Zeitpunkte brauchen eine Zeitzone.")
    out = _copy(state)
    for trip in out["trips"]:
        if trip["id"] == trip_id:
            if _trip_moments(trip)[0].timestamp() > now.timestamp():
                trip["start"] = now.isoformat()
            return validate_state(out)
    raise ValueError("Diese Reise gibt es nicht mehr.")


def remove_trip(state: dict[str, Any], trip_id: str) -> dict[str, Any]:
    """State without the trip ``trip_id``."""
    out = _copy(state)
    out["trips"] = [trip for trip in out["trips"] if trip["id"] != trip_id]
    return out


def trip_period(trip: dict[str, Any]) -> tuple[datetime, datetime]:
    """``(start, end)`` of a trip."""
    return _trip_moments(trip)


def active_trip(state: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """The trip that runs at ``now``, else ``None``."""
    for trip in state["trips"]:
        start, end = _trip_moments(trip)
        if start.timestamp() <= now.timestamp() < end.timestamp():
            return dict(trip)
    return None


def upcoming_trips(state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """The trips that start after ``now``, in order."""
    return [
        dict(trip) for trip in state["trips"] if _trip_moments(trip)[0].timestamp() > now.timestamp()
    ]


def drop_ended_trips(state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Remove the trips of ``state`` that are over, in place; returns them."""
    ended = [t for t in state["trips"] if _trip_moments(t)[1].timestamp() <= now.timestamp()]
    state["trips"] = [t for t in state["trips"] if t not in ended]
    return ended


def _has_started(trip: Any, now: datetime) -> bool:
    try:
        return _trip_moments(trip)[0].timestamp() <= now.timestamp()
    except (AttributeError, ValueError):
        return False


def without_planned_trips(content: bytes, now: datetime) -> tuple[bytes | None, int | None]:
    """File content without trips that have not started, and their number; ``(None, None)`` if unreadable."""
    try:
        raw = json.loads(content)
    except ValueError:
        return (None, None) if b"trips" in content else (content, 0)
    trips = raw.get("trips") if isinstance(raw, dict) else None
    if not trips:
        return content, 0
    listed = trips if isinstance(trips, list) else [trips]
    kept = [trip for trip in listed if _has_started(trip, now)]
    if len(kept) == len(listed):
        return content, 0
    text = json.dumps({**raw, "trips": kept}, indent=2, ensure_ascii=False)
    return text.encode("utf-8"), len(listed) - len(kept)


def merge_daemon_result(
    fresh: dict[str, Any], base: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """Copy of ``fresh`` with the daemon's change ``base`` to ``result``; a newer Cockpit write wins."""
    out = _copy(fresh)
    for qid, res in result["signals"].items():
        entry = out["signals"].setdefault(qid, {"cockpit": None, "smarthome": None})
        entry["smarthome"] = None if res["smarthome"] is None else dict(res["smarthome"])
        base_cockpit = (base["signals"].get(qid) or {}).get("cockpit")
        if entry["cockpit"] == base_cockpit:
            entry["cockpit"] = None if res["cockpit"] is None else dict(res["cockpit"])
    dropped = [trip for trip in base["trips"] if trip not in result["trips"]]
    out["trips"] = [trip for trip in out["trips"] if trip not in dropped]
    return out


# --- daemon overlay

_lock = threading.Lock()
_overlay: dict[str, Any] | None = None


def set_live_overlay(
    overrides: dict[str, Any] | None,
    *,
    absence_until: datetime | None = None,
) -> None:
    """Set this tick's Cockpit values (ID to ready-by datetime or SoC %); ``None`` removes the overlay."""
    global _overlay
    with _lock:
        _overlay = (
            None
            if overrides is None
            else {"overrides": dict(overrides), "absence_until": absence_until}
        )


def overlay_installed() -> bool:
    with _lock:
        return _overlay is not None


def cockpit_override(qid: str) -> Any | None:
    """The Cockpit value that wins for ``qid`` this tick, or ``None``."""
    with _lock:
        if _overlay is None:
            return None
        return _overlay["overrides"].get(qid)


def ev_override(consumer: dict, kind: str) -> Any | None:
    """Winning Cockpit value of an EV input of ``consumer`` this tick (daemon only), else None."""
    if str(consumer.get("type") or "") != "ev":
        return None
    with _lock:
        if _overlay is None:
            return None
    return cockpit_override(ev_qid(str(consumer.get("id") or ""), kind))


def overlay_absence_until() -> datetime | None:
    with _lock:
        return None if _overlay is None else _overlay["absence_until"]


def overlay_record() -> dict[str, Any] | None:
    """This tick's Cockpit values as JSON for the cycle recorder; ``None`` without an overlay."""
    with _lock:
        if _overlay is None:
            return None
        until = _overlay["absence_until"]
        return {
            "overrides": {
                qid: value.isoformat() if isinstance(value, datetime) else value
                for qid, value in _overlay["overrides"].items()
            },
            "absence_until": None if until is None else until.isoformat(),
        }


def _overlay_from_record(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    if not isinstance(record, dict) or set(record) != {"overrides", "absence_until"}:
        raise ValueError("start_state.cockpit_inputs: 'overrides' and 'absence_until' expected.")
    if not isinstance(record["overrides"], dict):
        raise ValueError("start_state.cockpit_inputs: 'overrides' must be an object.")
    overrides: dict[str, Any] = {}
    for qid, value in record["overrides"].items():
        kind = signal_kind(qid)
        what = f"start_state.cockpit_inputs {qid!r}"
        _validate_value(kind, value, what=what)
        overrides[qid] = parse_ts(value, what=what) if kind == KIND_READY_BY else value
    until = record["absence_until"]
    if until is not None:
        until = parse_ts(until, what="start_state.cockpit_inputs absence_until")
    return {"overrides": overrides, "absence_until": until}


@contextmanager
def recorded_overlay(record: dict[str, Any] | None) -> Iterator[None]:
    """Use the Cockpit values of ``overlay_record`` inside the block."""
    global _overlay
    recorded = _overlay_from_record(record)
    with _lock:
        previous, _overlay = _overlay, recorded
    try:
        yield
    finally:
        with _lock:
            _overlay = previous


def absence_until(state: dict[str, Any], now: datetime) -> datetime | None:
    """Return of the trip that runs at ``now``, else ``None``."""
    trip = active_trip(state, now)
    return None if trip is None else _trip_moments(trip)[1]


def absence_until_from_file(now: datetime) -> datetime | None:
    """Return date of an active Cockpit absence (daemon overlay, else file) or ``None``; broken file raises."""
    if overlay_installed():
        until = overlay_absence_until()
        return until if until is not None and now < until else None
    return absence_until(load_state(), now)
