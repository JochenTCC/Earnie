"""A released reserve stays released through the pauses of one appliance run (2026-11-30).

Washing machines, dryers and dishwashers run in intervals. Production 2026-11-30: the
dishwasher reported "läuft" at 14:03, drew no power until 15:38, and the reserve was booked
empty after one hour, held again (device minimum SoC 5.7 → 12.4 %) and released again at
15:38: one program counted as two runs, two extra flash writes. A run now ends only after
``RESERVE_RUN_GAP_MIN`` (90 min) without a run signal.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

_T0 = datetime(2026, 11, 30, 13, 3, tzinfo=timezone.utc)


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


def _reserve(store) -> dict:
    entry = store.load_reserve_states()["virtual_gs"]
    return {
        "powerstation_id": "virtual_gs",
        "backing": "virtual",
        "state": entry["state"],
        "stored_kwh": entry["stored_kwh"],
        "target_kwh": entry["target_kwh"],
        "trigger_active": entry.get("trigger_active"),
        "asap_charge_kwh": 0.0,
    }


def _slot(store, minutes: float, *, discharge_kw: float = 0.0) -> dict:
    from optimizer.powerstation_live import advance_virtual_reserves_from_plan

    advance_virtual_reserves_from_plan(
        battery_plan_kw=-discharge_kw,
        dt_h=0.25,
        reserves=[_reserve(store)],
        now=_T0 + timedelta(minutes=minutes),
    )
    return store.load_reserve_states()["virtual_gs"]


def test_run_gap_default_is_90_minutes(store) -> None:
    assert store.RESERVE_RUN_GAP_MIN == pytest.approx(90.0)


def test_a_drained_reserve_stays_released_while_the_run_pauses(store) -> None:
    store.set_trigger("virtual_gs", active=True, now=_T0)
    entry = _slot(store, 15, discharge_kw=8.0)  # 2 kWh discharge drains the 1 kWh reserve
    assert entry["state"] == store.STATE_DISCHARGING
    assert entry["stored_kwh"] == pytest.approx(0.0)
    assert entry.get("refill_opened_at") is None


def test_no_house_discharge_books_nothing_during_the_run(store) -> None:
    store.set_trigger("virtual_gs", active=True, now=_T0)
    for minutes in (15, 30, 45, 60, 75):
        entry = _slot(store, minutes)
    assert entry["state"] == store.STATE_DISCHARGING
    assert entry["stored_kwh"] == pytest.approx(1.0)


def test_the_run_ends_90_minutes_after_the_last_signal(store) -> None:
    store.set_trigger("virtual_gs", active=True, now=_T0)
    assert _slot(store, 89)["state"] == store.STATE_DISCHARGING
    entry = _slot(store, 91)
    assert entry["state"] == store.STATE_EMPTY
    assert entry["stored_kwh"] == pytest.approx(0.0)
    assert entry["trigger_active"] is False
    assert entry.get("refill_opened_at")


def test_a_dishwasher_with_an_80_minute_pause_is_one_run(store) -> None:
    """Signals at 0 and 80 min (production: a pause of 95 min), one slot advance per quarter hour."""
    states_seen = []
    for minutes in range(15, 15 * 13, 15):
        if minutes == 90:
            store.set_trigger("virtual_gs", active=True, now=_T0 + timedelta(minutes=80))
        if minutes == 15:
            store.set_trigger("virtual_gs", active=True, now=_T0)
        states_seen.append(_slot(store, minutes)["state"])
    # released from the first signal until 90 min after the last one (80 + 90 = 170 min)
    assert states_seen[: (165 // 15)] == [store.STATE_DISCHARGING] * (165 // 15)
    assert states_seen[-1] == store.STATE_EMPTY


def test_a_new_signal_during_the_run_keeps_it_released(store) -> None:
    from optimizer.powerstation_live import sync_triggers_from_telemetry

    store.set_trigger("virtual_gs", active=True, now=_T0)
    reserve = dict(_reserve(store), appliance_ids=["geschirrspueler"])
    later = _T0 + timedelta(minutes=80)
    sync_triggers_from_telemetry(
        {"consumer.geschirrspueler.sens_power_act": 2.1}, [reserve], now=later
    )
    assert _slot(store, 150)["state"] == store.STATE_DISCHARGING


def test_the_wait_loop_refreshes_the_signal_of_a_running_reserve(store, monkeypatch) -> None:
    """Between cycles only the wait loop reads live signals (production: the 14:03 start)."""
    from optimizer import powerstation_live as live

    store.set_trigger("virtual_gs", active=True, now=_T0)
    ps = {"id": "virtual_gs", "type": "powerstation", "backing": "virtual", "role": "single_use"}
    appliance = {"id": "geschirrspueler", "mode": "reserve", "powerstation_id": "virtual_gs"}
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [ps])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    monkeypatch.setattr(live, "appliance_run_signal_kind", lambda *a, **k: live.SIGNAL_DIGITAL)
    later = _T0 + timedelta(minutes=80)
    assert live.release_virtual_reserves_on_appliance_start(now=later) == []
    assert _slot(store, 150)["state"] == store.STATE_DISCHARGING


def test_a_reserve_released_before_the_update_keeps_its_run(store) -> None:
    """Deploy during a run: the stored entry has no run stamp yet; the run counts from now."""
    states = store.load_reserve_states()
    entry = states["virtual_gs"]
    entry["state"] = store.STATE_DISCHARGING
    entry["trigger_active"] = True
    entry["stored_kwh"] = 0.4
    store.save_reserve_states(states)
    entry = _slot(store, 15)
    assert entry["state"] == store.STATE_DISCHARGING
    assert entry["stored_kwh"] == pytest.approx(0.4)
    assert _slot(store, 15 + 91)["state"] == store.STATE_EMPTY


def _wait_loop(store, monkeypatch, minutes: float) -> list[str]:
    from optimizer import powerstation_live as live

    ps = {"id": "virtual_gs", "type": "powerstation", "backing": "virtual", "role": "single_use"}
    appliance = {"id": "geschirrspueler", "mode": "reserve", "powerstation_id": "virtual_gs"}
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [ps])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    monkeypatch.setattr(live, "appliance_run_signal_kind", lambda *a, **k: live.SIGNAL_DIGITAL)
    return live.release_virtual_reserves_on_appliance_start(now=_T0 + timedelta(minutes=minutes))


def test_the_wait_loop_does_not_revive_a_run_past_its_gap(store, monkeypatch) -> None:
    """A late cycle has not booked the run empty yet; a signal after the gap is a new program."""
    store.set_trigger("virtual_gs", active=True, now=_T0)
    assert _wait_loop(store, monkeypatch, 95) == []
    assert store.load_reserve_states()["virtual_gs"]["run_signal_at"] == _T0.isoformat()
    assert _slot(store, 96)["state"] == store.STATE_EMPTY


def test_the_wait_loop_keeps_a_fresh_stamp_without_writing(store, monkeypatch) -> None:
    store.set_trigger("virtual_gs", active=True, now=_T0)
    _wait_loop(store, monkeypatch, 0.5)
    assert store.load_reserve_states()["virtual_gs"]["run_signal_at"] == _T0.isoformat()
    _wait_loop(store, monkeypatch, 2)
    later = (_T0 + timedelta(minutes=2)).isoformat()
    assert store.load_reserve_states()["virtual_gs"]["run_signal_at"] == later
