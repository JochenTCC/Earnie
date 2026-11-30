"""Power alone releases a reserve only after 10 min above the threshold (2026-11-30).

Production: the dishwasher showed a single reading of 0.09 kW about once a day while switched
off (threshold 0.05 kW); each one released the virtual reserve, twice on 2026-11-30 (14:03 and
21:52), with set_ess_min_soc writes. A digital "läuft" signal still releases at once.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

_T0 = datetime(2026, 11, 30, 20, 52, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path, monkeypatch):
    from runtime_store import powerstation_reserves as store

    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    states = store.load_reserve_states()
    entry = store.get_or_init_state(states, "virtual_gs", target_kwh=1.0)
    entry["state"] = store.STATE_STANDBY
    entry["stored_kwh"] = 1.0
    store.clear_refill_opened(entry)
    store.save_reserve_states(states)
    return store


def _reserves() -> list[dict]:
    return [
        {
            "powerstation_id": "virtual_gs",
            "backing": "virtual",
            "appliance_ids": ["geschirrspueler"],
            "state": "standby",
            "trigger_active": False,
        }
    ]


def _cycle(store, minutes: float, power_kw: float) -> str:
    from optimizer.powerstation_live import sync_triggers_from_telemetry

    sync_triggers_from_telemetry(
        {"consumer.geschirrspueler.sens_power_act": power_kw},
        _reserves(),
        now=_T0 + timedelta(minutes=minutes),
    )
    return store.load_reserve_states()["virtual_gs"]["state"]


def test_confirmation_constants(store) -> None:
    assert store.POWER_TRIGGER_CONFIRM_MIN == pytest.approx(10.0)
    assert store.POWER_TRIGGER_WINDOW_MIN == pytest.approx(20.0)


def test_a_single_power_reading_does_not_release(store) -> None:
    """Production 21:52: 0.09 kW once, 0.0 at the next cycle."""
    assert _cycle(store, 0, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 8, 0.0) == store.STATE_STANDBY
    assert _cycle(store, 15, 0.0) == store.STATE_STANDBY


def test_power_above_the_threshold_for_10_minutes_releases(store) -> None:
    """Production 15:38: the real program, 0.10 / 0.09 / 0.06 kW in the pump phase."""
    assert _cycle(store, 0, 0.10) == store.STATE_STANDBY
    assert _cycle(store, 7, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 10, 0.09) == store.STATE_DISCHARGING


def test_two_readings_beyond_the_window_do_not_release(store) -> None:
    """Two spikes on one evening, 30 min apart, are no run."""
    assert _cycle(store, 0, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 30, 0.09) == store.STATE_STANDBY
    # the second spike starts a new candidate
    assert _cycle(store, 41, 0.09) == store.STATE_DISCHARGING


def test_a_digital_signal_releases_at_once(store) -> None:
    from optimizer.powerstation_live import sync_triggers_from_telemetry

    sync_triggers_from_telemetry(
        {"consumer.geschirrspueler.sens_consumer_active": 1.0}, _reserves(), now=_T0
    )
    assert store.load_reserve_states()["virtual_gs"]["state"] == store.STATE_DISCHARGING


def test_the_wait_loop_needs_the_same_confirmation(store, monkeypatch) -> None:
    from optimizer import powerstation_live as live

    ps = {"id": "virtual_gs", "type": "powerstation", "backing": "virtual", "role": "single_use"}
    appliance = {"id": "geschirrspueler", "mode": "reserve", "powerstation_id": "virtual_gs"}
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [ps])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    monkeypatch.setattr(live, "appliance_run_signal_kind", lambda *a, **k: live.SIGNAL_POWER)
    release = live.release_virtual_reserves_on_appliance_start
    assert release(now=_T0) == []
    assert release(now=_T0 + timedelta(seconds=30)) == []
    assert release(now=_T0 + timedelta(minutes=10)) == ["virtual_gs"]
