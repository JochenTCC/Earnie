"""Power alone releases a reserve only when confirmed over time; a digital signal at once."""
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
    assert store.POWER_TRIGGER_WINDOW_MIN == pytest.approx(35.0)


def test_a_single_power_reading_does_not_release(store) -> None:
    """A single power reading does not release the reserve."""
    assert _cycle(store, 0, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 8, 0.0) == store.STATE_STANDBY
    assert _cycle(store, 15, 0.0) == store.STATE_STANDBY


def test_power_above_the_threshold_for_10_minutes_releases(store) -> None:
    """Power above the threshold that lasts releases the reserve."""
    assert _cycle(store, 0, 0.10) == store.STATE_STANDBY
    assert _cycle(store, 7, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 10, 0.09) == store.STATE_DISCHARGING


def test_two_readings_beyond_the_window_do_not_release(store) -> None:
    """Two readings far apart do not release; a close third one does."""
    assert _cycle(store, 0, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 40, 0.09) == store.STATE_STANDBY
    assert _cycle(store, 51, 0.09) == store.STATE_DISCHARGING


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


def test_quarter_hour_cycles_confirm_across_a_quiet_reading(store) -> None:
    """Quarter-hour cycles confirm a run across one quiet reading."""
    assert _cycle(store, 0, 0.10) == store.STATE_STANDBY
    assert _cycle(store, 15, 0.0) == store.STATE_STANDBY
    assert _cycle(store, 30, 0.09) == store.STATE_DISCHARGING


def test_a_physical_pack_output_releases_at_once_beside_a_power_spike(store) -> None:
    from optimizer.powerstation_live import sync_triggers_from_telemetry

    telemetry = {
        "consumer.geschirrspueler.sens_power_act": 0.09,
        "ess.virtual_gs.sens_ess_power": 400.0,
    }
    sync_triggers_from_telemetry(telemetry, _reserves(), now=_T0)
    assert store.load_reserve_states()["virtual_gs"]["state"] == store.STATE_DISCHARGING


def test_the_run_end_clears_the_power_candidate(store) -> None:
    from optimizer.powerstation_reserve import advance_reserve_after_slot

    store.set_trigger("virtual_gs", active=True, now=_T0)
    store.confirm_power_signal("virtual_gs", now=_T0 + timedelta(minutes=60))
    advance_reserve_after_slot(powerstation_id="virtual_gs", now=_T0 + timedelta(minutes=95))
    assert store.load_reserve_states()["virtual_gs"].get("power_seen_at") is None


def test_an_unknown_reserve_is_not_created_by_the_check(store) -> None:
    assert store.confirm_power_signal("unknown", now=_T0) is False
    assert "unknown" not in store.load_reserve_states()
