"""Persisted device minimum SoC written by Earnie (``set_ess_min_soc``) and the daily write count."""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

FILENAME = "ess_min_soc_state.json"
_lock = threading.RLock()


def _path() -> str:
    return runtime_path(FILENAME)


def default_entry() -> dict[str, Any]:
    return {
        "last_written_pct": None,
        "last_written_at": None,
        "day": None,
        "writes": [],
        "hold_kwh": {},
        "reserve_states": {},
        "cap_warned": False,
    }


def load_min_soc_states() -> dict[str, dict[str, Any]]:
    """Battery id → state entry; ``{}`` when the file does not exist yet."""
    path = _path()
    if not os.path.isfile(path):
        return {}
    with _lock, open(path, encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: ess_min_soc_state muss ein Objekt sein.")
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(value, dict):
            raise ValueError(f"{path}: Eintrag {key!r} muss ein Objekt sein.")
        entry = default_entry()
        entry.update(value)
        out[str(key)] = entry
    return out


def load_min_soc_entry(battery_id: str) -> dict[str, Any]:
    return load_min_soc_states().get(str(battery_id), default_entry())


def save_min_soc_entry(battery_id: str, entry: dict[str, Any]) -> None:
    """Replace one battery's entry (atomic write of the whole file)."""
    from pathlib import Path

    from runtime_store.migration.io_util import write_json_atomic

    with _lock:
        states = load_min_soc_states()
        states[str(battery_id)] = dict(entry)
        write_json_atomic(Path(_path()), states)
