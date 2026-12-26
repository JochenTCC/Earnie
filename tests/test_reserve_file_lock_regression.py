"""Regression (backlog 2026-12-25): UI and daemon wrote the reserve file without a common lock.

"Gerät läuft jetzt", pressed while the daemon was between reading and saving, was lost.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from optimizer import powerstation_reserve
from runtime_store import powerstation_reserves as store
from runtime_store.single_instance import acquire_file_lock, release_file_lock

_REPO = Path(__file__).resolve().parents[1]
_PRESS_BUTTON = (
    "from runtime_store.powerstation_reserves import set_trigger\n"
    "print('ready', flush=True)\n"
    "set_trigger('vps', active=True)\n"
)


def _filled_reserve() -> None:
    entry = store.default_state(2.0)
    entry.update(state=store.STATE_STANDBY, stored_kwh=2.0)
    store.save_reserve_states({"vps": entry})


def _advance_with_pause(monkeypatch, in_between) -> None:
    """The daemon's slot booking; ``in_between`` runs after its load, before its save."""
    real = powerstation_reserve.get_or_init_state

    def paused(*args, **kwargs):
        in_between()
        return real(*args, **kwargs)

    monkeypatch.setattr(powerstation_reserve, "get_or_init_state", paused)
    powerstation_reserve.advance_reserve_after_slot(powerstation_id="vps")


def _assert_released() -> None:
    entry = store.load_reserve_states()["vps"]
    assert entry["trigger_active"] is True
    assert entry["state"] == store.STATE_DISCHARGING


def test_trigger_from_the_ui_process_survives_the_daemons_save(monkeypatch):
    _filled_reserve()
    children: list[subprocess.Popen] = []

    def press_button() -> None:
        child = subprocess.Popen(
            [sys.executable, "-c", _PRESS_BUTTON],
            cwd=_REPO,
            env=dict(os.environ),
            stdout=subprocess.PIPE,
            text=True,
        )
        children.append(child)
        assert child.stdout.readline().strip() == "ready"
        try:
            child.wait(timeout=1.0)  # without the lock it writes now, and is overwritten
        except subprocess.TimeoutExpired:
            pass

    _advance_with_pause(monkeypatch, press_button)
    assert children[0].wait(timeout=30) == 0
    children[0].stdout.close()
    _assert_released()


def test_trigger_from_another_thread_survives(monkeypatch):
    _filled_reserve()
    threads: list[threading.Thread] = []

    def press_button() -> None:
        thread = threading.Thread(target=store.set_trigger, args=("vps",), kwargs={"active": True})
        threads.append(thread)
        thread.start()
        thread.join(timeout=0.5)

    _advance_with_pause(monkeypatch, press_button)
    threads[0].join(timeout=30)
    assert not threads[0].is_alive()
    _assert_released()


def test_lock_held_elsewhere_fails_loud_and_is_free_afterwards(monkeypatch):
    _filled_reserve()
    monkeypatch.setattr(store, "_LOCK_TIMEOUT_SEC", 0.1)
    with open(f"{store._path()}.lock", "a+", encoding="utf-8") as other:
        acquire_file_lock(other)
        with pytest.raises(TimeoutError, match="Sperre"):
            store.set_trigger("vps", active=True)
        release_file_lock(other)
    store.set_trigger("vps", active=True)
    _assert_released()


def test_file_system_without_locks_is_logged_and_still_writes(monkeypatch, caplog):
    def no_locks(_handle):
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(store, "acquire_file_lock", no_locks)
    _filled_reserve()
    store.set_trigger("vps", active=True)
    _assert_released()
    assert "Dateisperre nicht möglich" in caplog.text
