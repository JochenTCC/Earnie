"""Persist single_use powerstation reserve state (2.7.g / 2.7.p)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from runtime_store.persist_paths import runtime_path
from runtime_store.single_instance import acquire_file_lock, release_file_lock

logger = logging.getLogger(__name__)

FILENAME = "powerstation_reserves.json"

STATE_EMPTY = "empty"
STATE_CHARGING = "charging"
STATE_STANDBY = "standby"
STATE_DISCHARGING = "discharging"

_VALID_STATES = frozenset(
    {STATE_EMPTY, STATE_CHARGING, STATE_STANDBY, STATE_DISCHARGING}
)

# An appliance run ends only after this long without a run signal. Washing machines, dryers
# and dishwashers run in intervals (soak, heat, dry); a pause must not split one program into
# several runs (decision 2026-11-30, maintainer: at least 90 min; learned per appliance later).
RESERVE_RUN_GAP_MIN = 90.0

# Power alone releases a reserve only when a second reading above the threshold comes at least
# ``POWER_TRIGGER_CONFIRM_MIN`` after the first, within ``POWER_TRIGGER_WINDOW_MIN``. Some
# appliances show single power readings while off (production 2026-11-30: a dishwasher with
# 0.09 kW about once a day). Decision 2026-11-30, maintainer: 10 min. The window spans two
# quarter-hour cycles, so a reserve seen only by the cycle (no energy, no 30 s wait loop)
# confirms although one reading falls into a quiet pump phase.
POWER_TRIGGER_CONFIRM_MIN = 10.0
POWER_TRIGGER_WINDOW_MIN = 35.0


# Every change of the file (load, change, save) runs under this lock: daemon and UI are two
# processes, and both have several threads. It is held for milliseconds.
_LOCK_TIMEOUT_SEC = 10.0
_LOCK_POLL_SEC = 0.02
_update_mutex = threading.RLock()
_lock_depth = 0  # guarded by _update_mutex


def _path() -> str:
    return runtime_path(FILENAME)


def _ensure_parent(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(raw: object) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _wait_for_file_lock(handle, path: str) -> bool:
    """True with the lock held; False when the file system has no locks (logged)."""
    deadline = time.monotonic() + _LOCK_TIMEOUT_SEC
    while True:
        try:
            acquire_file_lock(handle)
            return True
        except (BlockingIOError, PermissionError):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"powerstation_reserves: Sperre {path} nicht innerhalb von "
                    f"{_LOCK_TIMEOUT_SEC:g} s erhalten"
                ) from None
            time.sleep(_LOCK_POLL_SEC)
        except OSError as exc:
            # E.g. a network share without lock support (as in ``config_write``): the
            # reserves keep working, only two writers at the same moment are not kept apart.
            logger.warning("powerstation_reserves: Dateisperre nicht möglich: %s", exc)
            return False


@contextmanager
def reserve_update_lock() -> Iterator[None]:
    """Hold the reserve file for one load-change-save, against threads and processes.

    May be nested in the same thread; also usable as a decorator (``@reserve_update_lock()``).
    Raises ``TimeoutError`` when another process keeps the lock.
    """
    global _lock_depth
    with _update_mutex:
        if _lock_depth:
            _lock_depth += 1
            try:
                yield
            finally:
                _lock_depth -= 1
            return
        path = f"{_path()}.lock"
        _ensure_parent(path)
        with open(path, "a+", encoding="utf-8") as handle:
            locked = _wait_for_file_lock(handle, path)
            _lock_depth = 1
            try:
                yield
            finally:
                _lock_depth = 0
                if locked:
                    release_file_lock(handle)


def _set_aside(path: str, exc: ValueError) -> None:
    """Rename a damaged state file: the reserves start empty instead of stopping every cycle."""
    broken = f"{path}.broken-{datetime.now():%Y%m%d-%H%M%S}"
    try:
        os.replace(path, broken)
    except FileNotFoundError:
        return  # the other process (daemon or UI) was faster
    logger.warning(
        "powerstation_reserves: Datei beschädigt (%s), verschoben nach %s. Alle Reserven "
        "beginnen neu mit dem Zustand leer.",
        exc,
        broken,
    )


def load_reserve_states() -> dict[str, dict[str, Any]]:
    path = _path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except ValueError as exc:
        _set_aside(path, exc)
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: powerstation_reserves muss ein Objekt sein.")
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(value, dict):
            continue
        out[str(key)] = dict(value)
    return out


def _atomic_replace_unavailable(exc: OSError) -> bool:
    """True when tmp→dest replace cannot complete (Windows lock / SMB / UNC)."""
    if getattr(exc, "errno", None) in (13, 16):
        return True
    return getattr(exc, "winerror", None) == 5


def _write_json_direct(path: str, data: dict[str, dict[str, Any]]) -> None:
    _ensure_parent(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())


@reserve_update_lock()
def save_reserve_states(states: dict[str, dict[str, Any]]) -> None:
    """Atomically write reserve state; fall back to direct write on WinError 5 / SMB."""
    path = _path()
    tmp = f"{path}.tmp"
    try:
        _write_json_direct(tmp, states)
        os.replace(tmp, path)
    except OSError as exc:
        if not _atomic_replace_unavailable(exc):
            raise
        logger.warning(
            "powerstation_reserves: atomic replace to %s failed (%s), writing directly",
            path,
            exc,
        )
        _write_json_direct(path, states)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def default_state(target_kwh: float) -> dict[str, Any]:
    return {
        "state": STATE_EMPTY,
        "stored_kwh": 0.0,
        "target_kwh": float(target_kwh),
        "trigger_active": False,
        "refill_opened_at": None,
    }


def ensure_refill_opened(entry: dict[str, Any], *, now: datetime | None = None) -> None:
    """Stamp refill clock when entering empty/charging without an open deadline."""
    state = str(entry.get("state") or STATE_EMPTY)
    if state not in (STATE_EMPTY, STATE_CHARGING):
        return
    if _parse_iso(entry.get("refill_opened_at")) is not None:
        return
    stamp = now or _utc_now()
    entry["refill_opened_at"] = stamp.astimezone(timezone.utc).isoformat()


def clear_refill_opened(entry: dict[str, Any]) -> None:
    entry["refill_opened_at"] = None


def stamp_run_signal(entry: dict[str, Any], *, now: datetime | None = None) -> None:
    """Remember when the appliance of a released reserve last showed a run signal."""
    stamp = now or _utc_now()
    entry["run_signal_at"] = stamp.astimezone(timezone.utc).isoformat()


def run_continues(entry: dict[str, Any], *, now: datetime | None = None) -> bool:
    """The appliance run of a released reserve still counts as running.

    True until ``RESERVE_RUN_GAP_MIN`` after the last run signal; an entry without a stamp
    counts as ended (``advance_reserve_after_slot`` stamps a released one first).
    """
    last = _parse_iso(entry.get("run_signal_at"))
    if last is None:
        return False
    moment = now or _utc_now()
    return moment - last < timedelta(minutes=RESERVE_RUN_GAP_MIN)


def set_fill_basis(entry: dict[str, Any], *, price: float, at: datetime) -> None:
    """Fill basis of the stored reserve (Reserve P2): import price and time it was bought.

    Energy already in the battery at a plan start counts as filled at this price, so a re-plan
    inside an expensive phase keeps the floor (the matrix has no past prices).
    """
    if at.tzinfo is None:
        raise ValueError(f"set_fill_basis: timestamp without time zone ({at!r}).")
    entry["fill_basis_price"] = float(price)
    entry["fill_basis_at"] = at.astimezone(timezone.utc).isoformat()


def clear_fill_basis(entry: dict[str, Any]) -> None:
    entry["fill_basis_price"] = None
    entry["fill_basis_at"] = None


def get_or_init_state(
    states: dict[str, dict[str, Any]],
    powerstation_id: str,
    *,
    target_kwh: float,
    update_target: bool = True,
) -> dict[str, Any]:
    """Return reserve entry, creating it when missing.

    ``update_target=True`` (default) refreshes ``target_kwh`` from the caller —
    used by ``collect_active_reserves`` / learning. Slot advance and trigger
    latch must pass ``update_target=False`` so a placeholder ``0.0`` cannot wipe
    a filled carve-out target (prod: virtual_gs stayed empty after MILP charge).
    """
    entry = states.get(powerstation_id)
    if entry is None:
        entry = default_state(target_kwh)
        states[powerstation_id] = entry
        ensure_refill_opened(entry)
        return entry
    if update_target:
        entry["target_kwh"] = float(target_kwh)
    state = str(entry.get("state") or STATE_EMPTY)
    if state not in _VALID_STATES:
        entry["state"] = STATE_EMPTY
    entry["stored_kwh"] = max(0.0, float(entry.get("stored_kwh") or 0.0))
    entry["trigger_active"] = bool(entry.get("trigger_active"))
    if "refill_opened_at" not in entry:
        entry["refill_opened_at"] = None
    ensure_refill_opened(entry)
    return entry


@reserve_update_lock()
def set_trigger(
    powerstation_id: str, *, active: bool, now: datetime | None = None
) -> dict[str, Any]:
    """Manual / live release latch.

    ``active=True`` moves to discharging (floor released) and stamps the run signal
    (``run_continues``).
    ``active=False`` is an explicit UI reset: wipe storage and reopen refill
    (auto inactive must **not** call this — leftover drain stays in discharging).
    """
    states = load_reserve_states()
    entry = get_or_init_state(
        states, powerstation_id, target_kwh=0.0, update_target=False
    )
    entry["trigger_active"] = bool(active)
    if active:
        stamp_run_signal(entry, now=now)
        entry["power_seen_at"] = None
    if active and entry["state"] in (STATE_STANDBY, STATE_CHARGING, STATE_EMPTY):
        entry["state"] = STATE_DISCHARGING
        clear_refill_opened(entry)
        clear_fill_basis(entry)
    elif not active and entry["state"] == STATE_DISCHARGING:
        entry["state"] = STATE_EMPTY
        entry["stored_kwh"] = 0.0
        entry["refill_opened_at"] = None
        entry["run_signal_at"] = None
        entry["power_seen_at"] = None
        clear_fill_basis(entry)
        ensure_refill_opened(entry)
    save_reserve_states(states)
    return entry


@reserve_update_lock()
def suspend_reserve(powerstation_id: str) -> bool:
    """Empty a virtual reserve while the absent mode is effective.

    Without its floor the house may use the energy, so a kept ``stored_kwh`` would claim a
    reserve that is no longer in the battery. The reserve is booked empty (no release latch,
    no run, no fill basis); after the absence it is refilled like any empty reserve. True
    when the stored state changed (and was written).
    """
    states = load_reserve_states()
    entry = states.get(powerstation_id)
    if entry is None:
        return False
    suspended = {
        "state": STATE_EMPTY,
        "stored_kwh": 0.0,
        "trigger_active": False,
        # ``refill_opened_at`` stays: every load stamps it for an empty reserve
        # (``ensure_refill_opened``), clearing it here would rewrite the file each cycle.
        "run_signal_at": None,
        "power_seen_at": None,
        "fill_basis_price": None,
        "fill_basis_at": None,
    }
    if all(entry.get(key) == value for key, value in suspended.items()):
        return False
    entry.update(suspended)
    save_reserve_states(states)
    return True


@reserve_update_lock()
def confirm_power_signal(powerstation_id: str, *, now: datetime | None = None) -> bool:
    """A power reading above the threshold; True once it is confirmed (``POWER_TRIGGER_*``).

    The first reading stamps ``power_seen_at``; a reading ``POWER_TRIGGER_CONFIRM_MIN`` later
    (and within ``POWER_TRIGGER_WINDOW_MIN``) confirms. A stamp older than the window starts
    over, so a single reading never releases.
    """
    states = load_reserve_states()
    entry = states.get(powerstation_id)
    if entry is None:
        return False
    moment = now or _utc_now()
    first = _parse_iso(entry.get("power_seen_at"))
    if first is not None:
        age = moment - first
        confirm = timedelta(minutes=POWER_TRIGGER_CONFIRM_MIN)
        if confirm <= age <= timedelta(minutes=POWER_TRIGGER_WINDOW_MIN):
            entry["power_seen_at"] = None
            save_reserve_states(states)
            return True
        if age < confirm:
            return False
    entry["power_seen_at"] = moment.astimezone(timezone.utc).isoformat()
    save_reserve_states(states)
    return False


# The wait loop polls every 30 s; a stamp this fresh is not written again.
_RUN_SIGNAL_RESTAMP_S = 60.0


@reserve_update_lock()
def note_run_signal(powerstation_id: str, *, now: datetime | None = None) -> bool:
    """Stamp a run signal of a released reserve whose run continues (wait loop).

    False when the reserve is not released, or its run is over (gap passed, the slot advance
    has not booked it empty yet): a signal then belongs to a new run, which the cycle starts.
    A stamp younger than ``_RUN_SIGNAL_RESTAMP_S`` is kept without writing the file.
    """
    states = load_reserve_states()
    entry = states.get(powerstation_id)
    if entry is None:
        return False
    if str(entry.get("state") or "") != STATE_DISCHARGING and not entry.get("trigger_active"):
        return False
    moment = now or _utc_now()
    if not run_continues(entry, now=moment):
        return False
    last = _parse_iso(entry.get("run_signal_at"))
    if last is not None and (moment - last).total_seconds() < _RUN_SIGNAL_RESTAMP_S:
        return True
    stamp_run_signal(entry, now=moment)
    save_reserve_states(states)
    return True
