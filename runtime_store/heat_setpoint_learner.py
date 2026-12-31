"""Store setpoint of the controller per quarter hour (``heat_setpoint_learner.json``) and its forecast."""
from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ehal.heat_fields import OPERATING_MODES
from optimizer import heat_setpoint_profile as profile
from runtime_store.deferred_state import DeferredState
from runtime_store.file_metadata import stamp_payload, strip_metadata
from runtime_store.persist_paths_base import heat_setpoint_learner_state_file

logger = logging.getLogger(__name__)

_SCHEMA = 1
_HOT_WATER = next(mode for mode, name in OPERATING_MODES.items() if name == "hot_water")
_CYCLE_KEY = ("heat_setpoint_forecasts",)


@dataclass(frozen=True)
class SetpointSample:
    """One reading at the aware local ``read_at``; ``None`` = no value."""

    read_at: datetime
    setpoint_c: float | None
    tolerance_c: float | None
    operating_mode: float | None
    absent: bool | None


def _empty_state() -> dict[str, Any]:
    return {"by_consumer": {}}


def _read_state(path: str) -> dict[str, Any]:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return _empty_state()
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        logger.warning("heat_setpoint_learner: state unreadable (%s) - starting over.", exc)
        return _empty_state()
    if not isinstance(raw, dict) or not isinstance(raw.get("by_consumer"), dict):
        logger.warning("heat_setpoint_learner: state without by_consumer - starting over.")
        return _empty_state()
    return strip_metadata(raw)


def _write_state(path: str, state: dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(stamp_payload(state, schema_version=_SCHEMA), handle, separators=(",", ":"))
    os.replace(tmp, path)


_STATE = DeferredState(read=_read_state, write=_write_state)


def load_state(state_path: str | None = None) -> dict[str, Any]:
    return _STATE.load(state_path or heat_setpoint_learner_state_file())


def _new_day() -> dict[str, Any]:
    return {"setpoint_c": [None] * profile.SLOTS_PER_DAY, "tolerance_c": None, "absent": False}


def _known_setpoint_c(consumer_id: str, sample: SetpointSample) -> float | None:
    if sample.tolerance_c is not None and sample.tolerance_c < 0.0:
        raise ValueError(
            f"heat_setpoint_learner: '{consumer_id}' tolerance {sample.tolerance_c} K is negative."
        )
    readings = (sample.setpoint_c, sample.tolerance_c, sample.operating_mode)
    if sample.absent is None or any(v is None or not math.isfinite(v) for v in readings):
        return None
    if int(sample.operating_mode) == _HOT_WATER:
        return None
    return float(sample.setpoint_c)


def _book(days: dict[str, Any], consumer_id: str, sample: SetpointSample) -> None:
    setpoint = _known_setpoint_c(consumer_id, sample)
    slot = profile.slot_index(sample.read_at)
    day = days.setdefault(sample.read_at.date().isoformat(), _new_day())
    if sample.absent:
        day["absent"] = True
    if setpoint is not None and slot is not None and day["setpoint_c"][slot] is None:
        day["setpoint_c"][slot] = setpoint
        day["tolerance_c"] = float(sample.tolerance_c)


def _log_status(consumer_id: str, before: str | None, forecast: dict[str, Any]) -> None:
    status = forecast["status"]
    if status == before:
        return
    check = forecast["check"]
    level = logging.WARNING if status == profile.STATUS_NOT_BETTER else logging.INFO
    logger.log(
        level,
        "heat_setpoint_learner: %s %s -> %s (%d of %d slots wrong, %.1f with the present setpoint held)",
        consumer_id,
        before,
        status,
        check["wrong"],
        check["slots"],
        check["hold_wrong"],
    )


def observe(
    consumer_id: str,
    sample: SetpointSample,
    now: datetime,
    class_of: Callable[[date], str],
    *,
    state_path: str | None = None,
) -> dict[str, Any]:
    """Book one reading; returns the forecast for the aware local ``now``."""
    path = state_path or heat_setpoint_learner_state_file()
    stored = load_state(path)
    state = load_state(path)
    entry = state["by_consumer"].setdefault(consumer_id, {"days": {}, "status": None})
    _book(entry["days"], consumer_id, sample)
    oldest = (now.date() - timedelta(days=profile.KEEP_DAYS)).isoformat()
    entry["days"] = {key: day for key, day in entry["days"].items() if key >= oldest}
    forecast = profile.build_forecast(entry["days"], now, class_of, absent=bool(sample.absent))
    _log_status(consumer_id, entry["status"], forecast)
    entry["status"] = forecast["status"]
    if state != stored:
        _STATE.save(path, state, now=True)
    return forecast


def publish_cycle_forecasts(forecasts: dict[str, dict[str, Any]]) -> None:
    """Set the forecasts by consumer id for the running cycle or replay."""
    from optimizer.live_cycle_scope import cycle_memo

    if not isinstance(forecasts, dict):
        raise TypeError("heat setpoint forecasts must be a dict by consumer id")
    if cycle_memo(_CYCLE_KEY, lambda: forecasts) is not forecasts:
        raise RuntimeError("heat setpoint forecasts are already set in this cycle")


def cycle_forecasts() -> dict[str, dict[str, Any]]:
    """Forecasts by consumer id of the running cycle or replay; empty when none were set."""
    from optimizer.live_cycle_scope import cycle_memo

    return cycle_memo(_CYCLE_KEY, dict)
