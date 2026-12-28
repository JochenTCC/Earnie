"""Regression: charge and booking of a physical powerstation as appliance reserve."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import main as main_module
from integrations import ehal_live
from integrations.loxone_comm_trace import LoxoneWriteRecord
from live_cycle.context import SetpointWrites
from optimizer import powerstation_live as live
from optimizer.run_trigger import TRIGGER_QUARTER_HOUR
from runtime_store import powerstation_reserves as store
from tests.main_run_harness import patch_main_run

CHARGE = "ess.ps.set_ess_charge_power_limit"
PACK = {
    "id": "ps",
    "type": "powerstation",
    "backing": "physical",
    "role": "single_use",
    "battery_capacity_kwh": 2.0,
    "battery_min_soc": 10.0,
    "battery_max_soc": 100.0,
    "battery_max_charge_power_kw": 1.2,
    "ehal_bindings": {"set_ess_charge_power_limit": ""},
}


@pytest.fixture
def reserve(tmp_path, monkeypatch):
    appliance = {
        "id": "wm",
        "mode": "reserve",
        "powerstation_id": "ps",
        "default_power_kw": 0.5,
        "default_runtime_h": 2.0,
    }
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [PACK])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    return appliance


def test_a_target_as_large_as_the_pack_does_not_switch_the_charger_with_every_soc_step(reserve):
    reserve["default_runtime_h"] = 4.0
    for soc, expected in ((99.0, 1.2), (100.0, 0.0), (99.0, 0.0), (97.0, 0.0), (96.0, 1.2), (99.0, 1.2)):
        live.load_active_reserves()
        live.set_physical_stored_energy("ps", PACK, soc)
        charge = live.physical_charge_setpoints_kw(live.load_active_reserves())["ps"]
        assert charge == expected, f"SoC {soc}"


def _run_cycle(monkeypatch, *, silent: bool) -> float:
    patch_main_run(monkeypatch, silent=silent)
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)
    monkeypatch.setattr(main_module.optimizer, "hours_to_book", lambda: 0.25)
    monkeypatch.setattr(main_module, "dispatch_setpoints", lambda *_a: SetpointWrites(None, None))
    monkeypatch.setattr(ehal_live, "persist_write_error", lambda _error: None)
    main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)
    return store.load_reserve_states()["ps"]["stored_kwh"]


def _backend(monkeypatch, name: str) -> None:
    for backend in ("ha", "mqtt", "openems"):
        monkeypatch.setattr(ehal_live, f"is_{backend}_backend", lambda b=backend: b == name)
    monkeypatch.setattr(ehal_live, "require_loxone_backend", lambda: None)


def _loxone_write(success: bool):
    def write(qualified_id, value, *, io_name=""):
        return LoxoneWriteRecord(io_name, value, success, "2026-12-28T10:00:00", qualified_id)

    return write


def test_silent_mode_books_no_energy(reserve, monkeypatch):
    _backend(monkeypatch, "loxone")
    assert _run_cycle(monkeypatch, silent=True) == 0.0


@pytest.mark.parametrize(("success", "stored"), [(True, 0.3), (False, 0.0)])
def test_only_a_successful_write_is_booked_on_loxone(reserve, monkeypatch, success, stored):
    _backend(monkeypatch, "loxone")
    monkeypatch.setattr(ehal_live, "publish_setpoint_traced", _loxone_write(success))
    assert _run_cycle(monkeypatch, silent=False) == pytest.approx(stored)


def _ha_adapter(monkeypatch, *, failed: list[str]) -> None:
    adapter = SimpleNamespace(
        cfg=SimpleNamespace(entities={CHARGE: ""}, adapter_id="ha"),
        write_mapped_fields=lambda _fields: {"failed_fields": failed} if failed else None,
    )
    monkeypatch.setattr(ehal_live, "get_push_adapter", lambda: adapter)


@pytest.mark.parametrize(("failed", "stored"), [([], 0.3), ([CHARGE], 0.0)])
def test_only_a_successful_write_is_booked_on_home_assistant(reserve, monkeypatch, failed, stored):
    _backend(monkeypatch, "ha")
    _ha_adapter(monkeypatch, failed=failed)
    assert _run_cycle(monkeypatch, silent=False) == pytest.approx(stored)


@pytest.mark.parametrize("backend", ["loxone", "ha"])
def test_shadow_books_what_it_would_send(reserve, monkeypatch, backend):
    from runtime_store.shadow import mode

    _backend(monkeypatch, backend)
    _ha_adapter(monkeypatch, failed=[CHARGE])
    monkeypatch.setattr(mode, "is_shadow_mode", lambda: True)
    monkeypatch.setattr(ehal_live, "publish_setpoint_traced", _loxone_write(False))
    assert _run_cycle(monkeypatch, silent=True) == pytest.approx(0.3)
