"""Unit tests for Loxone markers → EHAL adapter (mocked loxone_client)."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from ehal import EHAL_SCHEMA_VERSION
from ehal.ess_fields import ess_field
from ehal.field_registry import require_loxone_write
from ehal.inverter_fields import inv_field
from ehal.qualified_ids import qualified_battery_id, qualified_plant_id
from integrations.loxone_adapter import (
    LoxoneAdapter,
    LoxoneAdapterError,
    LoxoneConfig,
    loxone_battery_kw_to_ehal_w,
)
from integrations.loxone_comm_trace import LoxoneWriteRecord

_PRIMARY_ESS = "15_kwh_speicher"


def _components_doc() -> dict:
    return {
        "batteries": [
            {
                "id": _PRIMARY_ESS,
                "type": "house",
                "inverter_id": "wr_main",
                "regulates_on": "grid",
                "ehal_bindings": {
                    ess_field(_PRIMARY_ESS, "sens_ess_power"): "",
                },
            }
        ],
        "inverters": [
            {
                "id": "wr_main",
                "type": "hybrid",
                "ac_connection": "grid_tied",
                "efficiency": 1.0,
                "ehal_bindings": {
                    inv_field("wr_main", "sens_inv_power_pv"): "PV",
                },
            }
        ],
        "pv_systems": [
            {"id": "pv1", "kwp": 5.0, "inverter_id": "wr_main", "ehal_bindings": {}}
        ],
    }


def _house_doc() -> dict:
    return {
        "plant": {
            "ehal_bindings": {
                "sens_grid_power_active": "Grid",
            }
        }
    }


@pytest.fixture(autouse=True)
def _primary_ess_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "integrations.loxone_adapter.primary_ess_id_for_plant_read",
        lambda: _PRIMARY_ESS,
    )
    # The made-up components do not belong to the Live scenario of the test config.
    monkeypatch.setattr("house_config.ess_bindings.live_battery_ids", lambda: None)
    monkeypatch.setattr(
        "integrations.pv_attribution.load_components_for_attribution",
        _components_doc,
    )
    monkeypatch.setattr(
        "integrations.pv_attribution.load_house_for_attribution",
        _house_doc,
    )


def _pub_ok(qid, value, *, io_name=""):
    return LoxoneWriteRecord(io_name or qid, float(value), True, "t")


def _pub_fail(qid, value, *, io_name=""):
    return LoxoneWriteRecord(io_name or qid, float(value), False, "t")


def _pub_io_value_calls(mock) -> set[tuple[str, float]]:
    return {
        (str(c.kwargs.get("io_name") or ""), float(c.args[1]))
        for c in mock.call_args_list
    }


def _cfg(**kwargs) -> LoxoneConfig:
    base = dict(
        adapter_id="loxone-home",
        charge_power_name="Charge",
        discharge_power_name="Discharge",
        active_power_name="Active",
        control_cmd_name="Cmd",
    )
    base.update(kwargs)
    return LoxoneConfig(**base)


def _plant_qid_values(**extra) -> dict:
    values = {
        qualified_battery_id(_PRIMARY_ESS, "sens_ess_soc"): 55.0,
        inv_field("wr_main", "sens_inv_power_pv"): 2.0,
        qualified_battery_id(_PRIMARY_ESS, "sens_ess_power"): 0.5,
        qualified_plant_id("sens_grid_power_active"): 1.0,
    }
    values.update(extra)
    return values


def test_battery_sign_and_limit_units():
    # Loxone battery Merker: + = discharge, same sign as EHAL
    assert loxone_battery_kw_to_ehal_w(1.5) == pytest.approx(1500.0)
    assert loxone_battery_kw_to_ehal_w(-0.5) == pytest.approx(-500.0)
    assert require_loxone_write("set_ess_charge_power_limit", 2000) == pytest.approx(
        2.0
    )
    assert require_loxone_write("set_ess_active_power", -1500) == pytest.approx(-1.5)


def test_capabilities_ess_true_evcs_false():
    caps = LoxoneAdapter(_cfg()).capabilities()
    assert caps["supports_ess_write"] is True
    assert caps["supports_evcs_current"] is False


def test_capabilities_evcs_true_with_current_marker():
    caps = LoxoneAdapter(_cfg(evcs_markers=(("e_auto", "EV_A", ""),))).capabilities()
    assert caps["supports_evcs_current"] is True


def test_capabilities_ess_false_without_markers():
    caps = LoxoneAdapter(
        _cfg(charge_power_name="", discharge_power_name="", active_power_name="")
    ).capabilities()
    assert caps["supports_ess_write"] is False


@patch("integrations.loxone_adapter.loxone_client.fetch_loxone_generic_value")
def test_read_telemetry_normalizes(fetch_mock):
    fetch_mock.side_effect = _plant_qid_values().get
    telemetry = LoxoneAdapter(_cfg()).read_telemetry()
    assert "sens_ess_soc" not in telemetry
    assert "sens_pv_production_active" not in telemetry
    assert telemetry["sens_grid_power_active"] == 1000.0
    assert telemetry["sens_ess_power"] == pytest.approx(500.0)
    # Derived plant AC PV 2000 + import 1000 + discharge 500
    assert telemetry["sens_power_consumers"] == pytest.approx(3500.0)
    fetch_mock.assert_any_call(qualified_battery_id(_PRIMARY_ESS, "sens_ess_power"))
    fetched = {c.args[0] for c in fetch_mock.call_args_list}
    assert "sens_ess_soc" not in fetched
    assert qualified_battery_id(_PRIMARY_ESS, "sens_ess_soc") not in fetched
    assert "sens_ess_power" not in fetched


@pytest.mark.parametrize(
    ("raw", "expected_w"),
    [(3.5, 3500.0), (0.0, 0.0), (-1.0, None), (None, None)],
)
@patch("integrations.loxone_adapter.loxone_client.fetch_loxone_generic_value")
def test_read_telemetry_inbound_export_limit(fetch_mock, raw, expected_w):
    values = _plant_qid_values(
        **{
            qualified_battery_id(_PRIMARY_ESS, "sens_ess_power"): 0.0,
            qualified_plant_id("sens_grid_power_active"): 0.0,
            qualified_plant_id("get_grid_export_power_limit"): raw,
        }
    )
    fetch_mock.side_effect = values.get
    telemetry = LoxoneAdapter(_cfg()).read_telemetry()
    assert telemetry.get("get_grid_export_power_limit") == expected_w


@patch("integrations.loxone_adapter.loxone_client.fetch_loxone_generic_value")
def test_read_telemetry_ess_uses_entity_scoped_not_plant_flat(fetch_mock):
    """Regression: plant telemetry must not fetch bare sens_ess_* (push is entity-scoped)."""
    fetch_mock.side_effect = _plant_qid_values().get
    LoxoneAdapter(_cfg()).read_telemetry()
    fetched = [c.args[0] for c in fetch_mock.call_args_list]
    assert qualified_battery_id(_PRIMARY_ESS, "sens_ess_power") in fetched
    assert "sens_ess_power" not in fetched
    assert "sens_ess_soc" not in fetched
    assert qualified_battery_id(_PRIMARY_ESS, "sens_ess_soc") not in fetched


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_setpoints_export_limit_magnitude_kw(pub_mock):
    adapter = LoxoneAdapter(_cfg(grid_export_limit_out_name="ExpOut"))
    for limit_w, expected_kw in ((0.0, 0.0), (4200.0, 4.2), (1_000_000.0, 1000.0)):
        pub_mock.reset_mock()
        error = adapter.write_setpoints(
            {
                "schema_version": EHAL_SCHEMA_VERSION,
                "ts": "2026-07-28T12:00:00Z",
                "adapter_id": "loxone-home",
                "set_grid_export_power_limit": limit_w,
            }
        )
        assert error is None
        pub_mock.assert_called_once_with(
            "grid.meter.set_grid_export_power_limit",
            expected_kw,
            io_name="ExpOut",
        )


@patch("integrations.loxone_adapter.loxone_client.fetch_loxone_generic_value")
def test_read_telemetry_missing_raises(fetch_mock):
    fetch_mock.return_value = None
    with pytest.raises(LoxoneAdapterError):
        LoxoneAdapter(_cfg()).read_telemetry()


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_setpoints_ess_kw(pub_mock):
    adapter = LoxoneAdapter(_cfg())
    error = adapter.write_setpoints(
        {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": "2026-07-28T12:00:00Z",
            "adapter_id": "loxone-home",
            "set_ess_active_power": -1500,
            "set_ess_charge_power_limit": 1500,
            "set_ess_discharge_power_limit": 2000,
        }
    )
    assert error is None
    assert pub_mock.call_count == 3
    calls = _pub_io_value_calls(pub_mock)
    assert ("Active", -1.5) in calls
    assert ("Charge", 1.5) in calls
    assert ("Discharge", 2.0) in calls


def _evcs(**fields) -> dict:
    return {
        "schema_version": EHAL_SCHEMA_VERSION,
        "ts": "2026-07-28T12:00:00Z",
        "adapter_id": "loxone-home",
        **fields,
    }


_ONE_CHARGER = (("e_auto", "EV_A", "EV_Modus"),)


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_evcs_setpoints_current_and_mode(pub_mock):
    adapter = LoxoneAdapter(_cfg(evcs_markers=_ONE_CHARGER))
    error = adapter.write_evcs_setpoints(
        "e_auto", _evcs(set_evcs_max_current=16, set_evcs_mode="pv"), voltage_v=230, phases=1
    )
    assert error is None
    calls = _pub_io_value_calls(pub_mock)
    assert ("EV_A", 16.0) in calls
    assert ("EV_Modus", 1.0) in calls
    qids = {c.args[0] for c in pub_mock.call_args_list}
    assert qids == {"evcs.e_auto.set_evcs_max_current", "evcs.e_auto.set_evcs_mode"}


def test_write_setpoints_rejects_evcs_fields():
    adapter = LoxoneAdapter(_cfg(evcs_markers=_ONE_CHARGER))
    with pytest.raises(ValueError, match="write_evcs_setpoints"):
        adapter.write_setpoints(_evcs(set_evcs_max_current=16))


@pytest.mark.parametrize("mode,code", [("off", 0.0), ("pv", 1.0), ("now", 2.0)])
@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_evcs_setpoints_mode_codes(pub_mock, mode, code):
    adapter = LoxoneAdapter(_cfg(evcs_markers=_ONE_CHARGER))
    error = adapter.write_evcs_setpoints(
        "e_auto", _evcs(set_evcs_mode=mode), voltage_v=230, phases=1
    )
    assert error is None
    assert ("EV_Modus", code) in _pub_io_value_calls(pub_mock)


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_evcs_setpoints_mode_skipped_without_mode_marker(pub_mock):
    """Unmapped mode marker: not written and not a live-trace row; current stays usable."""
    adapter = LoxoneAdapter(_cfg(evcs_markers=(("e_auto", "EV_A", ""),)))
    error = adapter.write_evcs_setpoints(
        "e_auto", _evcs(set_evcs_mode="pv", set_evcs_max_current=10), voltage_v=230, phases=1
    )
    assert error is None
    assert adapter.last_skipped_fields() == []
    assert adapter.capabilities()["supports_evcs_current"] is True
    assert ("EV_A", 10.0) in _pub_io_value_calls(pub_mock)


def test_a_failing_charger_does_not_stop_the_other():
    def _pub(qid, value, *, io_name=""):
        return LoxoneWriteRecord(io_name or qid, float(value), "auto_a" not in qid, "t")

    adapter = LoxoneAdapter(
        _cfg(evcs_markers=(("auto_a", "EV_A", ""), ("auto_b", "EV_B", "")))
    )
    with patch(
        "integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub
    ) as pub_mock:
        error = adapter.write_evcs_setpoints(
            "auto_a", _evcs(set_evcs_max_current=10), voltage_v=230, phases=1
        )
        assert error is not None and error["failed_fields"] == ["set_evcs_max_current"]
        assert adapter.write_evcs_setpoints(
            "auto_b", _evcs(set_evcs_max_current=10), voltage_v=230, phases=1
        ) is None
        # Next cycle: auto_a is retried (and fails again), auto_b keeps writing.
        pub_mock.reset_mock()
        again = adapter.write_evcs_setpoints(
            "auto_a", _evcs(set_evcs_max_current=10), voltage_v=230, phases=1
        )
        assert again is not None and again["failed_fields"] == ["set_evcs_max_current"]
        adapter.write_evcs_setpoints("auto_b", _evcs(set_evcs_max_current=10), voltage_v=230, phases=1)
    assert [c.args[0] for c in pub_mock.call_args_list] == [
        "evcs.auto_a.set_evcs_max_current",
        "evcs.auto_b.set_evcs_max_current",
    ]


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_ok)
def test_write_setpoints_ess_mode_skipped_without_cmd_marker(pub_mock):
    adapter = LoxoneAdapter(_cfg(control_cmd_name=""))
    error = adapter.write_setpoints(
        {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": "2026-07-28T12:00:00Z",
            "adapter_id": "loxone-home",
            "set_ess_mode": 1,
        }
    )
    assert error is None
    assert adapter.last_skipped_fields() == []
    pub_mock.assert_not_called()


@patch("integrations.loxone_writes._publish_setpoint_traced", side_effect=_pub_fail)
def test_write_setpoints_reports_failure_and_keeps_capability(pub_mock):
    adapter = LoxoneAdapter(_cfg())
    error = adapter.write_setpoints(
        {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": "2026-07-28T12:00:00Z",
            "adapter_id": "loxone-home",
            "set_ess_charge_power_limit": 1000,
        }
    )
    assert error is not None
    assert "set_ess_charge_power_limit" in error["failed_fields"]
    assert adapter.capabilities()["supports_ess_write"] is True
