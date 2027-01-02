"""Learned idle drain of the house battery from its SoC reading (suggestion only)."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any

from runtime_store.deferred_state import DeferredState
from runtime_store.file_metadata import stamp_payload, strip_metadata
from runtime_store.persist_paths_base import idle_drain_learner_state_file

logger = logging.getLogger(__name__)

_SCHEMA = 2
MAX_SAMPLE_GAP_SEC = 10 * 60
SETTLE_SEC = 5 * 60
MAX_STEP_PCT = 1.0
MAX_DAYS = 28
MIN_HOLD_HOURS = 24.0
_EPS = 1e-9


def _state_path() -> str:
    return idle_drain_learner_state_file()


def _empty_state() -> dict[str, Any]:
    return {"battery_id": None, "capacity_kwh": None, "last": None, "days": []}


def _read_state(path: str) -> dict[str, Any]:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return _empty_state()
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("idle_drain_learner: state unreadable (%s) - starting over.", exc)
        return _empty_state()
    if not isinstance(raw, dict):
        logger.warning("idle_drain_learner: state is not an object - starting over.")
        return _empty_state()
    if "episodes" in raw:
        logger.info("idle_drain_learner: state of the former method - starting over.")
        return _empty_state()
    return {**_empty_state(), **strip_metadata(raw)}


def _write_state(path: str, state: dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(stamp_payload(state, schema_version=_SCHEMA), handle, indent=2)
    os.replace(tmp, path)


_STATE = DeferredState(read=_read_state, write=_write_state)


def load_state(state_path: str | None = None) -> dict[str, Any]:
    return _STATE.load(state_path or _state_path())


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def observe_sample(
    sample: dict[str, Any],
    *,
    battery_id: str,
    capacity_kwh: float,
    hold_power_kw: float,
    floor_soc_pct: float,
    state_path: str | None = None,
) -> bool:
    """Feed one sample (``ts``, ``soc_percent``, ``battery_kw`` [kW]); True when it counted as hold time."""
    _check_limits(capacity_kwh, hold_power_kw)
    ts = _parse_ts(sample.get("ts"))
    if ts is None:
        raise ValueError(f"idle_drain_learner: sample without valid ts: {sample!r}")
    if sample.get("soc_percent") is None:
        return False
    soc = float(sample["soc_percent"])
    idle = abs(float(sample.get("battery_kw") or 0.0)) <= hold_power_kw + _EPS
    path = state_path or _state_path()
    state = _state_for_battery(load_state(path), battery_id, capacity_kwh)
    last = state["last"]
    last_ts = _parse_ts(last.get("ts")) if isinstance(last, dict) else None
    if last_ts is not None and ts == last_ts:
        return False
    joined = last_ts is not None and 0.0 < (ts - last_ts).total_seconds() <= MAX_SAMPLE_GAP_SEC
    idle_since = _parse_ts(last.get("idle_since")) if joined else None
    counted = (
        idle
        and idle_since is not None
        and (last_ts - idle_since).total_seconds() >= SETTLE_SEC
        and float(last["soc"]) - MAX_STEP_PCT > float(floor_soc_pct) + _EPS
    )
    if counted:
        _count_hold(state, last_ts, ts, float(last["soc"]) - soc)
    since = (idle_since or ts).isoformat(timespec="seconds") if idle else None
    state["last"] = {"ts": ts.isoformat(timespec="seconds"), "soc": soc, "idle_since": since}
    _STATE.save(path, state, now=False)
    return counted


def _check_limits(capacity_kwh: float, hold_power_kw: float) -> None:
    if capacity_kwh <= 0.0:
        raise ValueError(f"idle_drain_learner: capacity_kwh must be > 0 (got {capacity_kwh!r}).")
    if hold_power_kw < 0.0:
        raise ValueError(f"idle_drain_learner: hold_power_kw must be >= 0 (got {hold_power_kw!r}).")


def _state_for_battery(state: dict[str, Any], battery_id: str, capacity_kwh: float) -> dict[str, Any]:
    if state.get("battery_id") != battery_id or state.get("capacity_kwh") != float(capacity_kwh):
        state = _empty_state()
        state["battery_id"] = battery_id
        state["capacity_kwh"] = float(capacity_kwh)
    state.pop("unsupported", None)
    return state


def _count_hold(state: dict[str, Any], start: datetime, end: datetime, drop_pct: float) -> None:
    day = end.date().isoformat()
    days = state["days"]
    if not days or days[-1]["date"] != day:
        days.append({"date": day, "hours": 0.0, "drop_pct": 0.0, "steps": 0, "falls": 0})
        del days[:-MAX_DAYS]
    entry = days[-1]
    if abs(drop_pct) > MAX_STEP_PCT + _EPS:
        entry["falls"] += drop_pct > 0.0
        return
    entry["steps"] += abs(drop_pct) > _EPS
    entry["hours"] += (end - start).total_seconds() / 3600.0
    entry["drop_pct"] = round(entry["drop_pct"] + drop_pct, 3)


def mark_unsupported(reason: str, *, state_path: str | None = None) -> None:
    """Record why nothing is learned (e.g. several house batteries); ends the running hold."""
    path = state_path or _state_path()
    state = load_state(path)
    if state.get("unsupported") == reason and state.get("last") is None:
        return
    state["unsupported"] = reason
    state["last"] = None
    _STATE.save(path, state, now=True)
    logger.info("idle_drain_learner: not learning - %s", reason)


def learned_idle_drain(state_path: str | None = None) -> dict[str, Any]:
    """Summary dict; ``drain_kw`` [kW] over the hold time of the kept days, ``None`` without a usable value."""
    state = load_state(state_path)
    days = [d for d in state["days"] if d["hours"] > 0.0]
    hours = sum(float(d["hours"]) for d in days)
    drop_pct = sum(float(d["drop_pct"]) for d in days)
    coarse = sum(d["falls"] for d in state["days"]) > sum(d["steps"] for d in state["days"])
    drain = None
    if hours >= MIN_HOLD_HOURS and not coarse:
        drain = round(max(0.0, float(state["capacity_kwh"]) * drop_pct / 100.0 / hours), 4)
    return {
        "battery_id": state.get("battery_id"),
        "capacity_kwh": state.get("capacity_kwh"),
        "drain_kw": drain,
        "hold_hours": round(hours, 2),
        "days": len(days),
        "coarse_reading": coarse,
        "unsupported": state.get("unsupported"),
    }


def observe_latest_live_sample(
    battery_params_list: list[dict],
    *,
    device_min_soc_pct: float | None,
    state_path: str | None = None,
    sampler_state_path: str | None = None,
) -> bool:
    """Daemon hook: feed the newest sampler sample of the single house battery; True when it counted."""
    from optimizer.sim_horizon_chart_soc import house_balance_batteries
    from runtime_store import power_interval_sampler

    house = [
        b
        for b in house_balance_batteries(list(battery_params_list))
        if float(b.get("battery_capacity_kwh") or 0.0) > 0.0
    ]
    if len(house) != 1:
        mark_unsupported(
            f"{len(house)} house batteries with capacity (learner needs exactly one)",
            state_path=state_path,
        )
        return False
    battery = house[0]
    sample = power_interval_sampler.latest_sample(state_path=sampler_state_path)
    if sample is None:
        return False
    max_power = max(
        float(battery.get("max_charge_power_kw") or 0.0),
        float(battery.get("max_discharge_power_kw") or 0.0),
        float(battery.get("max_power_kw") or 0.0),
    )
    if "threshold_power" not in battery:
        raise ValueError(
            f"idle_drain_learner: battery '{battery.get('id')}' without threshold_power."
        )
    return observe_sample(
        sample,
        battery_id=str(battery.get("id") or "primary"),
        capacity_kwh=float(battery["battery_capacity_kwh"]),
        hold_power_kw=float(battery["threshold_power"]) * max_power,
        floor_soc_pct=max(
            float(battery["min_soc"]),
            float(device_min_soc_pct) if device_min_soc_pct is not None else 0.0,
        ),
        state_path=state_path,
    )
