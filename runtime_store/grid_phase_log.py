"""Device-detection push log of grid meter values: runtime/grid_phase_log/YYYY-MM-DD.jsonl (UTC date).

``v`` is in the sender's units (e.g. Loxone kW), not converted.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime

from ehal.grid_phase_fields import grid_phase_log_ids
from runtime_store.env_vars import is_device_detection_enabled
from runtime_store.persist_paths import runtime_path

logger = logging.getLogger(__name__)

LOG_DIRNAME = "grid_phase_log"

_LOG_IDS = grid_phase_log_ids()
_lock = threading.Lock()
_failure_logged = False


def log_dir() -> str:
    return runtime_path(LOG_DIRNAME)


def log_path_for(stamp: datetime) -> str:
    return os.path.join(log_dir(), f"{stamp.date().isoformat()}.jsonl")


def is_logged_id(ehal_id: str) -> bool:
    return ehal_id in _LOG_IDS


def record(ehal_id: str, value: float | None, raw: str, stamp: datetime) -> bool:
    """Append one grid meter push when the feature is on; True when a line was written."""
    global _failure_logged
    if ehal_id not in _LOG_IDS or not is_device_detection_enabled():
        return False
    row: dict[str, object] = {"ts": stamp.isoformat(timespec="milliseconds"), "id": ehal_id, "v": value}
    if value is None:
        row["raw"] = raw
    line = json.dumps(row, separators=(",", ":")) + "\n"
    try:
        with _lock:
            os.makedirs(log_dir(), exist_ok=True)
            with open(log_path_for(stamp), "a", encoding="utf-8", newline="\n") as handle:
                handle.write(line)
    except OSError:
        if not _failure_logged:
            _failure_logged = True
            logger.exception("grid_phase_log: cannot write %s", log_path_for(stamp))
        else:
            logger.warning("grid_phase_log: write failed for %s", ehal_id)
        return False
    return True
