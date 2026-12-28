"""Ledger of the EHAL setpoints published in status.json or on the MQTT broker."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

PUBLISH_FILENAME = "ehal_published.json"
_GENERATION_KEY = "_generation"
READ_ATTEMPTS = 5
# [s]
READ_RETRY_S = 0.02

_lock = threading.Lock()
_published: dict[str, dict[str, Any]] = {}
_loaded = False
_disk_mtime_ns: int | None = None
_generation = 0


@dataclass(frozen=True)
class PublishRecord:
    """One published setpoint for status.json / write-trace."""

    qualified_id: str
    value: float
    published_at: str  # UTC ISO
    published: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "qualified_id": self.qualified_id,
            "value": self.value,
            "published_at": self.published_at,
            "published": self.published,
        }


def _active_backend() -> str:
    import config

    return str(config.get("EHAL_BACKEND") or "").strip().lower() or "loxone"


def _of_backend(entry: dict[str, Any], backend: str) -> bool:
    owner = entry.get("backend")
    return backend != "mqtt" if owner is None else owner == backend


def _saved_backend() -> str | None:
    from runtime_store.ehal_setup import saved_ehal_backend

    return saved_ehal_backend()


def _own_entries_unlocked(backend: str | None = None) -> dict[str, dict[str, Any]]:
    backend = backend or _active_backend()
    return {qid: entry for qid, entry in _published.items() if _of_backend(entry, backend)}


def _publish_path() -> str:
    return runtime_path(PUBLISH_FILENAME)


def _ensure_parent(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _read_ledger_file(path: str) -> Any:
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            if attempt == READ_ATTEMPTS:
                logger.warning("%s nicht lesbar: %s", PUBLISH_FILENAME, exc)
            else:
                time.sleep(READ_RETRY_S)
    return None


def _load_from_disk() -> tuple[int, dict[str, dict[str, Any]]] | None:
    path = _publish_path()
    if not os.path.isfile(path):
        return None
    data = _read_ledger_file(path)
    if not isinstance(data, dict):
        return None
    generation = data.get(_GENERATION_KEY)
    out: dict[str, dict[str, Any]] = {}
    for key, raw in data.items():
        qid = str(key or "").strip()
        if not qid or not isinstance(raw, dict):
            continue
        try:
            value = float(raw.get("value"))
        except (TypeError, ValueError):
            continue
        published_at = str(raw.get("published_at") or "").strip()
        out[qid] = {"value": value, "published_at": published_at}
        if raw.get("backend"):
            out[qid]["backend"] = str(raw["backend"])
    return (generation if isinstance(generation, int) else 0), out


def _sync_from_disk_unlocked() -> bool:
    global _disk_mtime_ns, _generation
    path = _publish_path()
    try:
        mtime_ns = os.stat(path).st_mtime_ns
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if mtime_ns == _disk_mtime_ns:
        return True
    stored = _load_from_disk()
    if stored is None:
        return False
    generation, entries = stored
    if generation != _generation:
        _published.clear()
        _generation = generation
    for qid, entry in entries.items():
        current = _published.get(qid)
        if current is None or entry["published_at"] > str(current.get("published_at") or ""):
            _published[qid] = entry
    _disk_mtime_ns = mtime_ns
    return True


def _is_corrupt(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as handle:
            return not isinstance(json.load(handle), dict)
    except OSError:
        return False
    except ValueError:
        return True


def open_ledger() -> bool:
    """Load the ledger file, replace a corrupt one; False when it cannot be read now."""
    global _generation
    with _lock:
        if _sync_from_disk_unlocked():
            return True
        if not _is_corrupt(_publish_path()):
            return False
        logger.warning("%s ist beschädigt und wird neu angelegt.", PUBLISH_FILENAME)
        _generation += 1
        _persist_unlocked()
        return _sync_from_disk_unlocked()


def _ensure_loaded() -> None:
    global _loaded
    with _lock:
        _sync_from_disk_unlocked()
        _loaded = True


def _persist_unlocked() -> None:
    global _disk_mtime_ns
    path = _publish_path()
    _ensure_parent(path)
    tmp = f"{path}.tmp"
    payload: dict[str, Any] = {_GENERATION_KEY: _generation} if _generation else {}
    payload |= {
        qid: {
            "value": entry["value"],
            "published_at": entry.get("published_at") or "",
            **({"backend": entry["backend"]} if entry.get("backend") else {}),
        }
        for qid, entry in _published.items()
    }
    raw = json.dumps(payload, indent=2, ensure_ascii=False)
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    except OSError as exc:
        logger.debug("ehal publish persist failed: %s", exc)
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(raw)
        except OSError as exc2:
            logger.warning("ehal publish persist failed: %s", exc2)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        try:
            _disk_mtime_ns = os.stat(path).st_mtime_ns
        except OSError:
            _disk_mtime_ns = None


def write_field(qualified_id: str, value: float) -> PublishRecord:
    """Publish a setpoint into the ledger; ``published`` False for an empty id."""
    qid = str(qualified_id or "").strip()
    published_at = datetime.now(timezone.utc).isoformat()
    if not qid:
        return PublishRecord(
            qualified_id="",
            value=float(value),
            published_at=published_at,
            published=False,
        )
    entry = {
        "value": float(value),
        "published_at": published_at,
        "backend": _active_backend(),
    }
    with _lock:
        _sync_from_disk_unlocked()
        _drop_foreign_unlocked()
        _published[qid] = entry
        _persist_unlocked()
    return PublishRecord(
        qualified_id=qid,
        value=float(value),
        published_at=published_at,
        published=True,
    )


def _remove_unlocked(qids: list[str]) -> bool:
    global _generation
    for qid in qids:
        del _published[qid]
    if qids:
        _generation += 1
    return bool(qids)


def _drop_foreign_unlocked() -> bool:
    own = _own_entries_unlocked()
    foreign = [qid for qid in _published if qid not in own]
    if foreign:
        saved = _saved_backend()
        if saved is None:
            return False
        foreign = [qid for qid in foreign if _published[qid].get("backend") != saved]
    if foreign:
        logger.warning(
            "Backend gewechselt: %s Sollwerte des vorherigen Backends verworfen.", len(foreign)
        )
    return _remove_unlocked(foreign)


def drop_setpoints_of_other_backends() -> None:
    """Remove every setpoint that belongs neither to the active backend nor to the one in ``config.json``."""
    with _lock:
        _sync_from_disk_unlocked()
        if _drop_foreign_unlocked():
            _persist_unlocked()


def drop_setpoints_of(backend: str) -> None:
    """Remove every setpoint that was published with ``backend``."""
    with _lock:
        _sync_from_disk_unlocked()
        if _remove_unlocked([q for q, e in _published.items() if e.get("backend") == backend]):
            _persist_unlocked()


def adopt_unmarked_setpoints() -> None:
    """Assign setpoints of an older version, which name no backend, to the active one (not to MQTT)."""
    global _generation
    backend = _active_backend()
    with _lock:
        _sync_from_disk_unlocked()
        unmarked = [entry for entry in _published.values() if not entry.get("backend")]
        if backend == "mqtt" or not unmarked:
            return
        for entry in unmarked:
            entry["backend"] = backend
        _generation += 1
        _persist_unlocked()


def remove_published(qualified_id: str) -> None:
    """Take a setpoint out of the ledger; it is no longer served or sent."""
    with _lock:
        _sync_from_disk_unlocked()
        qid = str(qualified_id or "").strip()
        if qid in _published and _remove_unlocked([qid]):
            _persist_unlocked()


def load_published() -> dict[str, float]:
    """Qualified ID → last published value."""
    _ensure_loaded()
    with _lock:
        return {qid: float(entry["value"]) for qid, entry in _own_entries_unlocked().items()}


def load_published_records(backend: str | None = None) -> dict[str, dict[str, Any]]:
    """Qualified ID → ``{value, published_at}`` copy, of ``backend`` or else of the active one."""
    _ensure_loaded()
    with _lock:
        return {
            qid: {
                "value": float(entry["value"]),
                "published_at": str(entry.get("published_at") or ""),
            }
            for qid, entry in _own_entries_unlocked(backend).items()
        }


def published_fetched_at() -> str | None:
    """Time of the last hub fetch of ``status.json`` (MQTT: last confirmation of the broker), or None."""
    if _active_backend() == "mqtt":
        from integrations.mqtt_setpoints import last_confirmed_at

        return last_confirmed_at()
    from runtime_store.loxone_callback_status import load_loxone_callback_status

    status = load_loxone_callback_status()
    if not status:
        return None
    return status.get("status_json_ts") or None


def setpoint_delivered(qualified_id: str) -> bool:
    """True when the hub polled ``status.json`` once; MQTT: when the broker confirmed this setpoint."""
    if _active_backend() == "mqtt":
        from integrations.mqtt_setpoints import is_confirmed

        record = load_published_records().get(qualified_id)
        return record is not None and is_confirmed(qualified_id, record["published_at"])
    return bool(published_fetched_at())


def fetched_since_published(qualified_id: str, published_at: str) -> bool:
    """True when the hub has fetched this setpoint, MQTT: when the broker has confirmed it."""
    if _active_backend() == "mqtt":
        from integrations.mqtt_setpoints import is_confirmed

        return is_confirmed(qualified_id, published_at)
    return (published_fetched_at() or "") > published_at


def clear_published_for_tests() -> None:
    """Test helper: empty in-memory ledger and drop the persist file."""
    global _loaded, _disk_mtime_ns, _generation
    with _lock:
        _published.clear()
        _generation = 0
        _loaded = True
        _disk_mtime_ns = None
        path = _publish_path()
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
