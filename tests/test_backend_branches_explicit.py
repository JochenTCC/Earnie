"""Every EHAL path names its backend: an unknown one raises instead of running as Loxone."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import config
from integrations import ehal_live, ehal_live_release, ehal_write_probes, ev_assignment_live
from integrations.ehal_live import UnknownBackendError
from integrations.loxone_status_json import build_loxone_status_payload
from live_cycle import writes as cycle_writes
from runtime_store import power_interval_sampler
from runtime_store.push_signal_state import silent_power_is_zero

BATTERY = {"id": "house", "max_charge_power_kw": 5.0, "max_discharge_power_kw": 5.0}


@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.delenv("EARNIE_SKIP_SAFE_SETPOINTS_ON_START", raising=False)
    real_get = config.get
    state = SimpleNamespace(name="some_new_hub")
    monkeypatch.setattr(
        config,
        "get",
        lambda key, *a, **kw: state.name if key == "EHAL_BACKEND" else real_get(key, *a, **kw),
    )
    monkeypatch.setattr(config, "is_loxone_silent_mode", lambda: False)
    monkeypatch.setattr(config, "get_battery_params", lambda: dict(BATTERY))

    def loxone_write(*_a, **_kw):
        pytest.fail("ran the Loxone path")

    for name in (
        "write_huawei_modbus_states",
        "write_flexible_consumer_states",
        "publish_setpoint_traced",
    ):
        monkeypatch.setattr(ehal_live, name, loxone_write)
    return state


def _control():
    return SimpleNamespace(export_cap=None)


UNKNOWN_BACKEND_CALLS = {
    "adapter": lambda: ehal_live.get_adapter(),
    "network_label": lambda: ehal_live.network_backend_label(),
    "startup": lambda: ehal_live.push_safe_setpoints_on_startup(),
    "status_json": lambda: build_loxone_status_payload(now_ts=1.0),
    "release_limits": lambda: ehal_live_release._release_battery_limits(export=False),
    "release_neutral": lambda: ehal_live_release._neutral_battery_value(
        "set_ess_charge_power_limit", BATTERY
    ),
    "soc_address": lambda: ehal_live._soc_address_for_battery(BATTERY),
    "soc_read": lambda: ehal_live._read_soc_from_address("ess.house.sens_ess_soc"),
    "battery_power": lambda: ehal_live.read_ess_power_w(BATTERY),
    "scoped_pv": lambda: ehal_live.collect_scoped_pv_live_w(),
    "probe_entity": lambda: ehal_write_probes._write_entity_scoped_probes({}),
    "probe_flex": lambda: ehal_write_probes._write_flex_enable_probes({}),
    "probe_evcs": lambda: ehal_write_probes._write_evcs_probes({}),
    "charger_adapter": lambda: ev_assignment_live._charger_adapter(),
    "dispatch": lambda: cycle_writes.dispatch_setpoints(_control(), None, None, []),
    "energy": lambda: power_interval_sampler._default_read_energy(),
    "silent_zero": lambda: silent_power_is_zero(),
}


@pytest.mark.parametrize("call", UNKNOWN_BACKEND_CALLS.values(), ids=UNKNOWN_BACKEND_CALLS.keys())
def test_unknown_backend_raises(backend, call) -> None:
    with pytest.raises(UnknownBackendError):
        call()


@pytest.mark.parametrize(
    ("name", "loxone", "network", "ehal_push"),
    [
        ("", True, False, False),
        ("loxone", True, False, False),
        ("ha", False, True, True),
        ("openems", False, True, False),
    ],
)
def test_predicates_of_the_known_backends(backend, name, loxone, network, ehal_push) -> None:
    backend.name = name
    assert ehal_live.is_loxone_backend() is loxone
    assert ehal_live.is_ehal_network_backend() is network
    assert ehal_live.is_ehal_push_backend() is ehal_push


def test_battery_limits_are_released_in_the_unit_of_the_backend(backend) -> None:
    kind = "set_ess_charge_power_limit"
    backend.name = "ha"
    assert ehal_live_release._neutral_battery_value(kind, BATTERY) == pytest.approx(5000.0)
    backend.name = "loxone"
    assert ehal_live_release._neutral_battery_value(kind, BATTERY) == pytest.approx(5.0)
