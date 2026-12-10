"""Persist the device minimum SoC Earnie wrote (``set_ess_min_soc``) and the daily write count.

The value sits in the inverter's flash, so every write counts against a daily cap; this file
keeps the last written value, the writes of the current local day and the per-reserve hold
latch of the release sequence (``optimizer.ess_min_soc``). Runtime state, not a pack file.

Layout (per battery id)::

    {
      "last_written_pct": 12.4,          # None before the first successful write
      "last_written_at": "2026-11-29T10:15:00+00:00",
      "day": "2026-11-29",               # local plant date of ``writes``
      "writes": [{"at": "...", "pct": 8.4, "reason": "...", "success": true}],
      "hold_kwh": {"<powerstation id>": 0.3},
      "reserve_states": {"<powerstation id>": "standby"},
      "cap_warned": false
    }
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

FILENAME = "ess_min_soc_state.json"
# The signal thread reads the held min SoC (idle-drain learner) while the cycle saves it. On
# Windows ``os.replace`` fails while another handle has the file open: no read during a save.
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
