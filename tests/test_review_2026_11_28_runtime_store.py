"""Regression tests for the runtime_store code review of 2026-11-28 (findings 3 and 4).

See internal doc ``code-review-2026-11-28/runtime_store``.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from runtime_store import registry_entitlement as reg
from runtime_store import usage_ping as up
from runtime_store import usage_points as pts
from runtime_store.single_instance import acquire_file_lock, release_file_lock


@pytest.fixture
def runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    monkeypatch.delenv("EARNIE_USAGE_PING", raising=False)
    monkeypatch.delenv("EARNIE_SHADOW", raising=False)
    monkeypatch.delenv("EARNIE_CLOUD_DEMO", raising=False)
    monkeypatch.setattr(up, "spawn_maybe_send_ping", lambda: False)
    # Points are not under test here: a fixed breakdown keeps set_consent("on") offline.
    monkeypatch.setattr(pts, "compute_live_points", lambda: {"total": 7})
    monkeypatch.setattr(pts, "config_stamp", lambda: {"config": 1})
    up.reset_send_in_flight_for_tests()
    return tmp_path / "runtime"


_NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)


def _send_with(side_effect, status: int = 204):
    def _transport(url: str, body: bytes, timeout: float) -> int:
        side_effect()
        return status

    return _transport


# --- Finding 3: usage_ping lost update -----------------------------------------------


def test_opt_out_during_ping_post_is_not_overwritten(runtime_dir: Path) -> None:
    up.set_consent("on", now=_NOW)
    transport = _send_with(lambda: up.set_consent("off", now=_NOW))

    up.maybe_send_ping(_NOW, transport=transport, endpoint_url="http://x/ping")

    state = up.load_state()
    assert state["consent"] == "off"
    assert "install_id" not in state
    assert "last_sent_date" not in state


def test_reopt_in_during_ping_post_keeps_new_id_without_sent_marker(runtime_dir: Path) -> None:
    up.set_consent("on", now=_NOW)
    new_ids: list[str] = []

    def _off_then_on() -> None:
        up.set_consent("off", now=_NOW)
        new_ids.append(up.set_consent("on", now=_NOW)["install_id"])

    up.maybe_send_ping(_NOW, transport=_send_with(_off_then_on), endpoint_url="http://x/ping")

    state = up.load_state()
    assert state["consent"] == "on"
    assert state["install_id"] == new_ids[0]
    # The ping went out with the old id: the new id has not been sent today.
    assert "last_sent_date" not in state
    assert "last_attempt_at" not in state


def test_concurrent_state_change_during_ping_post_is_kept(runtime_dir: Path) -> None:
    up.set_consent("on", now=_NOW)
    transport = _send_with(lambda: up.set_highest_stage("live"))

    assert up.maybe_send_ping(_NOW, transport=transport, endpoint_url="http://x/ping") is True

    state = up.load_state()
    assert state["stage"] == "live"
    assert state["last_sent_date"] == "2026-11-28"
    assert state["last_attempt_at"] == _NOW.isoformat()


def test_failed_ping_merges_only_last_attempt(runtime_dir: Path) -> None:
    up.set_consent("on", now=_NOW)
    transport = _send_with(lambda: up.set_highest_stage("live"), status=503)

    assert up.maybe_send_ping(_NOW, transport=transport, endpoint_url="http://x/ping") is False

    state = up.load_state()
    assert state["stage"] == "live"
    assert state["last_attempt_at"] == _NOW.isoformat()
    assert "last_sent_date" not in state


def test_refresh_points_does_not_undo_opt_out_during_computation(
    runtime_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    up.set_consent("on", now=_NOW)
    monkeypatch.setattr(pts, "config_stamp", lambda: {"config": 2})

    def _opt_out_while_computing() -> dict[str, int]:
        up.set_consent("off", now=_NOW)
        return {"total": 9}

    monkeypatch.setattr(pts, "compute_live_points", _opt_out_while_computing)

    assert pts.refresh_points() is False

    state = up.load_state()
    assert state["consent"] == "off"
    assert "install_id" not in state


def test_refresh_points_keeps_concurrent_stage_change(
    runtime_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    up.set_consent("on", now=_NOW)
    monkeypatch.setattr(pts, "config_stamp", lambda: {"config": 2})

    def _stage_change_while_computing() -> dict[str, int]:
        up.set_highest_stage("live")
        return {"total": 9}

    monkeypatch.setattr(pts, "compute_live_points", _stage_change_while_computing)

    assert pts.refresh_points() is True

    state = up.load_state()
    assert state["stage"] == "live"
    assert state["points"] == 9
    assert state["points_stamp"] == {"config": 2}


def test_state_update_waits_for_cross_process_lock_and_fails_loud(
    runtime_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    up.set_consent("on", now=_NOW)
    monkeypatch.setattr(up, "_STATE_LOCK_TIMEOUT_SEC", 0.1)
    lock_path = up.usage_ping_state_file() + ".lock"
    with open(lock_path, "a+", encoding="utf-8") as other:
        acquire_file_lock(other)
        try:
            with pytest.raises(TimeoutError, match="Sperre"):
                up.set_consent("off", now=_NOW)
        finally:
            release_file_lock(other)
    assert up.load_state()["consent"] == "on"
    up.set_consent("off", now=_NOW)
    assert up.load_state()["consent"] == "off"


# --- Finding 4: bundled registry pubkey independent of the CWD --------------------------


def test_bundled_pubkey_path_does_not_depend_on_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EARNIE_REGISTRY_PUBLIC_KEY_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    path = reg.bundled_registry_pubkey_path()
    repo_root = Path(reg.__file__).resolve().parents[1]
    assert Path(path) == repo_root / "share" / "registry" / "earnie_registry_pubkey.pem"
    assert os.path.isfile(path)
    reg.load_ed25519_public_key(path)


def test_usage_ping_lock_without_lock_support_fails_at_once(tmp_path, monkeypatch):
    """Review 2026-11-30: a mount without locks (ENOLCK) waited 10 s and then reported a
    busy lock; it must raise the real error at once."""
    import errno

    from runtime_store import usage_ping

    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    def _no_locks(_handle):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(usage_ping, "acquire_file_lock", _no_locks)
    monkeypatch.setattr(usage_ping.time, "sleep", lambda _s: pytest.fail("must not wait"))

    with pytest.raises(OSError) as raised:
        with usage_ping.state_update_lock():
            pass
    assert raised.value.errno == errno.ENOLCK
    assert not isinstance(raised.value, TimeoutError)
