"""Absent mode suspends the virtual powerstation reserves (no floor, refill or release check)."""
from __future__ import annotations

import pytest

_APPLIANCES = [
    {
        "id": "waschmaschine",
        "mode": "reserve",
        "powerstation_id": "vps",
        "default_power_kw": 2.0,
        "default_runtime_h": 1.0,
    },
    {
        "id": "trockner",
        "mode": "reserve",
        "powerstation_id": "pps",
        "default_power_kw": 1.0,
        "default_runtime_h": 1.0,
    },
]
_POWERSTATIONS = [
    {
        "id": "vps",
        "type": "powerstation",
        "backing": "virtual",
        "role": "single_use",
        "battery_capacity_kwh": 5.0,
    },
    {
        "id": "pps",
        "type": "powerstation",
        "backing": "physical",
        "role": "single_use",
        "battery_capacity_kwh": 2.0,
        "battery_max_charge_power_kw": 0.5,
    },
]


@pytest.fixture
def store(tmp_path, monkeypatch):
    from optimizer import powerstation_live
    from optimizer.powerstation_reserve import collect_active_reserves
    from runtime_store import powerstation_reserves as store

    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    monkeypatch.setattr(
        powerstation_live,
        "load_active_reserves",
        lambda: collect_active_reserves(appliances=_APPLIANCES, powerstations=_POWERSTATIONS),
    )
    monkeypatch.setattr(powerstation_live, "_consumers_by_id", lambda *a, **k: {})
    return store


def _seed_full_virtual(store) -> None:
    states = store.load_reserve_states()
    entry = store.get_or_init_state(states, "vps", target_kwh=2.0)
    entry["state"] = store.STATE_STANDBY
    entry["stored_kwh"] = 2.0
    entry["fill_basis_price"] = 12.0
    entry["fill_basis_at"] = "2026-12-03T02:00:00+00:00"
    store.clear_refill_opened(entry)
    store.save_reserve_states(states)


def test_absent_cycle_drops_virtual_reserve_and_books_it_empty(store):
    from optimizer.powerstation_live import apply_reserves_to_battery_params, load_cycle_reserves
    from optimizer.reserve_price_floor import RESERVE_KWH_KEY

    _seed_full_virtual(store)
    reserves = load_cycle_reserves(None, absent_active=True)

    assert [r["powerstation_id"] for r in reserves] == ["pps"]
    entry = store.load_reserve_states()["vps"]
    assert entry["state"] == store.STATE_EMPTY
    assert entry["stored_kwh"] == 0.0
    assert entry["fill_basis_price"] is None and entry["fill_basis_at"] is None
    params = apply_reserves_to_battery_params({"capacity_kwh": 15.0, "min_soc": 5.0}, reserves)
    assert RESERVE_KWH_KEY not in params


def test_absent_cycle_ignores_an_appliance_start(store):
    """A run signal during the absence latches nothing (no release, no discharge booking)."""
    from optimizer.powerstation_live import load_cycle_reserves

    _seed_full_virtual(store)
    reserves = load_cycle_reserves(
        {"consumer.waschmaschine.sens_consumer_active": 1.0}, absent_active=True
    )

    assert "vps" not in {r["powerstation_id"] for r in reserves}
    entry = store.load_reserve_states()["vps"]
    assert entry["trigger_active"] is False
    assert entry["state"] == store.STATE_EMPTY


def test_absence_during_an_appliance_run_ends_the_release(store):
    """A reserve released mid-run when the absence starts leaves no latch behind."""
    from optimizer.powerstation_live import load_cycle_reserves

    _seed_full_virtual(store)
    store.set_trigger("vps", active=True)
    entry = store.load_reserve_states()["vps"]
    assert entry["state"] == store.STATE_DISCHARGING and entry["run_signal_at"]

    load_cycle_reserves(None, absent_active=True)

    entry = store.load_reserve_states()["vps"]
    assert entry["state"] == store.STATE_EMPTY
    assert entry["trigger_active"] is False
    assert entry["run_signal_at"] is None
    assert entry["stored_kwh"] == 0.0


def test_present_cycle_keeps_the_virtual_reserve(store):
    from optimizer.powerstation_live import load_cycle_reserves

    _seed_full_virtual(store)
    reserves = load_cycle_reserves(None, absent_active=False)

    vps = next(r for r in reserves if r["powerstation_id"] == "vps")
    assert vps["state"] == store.STATE_STANDBY
    assert vps["protected_kwh"] == pytest.approx(2.0)


def test_suspended_reserve_is_written_once(store, monkeypatch):
    """Later absent cycles do not rewrite the reserve file (load stamps the refill clock)."""
    from optimizer.powerstation_live import load_cycle_reserves

    _seed_full_virtual(store)
    load_cycle_reserves(None, absent_active=True)
    writes: list[dict] = []
    real_save = store.save_reserve_states

    def counting_save(states):
        writes.append(states)
        real_save(states)

    monkeypatch.setattr(store, "save_reserve_states", counting_save)
    assert store.suspend_reserve("vps") is False
    assert writes == []


def test_reserve_refills_after_the_absence(store):
    from optimizer.powerstation_live import load_cycle_reserves

    _seed_full_virtual(store)
    load_cycle_reserves(None, absent_active=True)
    reserves = load_cycle_reserves(None, absent_active=False)

    vps = next(r for r in reserves if r["powerstation_id"] == "vps")
    assert vps["state"] == store.STATE_EMPTY
    assert vps["asap_charge_kwh"] == pytest.approx(2.0)


def test_startup_during_absence_writes_no_reserve_hold(store, tmp_path, monkeypatch):
    """A restart in the absence must not put the reserve hold back on the device."""
    from integrations import ehal_live_ess_min_soc as mod
    from runtime_store import ess_min_soc_state

    monkeypatch.setattr(
        ess_min_soc_state, "_path", lambda: str(tmp_path / "ess_min_soc_state.json")
    )
    monkeypatch.setattr(mod, "channel_binding", lambda: "ess.house.set_ess_min_soc")
    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: 40.0)
    monkeypatch.setattr(
        mod.live.config,
        "get_battery_params",
        lambda: {"id": "house", "capacity_kwh": 15.0, "min_soc": 5.0, "max_soc": 100.0},
    )
    seen: list[list[dict]] = []

    def fake_plan_cycle(battery_params, reserves, soc, **kwargs):
        seen.append(list(reserves))
        return None

    monkeypatch.setattr(mod, "plan_cycle", fake_plan_cycle)
    monkeypatch.setattr(
        "optimizer.absent_mode.resolve_absent_status", lambda *a, **k: {"effective": True}
    )
    _seed_full_virtual(store)

    mod.plan_startup_cycle()

    assert [r["powerstation_id"] for r in seen[0]] == ["pps"]
