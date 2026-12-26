"""Regression: a plug signal without a value was reported as „nicht angeschlossen“.

Found in the review of 2026-12-25. The push inbox holds the last plug state without a time
limit, so a dropout never ends a charge; the first tests guard that. A signal that really has
no value (never received without a link, unreadable for over 5 minutes, not readable on the
backend) is a setup problem: the car is planned as absent, and the plan and the log say why.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from integrations import ehal_live
from optimizer import charging_context as cc
from optimizer.charging_session import normalize_consumer_state
from runtime_store import ehal_push_inbox as inbox

NOW = datetime(2026, 12, 21, 20, 0)  # Monday evening, after the arrival hour
PLUG = "evcs.wb.sens_evcs_connected"
T0 = datetime(2026, 12, 21, 19, 0, tzinfo=timezone.utc)
DAY = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0}
MISSING = "Steckersignal ohne Wert"


@pytest.fixture(autouse=True)
def _inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()


@pytest.fixture
def read_plug(monkeypatch):
    """Route the plug signal of the plan to the real inbox read at a given time."""

    def at(moment: datetime) -> None:
        monkeypatch.setattr(
            ehal_live,
            "read_generic_value",
            lambda name: inbox.read_push_value(name, now=moment)[0] if name == PLUG else None,
        )
        real_read = inbox.read_push_value
        monkeypatch.setattr(inbox, "read_push_value", lambda eid, now=moment: real_read(eid, now=now))

    return at


def _ev(source: str, *, forecast: bool, mapped: bool = True) -> dict:
    return {
        "id": "ev",
        "type": "ev",
        "name": "EV",
        "daily_target_source": source,
        "nominal_power_kw": 11.0,
        "min_power_kw": 1.4,
        "battery_capacity_kwh": 60.0,
        "ehal_bindings": {PLUG: ""} if mapped else {},
        "charging_schedule": {
            "enabled": True,
            "target_soc_percent": 80.0,
            "charging_efficiency": 1.0,
            "forecast_when_absent": forecast,
            "weekday": DAY,
            "weekend": DAY,
        },
    }


def _context(consumer: dict) -> dict:
    matrix = [
        {"slot_datetime": NOW + timedelta(minutes=15 * i), "hour": (NOW + timedelta(minutes=15 * i)).hour}
        for i in range(96)
    ]
    return cc.resolve_charging_context(consumer, matrix, None, False)


both_paths = pytest.mark.parametrize("source", ["loxone", "config"])


@both_paths
@pytest.mark.parametrize("silent", [timedelta(minutes=15), timedelta(days=3)])
def test_silent_signal_keeps_the_car_plugged_in_also_after_a_restart(source, silent, read_plug, caplog):
    inbox.record_push(PLUG, "1", now=T0)
    inbox.flush_inbox_now()
    inbox.reset_memory_for_tests()
    inbox.hydrate_memory_from_disk()
    read_plug(T0 + silent)
    ctx = _context(_ev(source, forecast=True))
    assert ctx["plugged_in"] is True
    assert "plug_unknown" not in ctx
    assert MISSING not in caplog.text


@both_paths
def test_pushed_zero_unplugs_at_once_without_a_missing_value(source, read_plug, caplog):
    inbox.record_push(PLUG, "1", now=T0)
    inbox.record_push(PLUG, "0", now=T0 + timedelta(seconds=10))
    read_plug(T0 + timedelta(seconds=11))
    ctx = _context(_ev(source, forecast=False))
    assert ctx["plugged_in"] is False
    assert "nicht angeschlossen" in ctx["source_label"]
    assert "plug_unknown" not in ctx
    assert MISSING not in caplog.text


@both_paths
@pytest.mark.parametrize("forecast", [True, False])
def test_unreadable_signal_is_held_five_minutes_then_named(source, forecast, read_plug, caplog):
    caplog.set_level(logging.WARNING)
    consumer = _ev(source, forecast=forecast)
    inbox.record_push(PLUG, "1", now=T0)
    inbox.record_push(PLUG, "on", now=T0 + timedelta(seconds=10))
    read_plug(T0 + timedelta(minutes=4))
    assert _context(consumer)["plugged_in"] is True

    read_plug(T0 + timedelta(minutes=10))
    ctx = _context(consumer)
    assert ctx["plugged_in"] is False
    assert ctx["plug_unknown"] is True
    assert ctx["active"] is forecast  # planned like an absent car
    assert MISSING in ctx["source_label"]
    assert "nicht angeschlossen" not in ctx["source_label"]
    assert "abwesend" not in ctx["source_label"]
    assert f"EV: Steckersignal '{PLUG}' ohne Wert" in caplog.text
    if forecast:
        assert cc.suppresses_live_charging_output(ctx)  # no setpoint for a forecast car


@both_paths
def test_never_received_signal_without_link_is_named(source, read_plug):
    read_plug(T0)
    ctx = _context(_ev(source, forecast=False))
    assert ctx["plug_unknown"] is True
    assert MISSING in ctx["source_label"]


@both_paths
def test_never_sent_signal_with_a_link_is_named(source, read_plug, caplog):
    """The inbox assumes 0 then; the plan must not take that for a reported „not plugged in“."""
    inbox.record_push("heartbeat_smarthome", "1", now=T0)
    read_plug(T0)
    assert inbox.read_push_value(PLUG)[0] == 0.0
    ctx = _context(_ev(source, forecast=False))
    assert ctx["plugged_in"] is False
    assert ctx["plug_unknown"] is True
    assert MISSING in ctx["source_label"]
    assert f"EV: Steckersignal '{PLUG}' ohne Wert" in caplog.text

    inbox.record_push(PLUG, "0", now=T0)
    ctx = _context(_ev(source, forecast=False))
    assert "plug_unknown" not in ctx
    assert "nicht angeschlossen" in ctx["source_label"]


@both_paths
def test_unmapped_signal_is_not_a_missing_value(source, read_plug, caplog):
    read_plug(T0)
    ctx = _context(_ev(source, forecast=False, mapped=False))
    assert "plug_unknown" not in ctx
    assert MISSING not in ctx["source_label"]
    assert "Steckersignal" not in caplog.text


@both_paths
def test_dropout_does_not_end_the_session_of_a_finished_car(source, read_plug):
    inbox.record_push(PLUG, "1", now=T0)
    read_plug(T0 + timedelta(hours=1))
    consumer = _ev(source, forecast=True)
    state = normalize_consumer_state(
        {"date": "2026-12-21", "plug_cycle_fulfilled": {"ev": True}},
        "2026-12-21",
        {"ev": _context(consumer)},
        {"ev": consumer},
        NOW,
    )
    assert state["plug_cycle_fulfilled"] == {"ev": True}
