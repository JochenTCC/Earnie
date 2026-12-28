"""Regression tests: a physical powerstation as appliance reserve was charged without end.

Found in the December 2026 review and in the lab test of 2026-12-26.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

T0 = datetime(2026, 10, 15, 2, 0, tzinfo=timezone.utc)
PACK = {
    "id": "ps",
    "type": "powerstation",
    "backing": "physical",
    "role": "single_use",
    "battery_capacity_kwh": 2.0,
    "battery_min_soc": 10.0,
    "battery_max_soc": 100.0,
    "battery_max_charge_power_kw": 1.2,
}


@pytest.fixture
def pack_setup(tmp_path, monkeypatch):
    """Reserve ``ps`` for a 1 kWh washing machine; ``values`` are the mapped signals."""
    from integrations import ehal_live
    from optimizer import powerstation_live as live
    from runtime_store import powerstation_reserves as store

    values: dict[str, float | None] = {}
    appliance = {"id": "wm", "mode": "reserve", "powerstation_id": "ps", "default_power_kw": 0.5}
    appliance["default_runtime_h"] = 2.0
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [PACK])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    monkeypatch.setattr(live, "_binding_for_ps", lambda _id, kind: kind if kind in values else "")
    monkeypatch.setattr(ehal_live, "read_mapped_ess_soc", lambda _ps: values["sens_ess_soc"], raising=False)
    monkeypatch.setattr(ehal_live, "read_ess_power_w", lambda _ps: values["sens_ess_power"], raising=False)
    return values, live, store


@pytest.fixture
def pack(pack_setup):
    values, live, store = pack_setup

    def cycle(now=T0, telemetry=None):
        reserves = live.load_cycle_reserves(telemetry, absent_active=False)
        charge = live.physical_charge_setpoints_kw(reserves)["ps"]
        live.advance_physical_reserves(reserves, dt_h=0.25, sent_ids={"ps"}, now=now)
        return reserves[0]["state"], charge

    return values, cycle, store


def test_the_live_cycle_stops_charging_at_the_target(pack_setup, monkeypatch):
    """Whole ``main.main()`` cycles: 1 kWh at 1.2 kW takes four quarter hours."""
    import main as main_module
    from optimizer.run_trigger import TRIGGER_QUARTER_HOUR
    from tests.main_run_harness import patch_main_run

    _values, live, _store = pack_setup
    patch_main_run(monkeypatch, silent=True)
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)
    sent: list[float] = []
    monkeypatch.setattr(
        live, "write_cycle_powerstation_setpoints", lambda charge, _src: sent.append(charge["ps"]) or []
    )
    monkeypatch.setattr(live, "powerstations_with_charge_sent", lambda: {"ps"})
    for _ in range(6):
        main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)
    assert sent == [1.2, 1.2, 1.2, 1.2, 0.0, 0.0]


def test_an_extra_run_books_no_energy(pack_setup, monkeypatch):
    """The regular run of the quarter hour has booked the slot already."""
    import main as main_module
    from optimizer.run_trigger import TRIGGER_QUARTER_HOUR, TRIGGER_RESERVE_RELEASE
    from tests.main_run_harness import patch_main_run

    _values, live, store = pack_setup
    patch_main_run(monkeypatch, silent=True)
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)
    monkeypatch.setattr(live, "write_cycle_powerstation_setpoints", lambda *_a: [])
    monkeypatch.setattr(live, "powerstations_with_charge_sent", lambda: {"ps"})
    main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)
    main_module.main(run_trigger=TRIGGER_RESERVE_RELEASE)
    assert store.load_reserve_states()["ps"]["stored_kwh"] == pytest.approx(0.3)


def test_a_pack_without_soc_is_full_after_the_energy_was_sent(pack):
    _values, cycle, _store = pack
    seen = [cycle() for _ in range(5)]
    assert seen == [("empty", 1.2), ("charging", 1.2), ("charging", 1.2), ("charging", 1.2), ("standby", 0.0)]


def test_the_own_soc_of_the_pack_decides(pack):
    values, cycle, _store = pack
    for soc, expected in ((30.0, 1.2), (30.0, 1.2), (59.0, 1.2), (60.0, 0.0), (58.0, 0.0), (50.0, 1.2)):
        values["sens_ess_soc"] = soc
        assert cycle()[1] == expected, f"SoC {soc}"
    values["sens_ess_soc"] = None
    assert cycle()[1] == 1.2, "no value: starts from the last known energy"


def test_a_mapped_soc_without_a_value_does_not_charge_without_end(pack, caplog):
    values, cycle, _store = pack
    values["sens_ess_soc"] = None
    seen = [cycle() for _ in range(5)]
    assert seen == [("empty", 1.2), ("charging", 1.2), ("charging", 1.2), ("charging", 1.2), ("standby", 0.0)]
    assert "ess.ps.sens_ess_soc) ohne Wert" in caplog.text


def test_a_soc_that_arrives_again_replaces_the_calculated_level(pack):
    values, cycle, _store = pack
    values["sens_ess_soc"] = 40.0
    cycle()
    values["sens_ess_soc"] = None
    assert cycle() == ("charging", 1.2)  # 0.6 kWh + 0.3 kWh sent
    values["sens_ess_soc"] = 40.0
    assert cycle() == ("charging", 1.2)
    values["sens_ess_soc"] = None
    assert [cycle()[1] for _ in range(3)] == [1.2, 1.2, 0.0], "0.6 kWh again, not 0.9"


def test_the_run_ends_and_the_pack_is_refilled(pack):
    _values, cycle, store = pack
    store.save_reserve_states({"ps": store.default_state(1.0)})
    store.set_trigger("ps", active=True, now=T0)
    assert cycle(T0 + timedelta(minutes=30)) == ("discharging", 0.0)
    cycle(T0 + timedelta(minutes=91))
    assert cycle(T0 + timedelta(minutes=92)) == ("empty", 1.2)


@pytest.mark.parametrize(
    ("watt", "state"), [(30.0, "empty"), (-400.0, "empty"), (None, "empty"), (400.0, "discharging")]
)
def test_the_output_of_the_pack_releases_the_reserve(pack, watt, state):
    values, cycle, _store = pack
    values["sens_ess_power"] = watt
    assert cycle()[0] == state


def test_the_power_comes_from_the_push_inbox_in_watt(monkeypatch):
    from integrations import ehal_live

    seen = []
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(
        ehal_live.loxone_client,
        "fetch_loxone_generic_value",
        lambda address: seen.append(address) or 0.4,
    )
    assert ehal_live.read_ess_power_w({"id": "ps"}) == pytest.approx(400.0)
    assert seen == ["ess.ps.sens_ess_power"]


def test_a_target_as_large_as_the_pack_does_not_switch_the_charger_with_every_soc_step(pack_setup, pack, monkeypatch):
    """2 kWh target, 1.8 kWh above the minimum SoC: full at 100 %, refilled below 97 %."""
    values, cycle, _store = pack
    appliance = {**pack_setup[1]._reserve_appliances()[0], "default_runtime_h": 4.0}
    monkeypatch.setattr(pack_setup[1], "_reserve_appliances", lambda report=None: [appliance])
    for soc, expected in ((99.0, 1.2), (100.0, 0.0), (99.0, 0.0), (97.0, 0.0), (96.0, 1.2), (99.0, 1.2)):
        values["sens_ess_soc"] = soc
        assert cycle()[1] == expected, f"SoC {soc}"
