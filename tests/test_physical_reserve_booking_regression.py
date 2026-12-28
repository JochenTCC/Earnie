"""Regression: a powerstation without SoC counted as charged although nothing was sent.

Whole ``main.main()`` cycles in Silent mode, after a failed write and in Shadow mode.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import main as main_module
from integrations import ehal_live
from integrations.loxone_comm_trace import LoxoneWriteRecord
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
APPLIANCE = {
    "id": "wm",
    "mode": "reserve",
    "powerstation_id": "ps",
    "default_power_kw": 0.5,
    "default_runtime_h": 2.0,
}


@pytest.fixture(autouse=True)
def _reserve(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [PACK])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [APPLIANCE])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})


def _run_cycle(monkeypatch, *, silent: bool) -> dict:
    patch_main_run(monkeypatch, silent=silent)
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)
    monkeypatch.setattr(ehal_live, "persist_write_error", lambda _error: None)
    for name in (
        "write_ess_setpoints_from_control",
        "write_evcs_max_current_from_consumers",
        "write_inv_ac_limits_from_plan",
    ):
        monkeypatch.setattr(ehal_live, name, lambda *_a, **_kw: (None, []))
    main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)
    return store.load_reserve_states()["ps"]


def _backend(monkeypatch, name: str) -> None:
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: name == "ha")
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: name == "ha")


def _loxone_write(monkeypatch, *, success: bool) -> None:
    def write(qualified_id, value, *, io_name=""):
        return LoxoneWriteRecord(io_name, value, success, "2026-12-28T10:00:00")

    monkeypatch.setattr(ehal_live, "publish_setpoint_traced", write)


def _ha_adapter(monkeypatch, *, failed: list[str]) -> None:
    adapter = SimpleNamespace(
        cfg=SimpleNamespace(entities={CHARGE: ""}, adapter_id="ha"),
        write_mapped_fields=lambda _fields: {"failed_fields": failed} if failed else None,
    )
    monkeypatch.setattr(ehal_live, "get_ha_adapter", lambda: adapter)


def test_silent_mode_books_no_energy(monkeypatch):
    _backend(monkeypatch, "loxone")
    assert _run_cycle(monkeypatch, silent=True)["stored_kwh"] == 0.0


def test_silent_mode_after_a_live_cycle_books_nothing_more(monkeypatch):
    _backend(monkeypatch, "loxone")
    _loxone_write(monkeypatch, success=True)
    assert _run_cycle(monkeypatch, silent=False)["stored_kwh"] == pytest.approx(0.3)
    assert _run_cycle(monkeypatch, silent=True)["stored_kwh"] == pytest.approx(0.3)


def test_silent_mode_still_ends_a_finished_run(monkeypatch):
    _backend(monkeypatch, "loxone")
    state = store.default_state(1.0)
    ended = datetime.now(timezone.utc) - timedelta(hours=3)
    state.update(state="discharging", stored_kwh=0.4, trigger_active=True, run_signal_at=ended.isoformat())
    store.save_reserve_states({"ps": state})
    after = _run_cycle(monkeypatch, silent=True)
    assert (after["state"], after["stored_kwh"], after["trigger_active"]) == ("empty", 0.0, False)


@pytest.mark.parametrize(("success", "stored"), [(True, 0.3), (False, 0.0)])
def test_only_a_successful_write_is_booked_on_loxone(monkeypatch, success, stored):
    _backend(monkeypatch, "loxone")
    _loxone_write(monkeypatch, success=success)
    assert _run_cycle(monkeypatch, silent=False)["stored_kwh"] == pytest.approx(stored)


@pytest.mark.parametrize(("failed", "stored"), [([], 0.3), ([CHARGE], 0.0)])
def test_only_a_successful_write_is_booked_on_home_assistant(monkeypatch, failed, stored):
    _backend(monkeypatch, "ha")
    _ha_adapter(monkeypatch, failed=failed)
    assert _run_cycle(monkeypatch, silent=False)["stored_kwh"] == pytest.approx(stored)


@pytest.mark.parametrize("backend", ["loxone", "ha"])
def test_shadow_books_what_it_would_send(monkeypatch, backend):
    from runtime_store.shadow import mode

    _backend(monkeypatch, backend)
    _ha_adapter(monkeypatch, failed=[CHARGE])
    _loxone_write(monkeypatch, success=False)
    monkeypatch.setattr(mode, "is_shadow_mode", lambda: True)
    assert _run_cycle(monkeypatch, silent=True)["stored_kwh"] == pytest.approx(0.3)
