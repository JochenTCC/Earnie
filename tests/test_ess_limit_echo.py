"""Regression: with ``limits_from_live``, detection of a read-back of Earnie's own battery limit."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from live_cycle import ess_limit_echo as echo

BATTERY = {
    "id": "haus",
    "limits_from_live": True,
    "max_charge_power_kw": 5.0,
    "max_discharge_power_kw": 5.0,
    "max_power_kw": 5.0,
    "min_soc": 10.0,
    "max_soc": 100.0,
    "battery_capacity_kwh": 10.0,
    "efficiency": 0.95,
}


@pytest.fixture(autouse=True)
def _fresh_detector():
    echo.reset_for_tests()
    yield
    echo.reset_for_tests()


def _run(reads, writes):
    detector = echo.EssLimitEchoDetector()
    return [detector.note_cycle({"discharge": r}, {"discharge": w}) for r, w in zip(reads, writes)]


def test_read_limit_following_the_written_one_is_reported_and_logged_once(caplog):
    written = [5.0, 0.0, 0.0, 3.0, 3.0, 1.5, 1.5]
    with caplog.at_level(logging.WARNING, logger="main"):
        found = _run([5.0, *written[:-1]], written)
    assert found[:4] == [[]] * 4
    assert found[4:] == [["discharge"]] * 3
    assert caplog.text.count("get_ess_max_discharge_power") == 1


def test_stuck_at_zero_after_one_change_is_reported():
    """A read-back stuck at 0 after one change is reported for discharge."""
    written = [5.0, 5.0, 0.0, 0.0, 0.0, 0.0]
    assert _run([5.0, *written[:-1]], written)[-1] == ["discharge"]


def test_static_device_limit_is_never_reported():
    assert not any(_run([5.0] * 8, [5.0, 5.0, 5.0, 5.0, 5.0, 0.0, 5.0, 5.0]))


def test_device_derating_that_caps_the_written_limit_is_not_reported():
    """A device derating that Earnie's setpoint follows is not reported."""
    reads = [5.0, 5.0, 4.0, 4.0, 3.0, 3.0, 2.0, 2.0, 2.0]
    assert not any(_run(reads, reads))


def test_missing_read_or_silent_mode_starts_over():
    written = [5.0, 0.0, None, 3.0, 3.0, 3.0]
    reads = [5.0, 5.0, 0.0, 3.0, 3.0, 3.0]
    assert not any(_run(reads, written))


def _control(discharge_cap):
    return SimpleNamespace(
        mode=0, target_power=0.0, target_soc=50.0, automatik_discharge_cap=discharge_cap
    )


def test_live_cycle_compares_telemetry_with_the_sent_setpoint(monkeypatch):
    monkeypatch.setattr(echo.config, "get_battery_params", lambda: dict(BATTERY), raising=False)
    found = []
    read_w = 5000.0
    for cap in (5.0, 3.0, 3.0, 2.0, 2.0, 2.0):
        telemetry = {"ess.haus.get_ess_max_discharge_power": read_w}
        found = echo.note_cycle(_control(cap), telemetry, setpoints_sent=True)
        read_w = cap * 1000.0
    assert found == ["discharge"]


def test_live_monitor_shows_the_warning(monkeypatch):
    from ui import live_mode

    shown: list[str] = []
    monkeypatch.setattr(live_mode.st, "warning", shown.append)
    live_mode._render_ess_limit_echo_notice({"ess_limit_echo": []})
    assert shown == []
    live_mode._render_ess_limit_echo_notice({"ess_limit_echo": ["discharge"]})
    assert len(shown) == 1 and "get_ess_max_discharge_power" in shown[0]
