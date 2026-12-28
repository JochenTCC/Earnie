"""Every setpoint of the Schreibtest reaches the broker in EHAL units; failures are reported by full ID."""
from __future__ import annotations

import pytest

import config
from ehal import validate_write_error
from ehal.qualified_ids import field_kind
from integrations import ehal_live, ehal_transport
from integrations import ehal_write_test as ewt
from integrations.ehal_write import clear_published_for_tests, load_published
from integrations.ehal_write_test_soft_fields import MIN_SOC_KIND
from integrations.ha_adapter import HaAdapter, HaConfig
from integrations.ha_adapter_write import EVCS_MODE_VALUES
from integrations.mqtt_adapter import MqttAdapter
from integrations.mqtt_contract import format_setpoint
from tests.test_mqtt_setpoints import broker, plant, service  # noqa: F401
from tests.test_write_test_all_fields_regression import ALL_WRITE_FIELDS, _heat_pump

VALUES = {
    "set_ess_mode": 1, "set_ess_active_power": -150.0, "set_ess_charge_power_limit": 4200.0,
    "set_ess_discharge_power_limit": 3100.5, "set_ess_target_soc": 80.0, "set_ess_source_select": 1,
    "set_inv_ac_power_limit": 3000.0, "set_evcs_max_current": 6.0, "set_evcs_mode": "now",
    "set_grid_export_power_limit": 4000.0, "set_enable": 1, "set_sg_ready_state": 3,
    "set_temperature_heat_storage_target": 47.0, "set_temperature_room_offset": -0.5,
}
SENDABLE = tuple(field for field in ALL_WRITE_FIELDS if field_kind(field) != MIN_SOC_KIND)
EV = {
    "id": "car", "type": "ev", "nominal_power_kw": 11.0, "wallbox_id": "box", "voltage_v": 230, "phases": 3,
}


def _cfg(fields=ALL_WRITE_FIELDS) -> HaConfig:
    keys = {field_kind(f) if f.startswith("grid.") else f: f for f in fields}
    return HaConfig(
        base_url="", token="", adapter_id="mqtt-home", entities=dict.fromkeys(keys, ""),
        setpoint_qids=keys, live_battery_id="house",
    )


@pytest.fixture
def wired(service, monkeypatch):  # noqa: F811
    adapter = MqttAdapter(_cfg())
    monkeypatch.setattr(ehal_live, "get_mqtt_adapter", lambda: adapter)
    monkeypatch.setattr(config, "is_silent_mode", lambda: False)
    monkeypatch.setattr(config, "awaits_mqtt_confirmation", lambda: False)
    monkeypatch.setattr(ehal_live, "live_charger_consumers", lambda: [EV])
    monkeypatch.setattr("ehal.qualified_ids.charger_id_of_ev", lambda _ev: "box")
    monkeypatch.setattr("settings.ev_power.ev_nominal_power_conversion", lambda _ev: (230.0, 3))
    monkeypatch.setattr("integrations.ehal_debug_mapping._all_live_consumers", lambda: [_heat_pump()])
    monkeypatch.setattr(ehal_live, "fetch_heat_feedback", lambda *_a, **_k: {})
    service.start()
    monkeypatch.setattr(ehal_transport, "_link", service.link)
    return service


def _write(values: dict):
    return ewt.write_probes(values, force_ess_active=True, max_power_kw=5.0, ev_nominal_a=16.0)[0]


def test_every_field_of_the_schreibtest_arrives_in_ehal_units(wired):
    values = {field: VALUES[field_kind(field)] for field in SENDABLE}
    assert _write(values) is None
    wired.settled()
    expected = {
        field: format_setpoint(float(EVCS_MODE_VALUES.get(value, value) if isinstance(value, str) else value))
        for field, value in values.items()
    }
    assert dict(wired.got()) == expected
    for field, value in values.items():
        assert ewt.read_back(field) == (pytest.approx(value) if not isinstance(value, str) else value), field


def test_the_roundtrip_passes_only_when_the_broker_confirms(wired, broker):  # noqa: F811
    field = "ess.house.set_ess_charge_power_limit"
    result = ewt.roundtrip(field, 4200.0, wait_s=1.0, restore=False, max_power_kw=5.0)
    assert result.status is ewt.RoundtripStatus.PASS
    broker.confirms = False
    result = ewt.roundtrip(field, 4100.0, wait_s=0.5, restore=False, max_power_kw=5.0)
    assert result.status is ewt.RoundtripStatus.PARTIAL and "Broker" in result.message


def test_undelivered_setpoints_are_errors_in_every_cycle_also_flex(wired, broker, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    broker.stop()
    from tests.test_mqtt_setpoints import _until

    _until(lambda: ehal_transport.setpoint_link_error() is not None)
    enable = "heatpump.waermepumpe.set_enable"
    row = SimpleNamespace(io_name="Rod_En", qualified_id=enable, value=1.0, success=True, written_at="t")
    monkeypatch.setattr(ehal_live, "write_flexible_consumer_enables", lambda *_a, **_k: [row])
    for _cycle in range(2):
        ehal_live.clear_write_error()
        error = _write({"ess.house.set_ess_charge_power_limit": 4000.0})
        assert error is not None and "MQTT-Broker" in error["message"]
        ehal_live.clear_write_error()
        records = ehal_live.write_flex_enables_for_ha({})
        assert [(r["field"], r["success"]) for r in records] == [(enable, False)]
        assert ehal_live.flex_write_error(records)["failed_fields"] == ["set_enable"]
        assert ehal_live.load_write_error() is not None


@pytest.mark.parametrize("field", ALL_WRITE_FIELDS)
def test_a_failed_setpoint_with_a_full_id_is_reported_on_ha(field):
    clear_published_for_tests()
    adapter = HaAdapter(_cfg(fields=()))
    error = adapter.write_mapped_fields({field: 1.0})
    assert error["failed_fields"] == [field]
    assert validate_write_error(dict(error)) == error
    assert load_published() == {}


@pytest.mark.parametrize("name", ["get_ess_soc", "ess.house", "SET_ESS_MODE", ""])
def test_the_error_report_still_refuses_names_that_are_no_setpoint(name):
    from ehal.validate import EhalValidationError

    with pytest.raises(EhalValidationError):
        validate_write_error(
            {"schema_version": 4, "ts": "t", "adapter_id": "a", "failed_fields": [name],
             "message": "m", "retryable": True}
        )


def test_a_kept_loxone_name_gives_a_valid_error_report(wired, broker, monkeypatch):  # noqa: F811
    from tests.test_mqtt_setpoints import _until

    broker.stop()
    _until(lambda: ehal_transport.setpoint_link_error() is not None)
    rod = {"id": "rod", "name": "Rod", "type": "heating_rod", "ehal_bindings": {"heating_rod.rod.set_enable": "Rod_En"}}
    monkeypatch.setattr(config, "get_flexible_consumers", lambda **_kw: [rod])
    records = ehal_live.write_flex_enables_for_ha({"rod": 1.0})
    assert [field_kind(row["field"]) for row in records] == ["set_enable"]
    assert "Rod_En" not in str(records)
    assert ehal_live.flex_write_error(records)["failed_fields"] == ["set_enable"]


def test_shadow_mode_stores_no_error_for_blocked_flex_setpoints(wired, monkeypatch):
    ehal_live.clear_write_error()
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    rows = [{"field": "heatpump.wp.set_enable", "value": 1.0, "success": False, "written_at": "t",
             "message": "EHAL publish rejected"}]
    assert ehal_live.flex_write_error(rows) is None
    assert ehal_live.load_write_error() is None


def test_the_flex_error_keeps_the_fields_that_failed_before(wired):
    before = {"failed_fields": ["ess.house.set_ess_mode"]}
    rows = [{"field": "heatpump.wp.set_enable", "value": 1.0, "success": False, "written_at": "t", "message": "m"}]
    error = ehal_live.flex_write_error(rows, (before, None))
    assert error["failed_fields"] == ["ess.house.set_ess_mode", "set_enable"]
    assert ehal_live.load_write_error() == error


def test_an_error_file_opened_by_the_ui_does_not_end_the_cycle(monkeypatch):
    import os

    real, refused = os.replace, []

    def held_open(source, target):
        if not refused:
            refused.append(target)
            raise PermissionError(13, "open in the UI")
        real(source, target)

    monkeypatch.setattr(os, "replace", held_open)
    error = {"schema_version": 4, "ts": "2026-12-27T10:00:00+00:00", "adapter_id": "a",
             "failed_fields": ["set_ess_mode"], "message": "m", "retryable": True}
    ehal_live.persist_write_error(error)
    assert refused and ehal_live.load_write_error() == error
