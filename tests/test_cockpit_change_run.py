"""A Cockpit change wakes the optimizer service once, after a quiet time."""
from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from integrations import ehal_request_http as http_mod
from optimizer.run_trigger import TRIGGER_REQUEST_OPTIMIZE, wait_until_next_run
from runtime_store.optimize_request import OptimizeRequestError, request_run_after_cockpit_change

QUIET = http_mod.COCKPIT_QUIET_SEC


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.changes: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, sec: float) -> None:
        self.now += sec
        while self.changes and self.changes[0] <= self.now:
            http_mod.signal_cockpit_change(self.changes.pop(0))


@pytest.fixture(autouse=True)
def triggers(monkeypatch) -> list[str]:
    recorded: list[str] = []
    monkeypatch.setattr("runtime_store.shadow.hooks.record_event", recorded.append)
    http_mod.stop_ehal_request_http()
    http_mod.clear_optimize_request()
    http_mod.clear_cockpit_change()
    yield recorded
    http_mod.stop_ehal_request_http()
    http_mod.clear_optimize_request()
    http_mod.clear_cockpit_change()


def _wait(clock: _Clock, total: float = 900.0) -> str | None:
    return wait_until_next_run(total_wait_sec=total, sleep_fn=clock.sleep, clock_fn=clock)


def test_several_changes_lead_to_one_run_after_the_last(triggers):
    clock = _Clock()
    clock.changes = [1005.0, 1012.0, 1020.0]
    assert _wait(clock) == TRIGGER_REQUEST_OPTIMIZE
    assert clock.now == pytest.approx(1020.0 + QUIET)
    assert triggers == ["trigger:request_optimize"]
    assert _wait(clock) is None


def test_a_change_during_a_run_starts_the_next_one(triggers):
    clock = _Clock()
    http_mod.signal_cockpit_change(clock.now)
    clock.now += 40.0
    assert _wait(clock) == TRIGGER_REQUEST_OPTIMIZE
    assert clock.now == 1040.0


@pytest.mark.parametrize("total", [5.0, 0.0])
def test_the_regular_run_takes_a_waiting_change_along(triggers, total):
    clock = _Clock()
    http_mod.signal_cockpit_change(clock.now)
    assert _wait(clock, total) is None
    assert _wait(clock) is None
    assert triggers == []


def test_a_request_of_the_smarthome_still_starts_at_once_and_takes_the_change_along():
    clock = _Clock()
    http_mod.signal_cockpit_change(clock.now)
    http_mod.signal_optimize_request()
    assert _wait(clock) == TRIGGER_REQUEST_OPTIMIZE
    assert clock.now == 1000.0
    assert _wait(clock) is None


def test_the_ui_request_reaches_the_service_without_an_immediate_run(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    changes: list[int] = []
    monkeypatch.setattr(http_mod, "signal_cockpit_change", lambda: changes.append(1))
    server = http_mod.start_ehal_request_http(0, host="127.0.0.1")
    request_run_after_cockpit_change(port=server.server_address[1])
    assert changes == [1]
    assert not http_mod.optimize_request_event().is_set()


def test_an_unreachable_service_raises():
    server = http_mod.start_ehal_request_http(0, host="127.0.0.1")
    port = server.server_address[1]
    http_mod.stop_ehal_request_http()
    with pytest.raises(OptimizeRequestError, match=str(port)):
        request_run_after_cockpit_change(port=port)


def test_the_change_route_answers_post_only(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    server = http_mod.start_ehal_request_http(0, host="127.0.0.1")
    url = f"http://127.0.0.1:{server.server_address[1]}{http_mod.COCKPIT_CHANGED_PATH}"
    with pytest.raises(urllib.error.HTTPError, match="404"):
        urllib.request.urlopen(url, timeout=2)
