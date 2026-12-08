"""Opt-in anonymous usage ping client (UsagePing P1–P3).

State lives in ``runtime/usage_ping.json``. Nothing is sent unless consent is
``on`` and ``EARNIE_USAGE_PING`` is not ``off``, and never in the Streamlit
Community Cloud demo (``EARNIE_CLOUD_DEMO=1``: each browser session has its own
empty ``runtime/``, so an install ID would count every visit as a new install).
See ``docs/workflow/usage-ping.md``.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Literal

from runtime_store.cloud_demo import is_cloud_demo
from runtime_store.env_vars import is_explicit_offline, read_env
from runtime_store.install_context import detect_install_context
from runtime_store.persist_paths import usage_ping_state_file
from runtime_store.server_endpoints import PATH_PING, post_json, resolve_endpoint
from runtime_store.single_instance import acquire_file_lock, release_file_lock

logger = logging.getLogger(__name__)

Consent = Literal["unset", "on", "off"]
Stage = Literal["explorer", "live"]

PAYLOAD_KEYS_V1 = frozenset({"v", "id", "app_version", "context", "stage"})
PAYLOAD_KEYS_V2 = PAYLOAD_KEYS_V1 | {"points", "points_v"}
VALID_STAGES = frozenset({"explorer", "live"})
_STAGE_RANK = {"explorer": 0, "live": 1}

TIMEOUT_SEC = 5.0
RETRY_AFTER = timedelta(hours=1)
_STATE_REPLACE_ATTEMPTS = 5
_STATE_REPLACE_SLEEP_SEC = 0.02
# Cross-process lock around read-modify-write of the state (daemon thread vs. UI process).
_STATE_LOCK_TIMEOUT_SEC = 10.0
_STATE_LOCK_POLL_SEC = 0.02

Transport = Callable[[str, bytes, float], int]

_send_lock = threading.Lock()
_state_lock = threading.Lock()
_send_in_flight = False


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _utc_date_str(now: datetime) -> str:
    return _utc_now(now).date().isoformat()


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


def _ensure_parent(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _atomic_replace_unavailable(exc: OSError) -> bool:
    if getattr(exc, "errno", None) in (13, 16):
        return True
    # WinError 5 = access denied; 32 = sharing violation (AV / concurrent open).
    return getattr(exc, "winerror", None) in (5, 32)


def _write_json_direct(path: str, data: dict[str, Any]) -> None:
    _ensure_parent(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)


def load_state() -> dict[str, Any]:
    """Load usage-ping state; missing file means consent ``unset``."""
    path = usage_ping_state_file()
    with _state_lock:
        if not os.path.isfile(path):
            return {"consent": "unset"}
        last_exc: Exception | None = None
        for attempt in range(_STATE_REPLACE_ATTEMPTS):
            try:
                with open(path, encoding="utf-8") as handle:
                    raw = json.load(handle)
                break
            except (OSError, json.JSONDecodeError) as exc:
                last_exc = exc
                time.sleep(_STATE_REPLACE_SLEEP_SEC * (attempt + 1))
        else:
            assert last_exc is not None
            raise last_exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: usage_ping state must be a JSON object")
    out = dict(raw)
    if "consent" not in out:
        out["consent"] = "unset"
    return out


def save_state(state: dict[str, Any]) -> None:
    """Atomically write usage-ping state (SMB/Windows fallback)."""
    path = usage_ping_state_file()
    tmp = f"{path}.tmp"
    with _state_lock:
        last_exc: OSError | None = None
        try:
            _write_json_direct(tmp, state)
            for attempt in range(_STATE_REPLACE_ATTEMPTS):
                try:
                    os.replace(tmp, path)
                    return
                except OSError as exc:
                    last_exc = exc
                    if not _atomic_replace_unavailable(exc):
                        raise
                    time.sleep(_STATE_REPLACE_SLEEP_SEC * (attempt + 1))
            assert last_exc is not None
            logger.warning(
                "usage_ping: atomic replace to %s failed (%s), writing directly",
                path,
                last_exc,
            )
            _write_json_direct(path, state)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


# errno of a lock another process holds (flock: EWOULDBLOCK / EAGAIN, msvcrt: EACCES /
# EDEADLOCK); any other OSError (no lock support on the mount) is raised at once.
_LOCK_BUSY_ERRNOS = frozenset(
    {errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, getattr(errno, "EDEADLOCK", errno.EDEADLK)}
)


@contextmanager
def state_update_lock() -> Iterator[None]:
    """Hold the cross-process lock for one read-modify-write of the usage-ping state.

    Every writer loads and saves inside this block, so a writer in another process (UI
    opt-out vs. daemon ping) never restores fields from a stale copy. Not reentrant: do
    not nest. Raises ``TimeoutError`` when the lock is not free within the timeout.
    """
    path = f"{usage_ping_state_file()}.lock"
    _ensure_parent(path)
    deadline = time.monotonic() + _STATE_LOCK_TIMEOUT_SEC
    with open(path, "a+", encoding="utf-8") as handle:
        while True:
            try:
                acquire_file_lock(handle)
                break
            except OSError as exc:
                if exc.errno not in _LOCK_BUSY_ERRNOS:
                    # Not "held by another process" (e.g. a mount without locks): say so.
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"usage_ping: Sperre {path} nicht innerhalb von "
                        f"{_STATE_LOCK_TIMEOUT_SEC} s erhalten"
                    ) from None
                time.sleep(_STATE_LOCK_POLL_SEC)
        try:
            yield
        finally:
            release_file_lock(handle)


def is_kill_switch_off() -> bool:
    return read_env("USAGE_PING").lower() == "off"


def set_consent(value: Literal["on", "off"], *, now: datetime | None = None) -> dict[str, Any]:
    """Opt in (mint install ID) or opt out (wipe install ID).

    On opt-in, recomputes live-plant Earnie-Points immediately (config-based; no
    optimisation cycle required). Wire schema stays v1 until ``stage`` is ``live``.
    """
    stamp = _utc_now(now)
    with state_update_lock():
        state = load_state()
        if value == "on":
            state["consent"] = "on"
            state["consent_at"] = _utc_date_str(stamp)
            if not str(state.get("install_id") or "").strip():
                state["install_id"] = str(uuid.uuid4())
            if state.get("stage") not in VALID_STAGES:
                state["stage"] = "explorer"
        else:
            state["consent"] = "off"
            state.pop("install_id", None)
        save_state(state)
    if value == "on":
        try:
            from runtime_store.usage_points import refresh_points

            refresh_points()
        except Exception as exc:
            logger.warning("usage_ping: points refresh after consent failed: %s", exc)
        return load_state()
    return state


def set_highest_stage(stage: Stage) -> dict[str, Any]:
    """Raise stored stage monotonically (explorer → live). For UsagePing P2."""
    if stage not in VALID_STAGES:
        raise ValueError(f"invalid stage: {stage!r}")
    with state_update_lock():
        state = load_state()
        current = str(state.get("stage") or "explorer")
        if current not in VALID_STAGES:
            current = "explorer"
        if _STAGE_RANK[stage] >= _STAGE_RANK[current]:
            state["stage"] = stage
        else:
            state["stage"] = current
        save_state(state)
    return state


def _app_version() -> str:
    try:
        from version import __version__

        return str(__version__)
    except ImportError:
        return "unknown"


PREVIEW_ID_PLACEHOLDER = "<wird bei Zustimmung erzeugt>"


def _is_plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _points_fields(data: dict[str, Any], stage: str) -> dict[str, int]:
    """``points`` / ``points_v`` for schema v2; empty (v1) unless live with points in state."""
    if stage != "live" or ("points" not in data and "points_v" not in data):
        return {}
    points = data.get("points")
    points_v = data.get("points_v")
    if not _is_plain_int(points) or points < 0 or not _is_plain_int(points_v) or points_v < 1:
        raise ValueError(
            f"usage_ping: invalid points state (points={points!r}, points_v={points_v!r})"
        )
    return {"points": points, "points_v": points_v}


def _assemble_payload(install_id: str, stage: str, points: dict[str, int]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "v": 2 if points else 1,
        "id": install_id,
        "app_version": _app_version(),
        "context": detect_install_context(),
        "stage": stage,
        **points,
    }
    expected = PAYLOAD_KEYS_V2 if points else PAYLOAD_KEYS_V1
    if set(payload.keys()) != expected:
        raise ValueError("usage_ping: payload key set drifted from whitelist")
    return payload


def build_payload(state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the fixed payload whitelist from state (v2 only when live with points, else v1)."""
    data = state if state is not None else load_state()
    install_id = str(data.get("install_id") or "").strip()
    if not install_id:
        raise ValueError("usage_ping: install_id missing; consent must be on")
    stage = str(data.get("stage") or "explorer")
    if stage not in VALID_STAGES:
        raise ValueError(f"usage_ping: invalid stage {stage!r}")
    return _assemble_payload(install_id, stage, _points_fields(data, stage))


def preview_payload(state: dict[str, Any] | None = None) -> dict[str, Any]:
    """UI transparency payload (never sent). Uses placeholder id until opt-in."""
    data = state if state is not None else load_state()
    install_id = str(data.get("install_id") or "").strip()
    stage = str(data.get("stage") or "explorer")
    if stage not in VALID_STAGES:
        stage = "explorer"
    return _assemble_payload(
        install_id or PREVIEW_ID_PLACEHOLDER, stage, _points_fields(data, stage)
    )


def _default_transport(url: str, body: bytes, timeout: float) -> int:
    return post_json(url, body, timeout, log_name="usage_ping")


def _should_attempt(state: dict[str, Any], now: datetime) -> bool:
    if is_kill_switch_off():
        return False
    if str(state.get("consent") or "unset") != "on":
        return False
    today = _utc_date_str(now)
    if str(state.get("last_sent_date") or "") == today:
        return False
    last_attempt = _parse_iso(state.get("last_attempt_at"))
    if last_attempt is not None and (now - last_attempt) < RETRY_AFTER:
        return False
    return True


def _record_send_result(install_id: str, stamp: datetime, *, sent: bool) -> None:
    """Merge the send markers into the *current* state after the POST.

    The POST can take seconds; another process may have opted out (or out and in again,
    minting a new ``install_id``) meanwhile. The markers belong to the id that was sent, so
    they are written only while consent is still ``on`` with that id; every other field is
    kept as currently stored.
    """
    with state_update_lock():
        current = load_state()
        if str(current.get("consent") or "unset") != "on" or (
            str(current.get("install_id") or "") != install_id
        ):
            logger.info(
                "usage_ping: Zustimmung oder Install-ID während des Sendens geändert, "
                "Sendestatus wird nicht gespeichert"
            )
            return
        current["last_attempt_at"] = stamp.isoformat()
        if sent:
            current["last_sent_date"] = _utc_date_str(stamp)
        save_state(current)


def maybe_send_ping(
    now: datetime | None = None,
    *,
    transport: Transport | None = None,
    endpoint_url: str | None = None,
    force: bool = False,
) -> bool:
    """Attempt one daily ping when gates allow. Returns True on HTTP 2xx.

    ``force=True`` skips the once-per-day and 1 h retry gates (consent + kill-switch
    still apply). Intended for debug / lab; production callers leave it false.
    Never sends in the cloud demo (``EARNIE_CLOUD_DEMO=1``), not even with ``force``.
    """
    if is_cloud_demo():
        return False
    stamp = _utc_now(now)
    state = load_state()
    if not _should_attempt(state, stamp) and not force:
        return False
    if force and (is_kill_switch_off() or str(state.get("consent") or "unset") != "on"):
        return False

    url = resolve_endpoint(PATH_PING, endpoint_url)
    send = transport if transport is not None else _default_transport

    try:
        payload = build_payload(state)
    except ValueError as exc:
        logger.warning("usage_ping: cannot build payload: %s", exc)
        return False

    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    status = send(url, body, TIMEOUT_SEC)
    ok = 200 <= int(status) < 300
    _record_send_result(str(state.get("install_id") or ""), stamp, sent=ok)
    if ok:
        return True
    logger.warning(
        "usage_ping: send failed with status %s (payload v=%s stage=%s keys=%s) — "
        "receiver may reject this schema (redeploy earnie-server if v2)",
        status,
        payload.get("v"),
        payload.get("stage"),
        sorted(payload.keys()),
    )
    return False


def note_explorer_activated() -> None:
    """Record Scenario Editor activation milestone (explorer stage)."""
    try:
        set_highest_stage("explorer")
    except Exception as exc:
        logger.warning("usage_ping: explorer activation failed: %s", exc)


def note_explorer_success() -> None:
    """Alias for ``note_explorer_activated`` (legacy call sites)."""
    note_explorer_activated()


def note_scenarios_calculated(n: int) -> None:
    """Bump local scenario-calc counter; force same-day ping when consent is on.

    Requires ``n > 0``. Clears ``last_sent_date`` and ``last_attempt_at`` so a
    successful calc can POST again the same UTC day (and bypass the 1 h retry
    gate). Wire payload stays unchanged (counter is local only). Nothing is sent
    under ``EARNIE_OFFLINE=1`` (the counter is still bumped).
    """
    if int(n) <= 0:
        raise ValueError(f"usage_ping: scenarios calculated count must be > 0, got {n!r}")
    try:
        with state_update_lock():
            state = load_state()
            current = int(state.get("scenarios_calc_count") or 0)
            state["scenarios_calc_count"] = current + int(n)
            if str(state.get("consent") or "unset") == "on":
                state.pop("last_sent_date", None)
                state.pop("last_attempt_at", None)
            save_state(state)
        if (
            str(state.get("consent") or "unset") == "on"
            and not is_kill_switch_off()
            and not is_explicit_offline()
        ):
            spawn_maybe_send_ping()
    except Exception as exc:
        logger.warning("usage_ping: scenarios_calc_count bump failed: %s", exc)


def note_live_cycle_success() -> None:
    """Record live-cycle milestone after a successful non-shadow run_state save."""
    try:
        from runtime_store.shadow.mode import is_shadow_mode

        if is_shadow_mode():
            return
        set_highest_stage("live")
        from runtime_store.usage_points import refresh_points

        refresh_points()
    except Exception as exc:
        logger.warning("usage_ping: live milestone failed: %s", exc)


def _run_maybe_send_ping() -> None:
    global _send_in_flight
    try:
        maybe_send_ping()
    except Exception as exc:
        logger.warning("usage_ping: spawn send failed: %s", exc)
    finally:
        with _send_lock:
            _send_in_flight = False


def spawn_maybe_send_ping() -> bool:
    """Start at most one daemon thread for ``maybe_send_ping``. Returns True if started."""
    global _send_in_flight
    with _send_lock:
        if _send_in_flight:
            return False
        _send_in_flight = True
    thread = threading.Thread(
        target=_run_maybe_send_ping,
        name="usage-ping",
        daemon=True,
    )
    thread.start()
    return True


def reset_send_in_flight_for_tests() -> None:
    """Clear the in-flight flag (unit tests only)."""
    global _send_in_flight
    with _send_lock:
        _send_in_flight = False
