"""Unit tests for OpenEMS REST → EHAL adapter (mocked HTTP)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from integrations.openems_adapter import (
    OpenemsAdapter,
    OpenemsConfig,
    ehal_charge_limit_to_openems,
    ehal_discharge_limit_to_openems,
    evcs_amps_to_watts,
    openems_grid_to_ehal_w,
)


def _cfg(**kwargs) -> OpenemsConfig:
    base = dict(
        base_url="http://edge:8084",
        username="x",
        password="admin",
        adapter_id="openems-lab",
    )
    base.update(kwargs)
    return OpenemsConfig(**base)


def _ok_response(value):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"value": value}
    return response


def test_grid_keeps_the_sign():
    # OpenEMS sell-to-grid is negative, like EHAL export.
    assert openems_grid_to_ehal_w(-77) == -77.0
    assert openems_grid_to_ehal_w(50) == 50.0


def test_ess_limit_mapping():
    assert ehal_charge_limit_to_openems(2000) == -2000.0
    assert ehal_discharge_limit_to_openems(1500) == 1500.0


def test_evcs_amps_to_watts():
    assert evcs_amps_to_watts(16, voltage_v=230, phases=1) == pytest.approx(3680.0)
    assert evcs_amps_to_watts(16, voltage_v=230, phases=3) == pytest.approx(11040.0)


@patch("integrations.openems_adapter.requests.get")
def test_read_telemetry_normalizes(get_mock):
    def _get(url, **_kwargs):
        response = MagicMock()
        response.status_code = 200
        if "GridActivePower" in url:
            response.json.return_value = {"value": -100}
        elif "ProductionActivePower" in url:
            response.json.return_value = {"value": 500}
        elif "/Soc" in url or url.endswith("Soc"):
            response.json.return_value = {"value": 55}
        elif "evcs0" in url and "ActivePower" in url:
            response.json.return_value = {"value": 1200}
        elif "ActivePower" in url:
            response.json.return_value = {"value": 200}
        else:
            response.json.return_value = {"value": None}
        return response

    get_mock.side_effect = _get
    adapter = OpenemsAdapter(_cfg(evcs_channels=(("e_auto", "evcs0", "SetChargePowerLimit"),)))
    telemetry = adapter.read_telemetry()
    assert telemetry["sens_grid_power_active"] == -100.0
    assert "sens_pv_production_active" not in telemetry
    assert "sens_ess_soc" not in telemetry
    assert adapter.read_ess_soc_pct() == pytest.approx(55.0)
    assert telemetry["sens_ess_power"] == 200.0
    assert telemetry["sens_evcs_active_power"] == 1200.0
    # Plant AC PV from _sum (500) − export 100 + discharge 200
    assert telemetry["sens_power_consumers"] == pytest.approx(600.0)


_TWO_CHARGERS = (
    ("auto_a", "evcs0", "SetChargePowerLimit"),
    ("auto_b", "evcs1", "SetChargePowerLimit"),
)


def _evcs_setpoint(amps: float) -> dict:
    return {
        "schema_version": 4,
        "ts": "2026-07-27T12:00:00Z",
        "adapter_id": "openems-lab",
        "set_evcs_max_current": amps,
    }


@patch("integrations.openems_adapter.requests.post")
def test_write_setpoints_ess(post_mock):
    post_mock.return_value = _ok_response(None)
    adapter = OpenemsAdapter(_cfg())
    error = adapter.write_setpoints(
        {
            "schema_version": 4,
            "ts": "2026-07-27T12:00:00Z",
            "adapter_id": "openems-lab",
            "set_ess_active_power": -1500,
            "set_ess_charge_power_limit": 1000,
            "set_ess_discharge_power_limit": 2000,
        },
    )
    assert error is None
    assert post_mock.call_count == 3
    bodies = [call.kwargs["json"]["value"] for call in post_mock.call_args_list]
    assert -1500 in bodies  # Equals
    assert -1000 in bodies
    assert 2000 in bodies


def test_write_setpoints_rejects_evcs_fields():
    adapter = OpenemsAdapter(_cfg())
    with pytest.raises(ValueError, match="write_evcs_setpoints"):
        adapter.write_setpoints(_evcs_setpoint(10))


@patch("integrations.openems_adapter.requests.post")
def test_each_charger_writes_its_own_component(post_mock):
    post_mock.return_value = _ok_response(None)
    adapter = OpenemsAdapter(_cfg(evcs_channels=_TWO_CHARGERS))
    assert adapter.write_evcs_setpoints("auto_a", _evcs_setpoint(10), voltage_v=230, phases=1) is None
    assert adapter.write_evcs_setpoints("auto_b", _evcs_setpoint(16), voltage_v=230, phases=3) is None
    calls = [(call.args[0], call.kwargs["json"]["value"]) for call in post_mock.call_args_list]
    assert any("evcs0/SetChargePowerLimit" in url and value == 2300 for url, value in calls)
    assert any("evcs1/SetChargePowerLimit" in url and value == 11040 for url, value in calls)


@patch("integrations.openems_adapter.requests.post")
def test_a_failing_charger_does_not_stop_the_other(post_mock):
    def _post(url, **_kwargs):
        response = MagicMock()
        response.status_code = 403 if "evcs0" in url else 200
        response.json.return_value = {"value": None}
        return response

    post_mock.side_effect = _post
    adapter = OpenemsAdapter(_cfg(evcs_channels=_TWO_CHARGERS))
    error = adapter.write_evcs_setpoints("auto_a", _evcs_setpoint(10), voltage_v=230, phases=1)
    assert error is not None and error["failed_fields"] == ["set_evcs_max_current"]
    assert adapter.write_evcs_setpoints("auto_b", _evcs_setpoint(10), voltage_v=230, phases=1) is None
    # Next cycle: auto_a is retried (and fails again), auto_b keeps writing.
    post_mock.reset_mock()
    again = adapter.write_evcs_setpoints("auto_a", _evcs_setpoint(10), voltage_v=230, phases=1)
    assert again is not None and again["failed_fields"] == ["set_evcs_max_current"]
    adapter.write_evcs_setpoints("auto_b", _evcs_setpoint(10), voltage_v=230, phases=1)
    assert [("evcs1" in call.args[0]) for call in post_mock.call_args_list] == [False, True]
    assert adapter.capabilities()["supports_evcs_current"] is True


def test_charger_without_openems_address_is_skipped():
    adapter = OpenemsAdapter(_cfg(evcs_channels=_TWO_CHARGERS))
    assert adapter.write_evcs_setpoints("auto_c", _evcs_setpoint(10), voltage_v=230, phases=1) is None
    assert adapter.last_skipped_fields() == ["set_evcs_max_current"]


@patch("integrations.openems_adapter.requests.post")
def test_write_lock_reports_error_and_keeps_ess_capability(post_mock):
    response = MagicMock()
    response.status_code = 403
    post_mock.return_value = response
    adapter = OpenemsAdapter(_cfg())
    error = adapter.write_setpoints(
        {
            "schema_version": 4,
            "ts": "2026-07-27T12:00:00Z",
            "adapter_id": "openems-lab",
            "set_ess_charge_power_limit": 500,
        }
    )
    assert error is not None
    assert "set_ess_charge_power_limit" in error["failed_fields"]
    assert error["hub_status"] == "403"
    # Reported every cycle, never a silent capability flip (retried next cycle).
    caps = adapter.capabilities()
    assert caps["supports_ess_write"] is True


# --- Read path through the role files (ehal/ review 2026-11-21) -------------------------


def test_role_files_carry_the_openems_read_blocks():
    from ehal.field_registry import openems_spec

    ess = openems_spec("sens_ess_power")
    assert ess is not None and ess.sign == 1 and ess.factor == 1 and ess.clamp_min is None
    evcs = openems_spec("sens_evcs_active_power")
    assert evcs is not None and evcs.sign == 1 and evcs.clamp_min == 0
    pv = openems_spec("sens_pv_production_active")
    assert pv is not None and pv.sign == 1 and pv.clamp_min == 0


def _channel_get(values: dict[str, float | None]):
    """``requests.get`` stub: first key contained in the URL wins, else no value."""

    def _get(url, **_kwargs):
        response = MagicMock()
        response.status_code = 200
        for key, value in values.items():
            if key in url:
                response.json.return_value = {"value": value}
                return response
        response.json.return_value = {"value": None}
        return response

    return _get


_HOUSE_BATTERY = {
    "id": "bat1",
    "battery_max_charge_power_kw": 5.0,
    "battery_max_discharge_power_kw": 5.0,
}


@pytest.fixture
def plant_with_battery(monkeypatch):
    monkeypatch.setattr(
        "integrations.pv_attribution.load_components_for_attribution",
        lambda: {"batteries": [dict(_HOUSE_BATTERY)], "inverters": []},
    )
    monkeypatch.setattr("integrations.pv_attribution.load_house_for_attribution", lambda: {})


@patch("integrations.openems_adapter.requests.get")
def test_implausible_battery_power_fails_the_read(get_mock, plant_with_battery):
    # 5 kW battery, ess0 reports 2 MW (kW sent as W at the source): never planned with.
    get_mock.side_effect = _channel_get(
        {
            "GridActivePower": 100,
            "ProductionActivePower": 0,
            "ess0/ActivePower": 2_000_000,
        }
    )
    adapter = OpenemsAdapter(_cfg())
    from integrations.openems_adapter import OpenemsHttpError

    with pytest.raises(OpenemsHttpError, match="Implausible value for sens_ess_power"):
        adapter.read_telemetry()


@patch("integrations.openems_adapter.requests.get")
def test_plausible_battery_power_keeps_its_sign(get_mock, plant_with_battery):
    get_mock.side_effect = _channel_get(
        {
            "GridActivePower": 3500,
            "ProductionActivePower": 0,
            "ess0/ActivePower": -3000,
        }
    )
    telemetry = OpenemsAdapter(_cfg()).read_telemetry()
    assert telemetry["sens_ess_power"] == -3000.0
    assert telemetry["sens_power_consumers"] == pytest.approx(500.0)


@patch("integrations.openems_adapter.requests.get")
def test_a_silent_charger_leaves_the_plant_total_missing(get_mock):
    # evcs1 has no value: the plant total would count it as 0 W otherwise.
    get_mock.side_effect = _channel_get(
        {
            "GridActivePower": 100,
            "ProductionActivePower": 0,
            "evcs0/ActivePower": 1200,
            "ess0/ActivePower": 0,
        }
    )
    adapter = OpenemsAdapter(_cfg(evcs_channels=_TWO_CHARGERS))
    telemetry = adapter.read_telemetry()
    assert "sens_evcs_active_power" not in telemetry


@patch("integrations.openems_adapter.requests.get")
def test_negative_pv_and_charger_power_read_as_zero(get_mock):
    get_mock.side_effect = _channel_get(
        {
            "GridActivePower": 300,
            "ProductionActivePower": -40,
            "evcs0/ActivePower": -5,
            "evcs1/ActivePower": 2000,
            "ess0/ActivePower": 0,
        }
    )
    telemetry = OpenemsAdapter(_cfg(evcs_channels=_TWO_CHARGERS)).read_telemetry()
    assert telemetry["sens_evcs_active_power"] == 2000.0
    # PV −40 W standby draw counts as 0 W PV: consumers = 0 + 300 + 0
    assert telemetry["sens_power_consumers"] == pytest.approx(300.0)


def test_live_plant_pv_goes_through_the_pv_role_block(monkeypatch):
    """The Live PV path (``ehal_live_pv``) reads ``_sum/ProductionActivePower`` too.

    It has to convert with the same role block as the adapter, not with its own clamp.
    """
    from dataclasses import replace

    from ehal import field_registry
    from integrations import ehal_live_pv

    real = field_registry.openems_spec("sens_pv_production_active")
    assert real is not None
    doubled = replace(real, factor=2.0)
    monkeypatch.setattr(
        field_registry,
        "openems_spec",
        lambda field: doubled if field == "sens_pv_production_active" else real,
    )
    adapter = MagicMock()
    adapter.read_channel.return_value = 500
    monkeypatch.setattr("integrations.ehal_live.get_openems_adapter", lambda: adapter)

    assert ehal_live_pv._openems_production_ac_w() == pytest.approx(1000.0)
    adapter.read_channel.return_value = -40
    assert ehal_live_pv._openems_production_ac_w() == 0.0
