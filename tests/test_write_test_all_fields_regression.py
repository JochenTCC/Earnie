"""Regression: the Schreibtest offers and sends every activated write field.

Backlog: "Bugfix — the Schreibtest cannot send the heat pump's store target and other
setpoints" (found 2026-12-23). The heat pump's temperature, offset and SG-Ready setpoints were
missing from the table and had no publish path, the target SoC had no value field, and
„Sicher wiederherstellen“ left them (on HA also ``set_enable``) on the plant.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from integrations import ehal_live
from integrations import ehal_write_test as ewt
from integrations.ehal_debug_fields import (
    BATTERY_ESS_LIVE_WRITE_KINDS,
    BATTERY_SOURCE_SELECT_KIND,
    EV_LIVE_WRITE_FIELDS,
    INVERTER_LIVE_WRITE_KINDS,
)
from integrations.ehal_write import load_published, write_field
from integrations.ha_adapter import HaAdapter, HaConfig

HP = "heatpump.waermepumpe"
TARGET = f"{HP}.set_temperature_heat_storage_target"
OFFSET = f"{HP}.set_temperature_room_offset"
SG_READY = f"{HP}.set_sg_ready_state"
ENABLE = f"{HP}.set_enable"
TARGET_SOC = "ess.house.set_ess_target_soc"
MIN_SOC = "ess.house.set_ess_min_soc"
HEAT_VALUES = {TARGET: 47.0, OFFSET: -0.5, SG_READY: 3}

ALL_WRITE_FIELDS = (
    *(f"ess.house.{kind}" for kind in BATTERY_ESS_LIVE_WRITE_KINDS),
    f"ess.house.{BATTERY_SOURCE_SELECT_KIND}",
    *(f"inv.wr.{kind}" for kind in INVERTER_LIVE_WRITE_KINDS),
    *(f"evcs.box.{kind}" for kind in EV_LIVE_WRITE_FIELDS),
    "grid.meter.set_grid_export_power_limit",
    ENABLE,
    TARGET,
    OFFSET,
    SG_READY,
)


def _heat_pump(**storage) -> dict:
    heat_storage = {"volume_liters": 800, "setpoint_c": 45.0, "tolerance_c": 2.0, "boost_k": 3.0}
    return {
        "id": "waermepumpe",
        "type": "thermal_annual",
        "thermal": {"heat_storage": {**heat_storage, **storage}},
    }


@pytest.fixture(autouse=True)
def _plant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ewt.config, "is_silent_mode", lambda: False)
    monkeypatch.setattr("integrations.ehal_debug_mapping._all_live_consumers", lambda: [_heat_pump()])
    monkeypatch.setattr(ehal_live, "fetch_heat_feedback", lambda *_a, **_k: {})
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)


@pytest.fixture
def loxone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(ewt, "mapped_write_targets", lambda: {f: f for f in (*HEAT_VALUES, TARGET_SOC)})


@pytest.fixture
def home_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    qids = {q: q for q in (*HEAT_VALUES, ENABLE, TARGET_SOC)}
    adapter = HaAdapter(
        HaConfig(
            base_url="http://ha:8123",
            token="t",
            adapter_id="test",
            entities={TARGET_SOC: ""},
            setpoint_qids=qids,
        )
    )
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    for name in ("get_ha_adapter", "get_adapter", "get_network_adapter"):
        monkeypatch.setattr(ehal_live, name, lambda: adapter)


def _clamp(field: str, value):
    return ewt.clamp_probe_value(field, value, max_power_kw=5.0, ev_nominal_a=16.0)


def _bounds(field: str):
    return ewt.probe_value_bounds(
        field, max_power_kw=5.0, ev_nominal_a=16.0, force_ess_active=True
    )


@pytest.mark.parametrize("field", ALL_WRITE_FIELDS)
def test_every_write_field_has_a_range_choices_or_a_reason(field: str) -> None:
    low, high, hint = _bounds(field)
    assert hint, f"{field}: no value field and no reason"
    assert (low is None) == (high is None)


@pytest.mark.usefixtures("loxone")
def test_heat_pump_setpoints_are_listed() -> None:
    with patch("integrations.ehal_debug_mapping.expected_live_write_fields", return_value=[]):
        assert set(HEAT_VALUES) <= set(ewt.allowed_probe_fields())


@pytest.mark.parametrize("backend", ["loxone", "home_assistant"])
def test_heat_setpoints_and_target_soc_are_published(backend: str, request) -> None:
    request.getfixturevalue(backend)
    values = {**HEAT_VALUES, TARGET_SOC: 80.0}
    error, _ = ewt.write_probes(values, max_power_kw=5.0)
    assert error is None
    published = load_published()
    assert {key: published.get(key) for key in values} == pytest.approx(values)


def test_store_target_is_capped_by_the_reported_maximum(monkeypatch) -> None:
    monkeypatch.setattr(
        ehal_live,
        "fetch_heat_feedback",
        lambda *_a, **_k: {"get_temperature_heat_storage_max": 49.0},
    )
    assert _bounds(TARGET)[:2] == (0.0, 49.0)
    assert _clamp(TARGET, 49.0) == pytest.approx(49.0)
    with pytest.raises(ewt.WriteTestClampError, match="0…49"):
        _clamp(TARGET, 49.5)


def test_store_target_without_reported_maximum_uses_setpoint_plus_boost() -> None:
    assert _bounds(TARGET)[:2] == (0.0, 48.0)


def test_store_target_without_a_known_store_says_why(monkeypatch) -> None:
    monkeypatch.setattr("integrations.ehal_debug_mapping._all_live_consumers", lambda: [])
    low, high, reason = _bounds(TARGET)
    assert (low, high) == (None, None)
    assert "Maximaltemperatur" in reason
    with pytest.raises(ewt.WriteTestClampError, match="Maximaltemperatur"):
        _clamp(TARGET, 40.0)


@pytest.mark.parametrize(("field", "value"), [(OFFSET, 1.5), (OFFSET, -1.5), (TARGET_SOC, 101)])
def test_values_outside_the_range_are_rejected(field: str, value: float) -> None:
    with pytest.raises(ewt.WriteTestClampError, match="muss in"):
        _clamp(field, value)


@pytest.mark.parametrize("field", [TARGET, OFFSET, TARGET_SOC])
def test_nan_is_rejected(field: str) -> None:
    with pytest.raises(ewt.WriteTestClampError):
        _clamp(field, float("nan"))


@pytest.mark.parametrize("value", [1, 5, 2.5])
def test_sg_ready_allows_only_the_states_earnie_sends(value: float) -> None:
    assert _clamp(SG_READY, 4) == 4
    with pytest.raises(ewt.WriteTestClampError, match="2, 3 oder 4"):
        _clamp(SG_READY, value)


def test_device_min_soc_is_locked_with_a_reason() -> None:
    """Flash-stored on the device, with a daily write budget only the daemon keeps."""
    low, high, reason = _bounds(MIN_SOC)
    assert (low, high) == (None, None)
    assert "Tageslimit" in reason
    with pytest.raises(ewt.WriteTestClampError, match="Tageslimit"):
        _clamp(MIN_SOC, 20.0)


def test_target_soc_is_locked_on_openems(monkeypatch) -> None:
    """OpenEMS has no channel for it: the write would report success and do nothing."""
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: True)
    assert "OpenEMS" in _bounds(TARGET_SOC)[2]
    with pytest.raises(ewt.WriteTestClampError, match="OpenEMS"):
        _clamp(TARGET_SOC, 50.0)


@pytest.mark.parametrize("backend", ["loxone", "home_assistant"])
def test_restore_resets_what_the_write_test_sent(backend: str, request) -> None:
    request.getfixturevalue(backend)
    for field, value in {**HEAT_VALUES, ENABLE: 1, TARGET_SOC: 20.0}.items():
        write_field(field, value)
    with patch.object(ehal_live, "_push_safe_setpoints_network"), patch.object(
        ehal_live, "_push_safe_setpoints_loxone"
    ):
        ewt.restore_safe_setpoints()
    assert load_published() == {TARGET: 0.0, OFFSET: 0.0, SG_READY: 2.0, ENABLE: 0.0, TARGET_SOC: 99.0}


@pytest.mark.usefixtures("loxone")
def test_restore_publishes_no_field_earnie_never_sent() -> None:
    with patch.object(ehal_live, "_push_safe_setpoints_loxone"):
        ewt.restore_safe_setpoints()
    assert load_published() == {}


@pytest.mark.parametrize(("field", "sent", "echo"), [(SG_READY, 3, 2.0), (OFFSET, 0.5, -0.4)])
def test_roundtrip_detects_a_small_mismatch(field: str, sent: float, echo: float) -> None:
    """The W tolerance (±1) would call SG-Ready 3 and an echo of 2 a match."""
    with patch.object(ewt, "read_back", return_value=echo):
        _echo, result = ewt._roundtrip_read_back(field, sent)
    assert result.status == ewt.RoundtripStatus.FAIL


@pytest.mark.usefixtures("loxone")
def test_qualified_export_limit_reaches_the_loxone_adapter(monkeypatch) -> None:
    """Loxone lists the feed-in limit as ``grid.meter.*``; it had no value field either."""
    from unittest.mock import MagicMock

    adapter = MagicMock()
    adapter.cfg.adapter_id = "test"
    adapter.write_setpoints.return_value = None
    monkeypatch.setattr(ehal_live, "get_adapter", lambda: adapter)
    error, _ = ewt.write_probes({"grid.meter.set_grid_export_power_limit": 3000.0}, max_power_kw=5.0)
    assert error is None
    assert adapter.write_setpoints.call_args[0][0]["set_grid_export_power_limit"] == 3000.0


@pytest.mark.parametrize("marker", ["", "Earnie_WP_Ladeziel"])
def test_activated_heat_setpoints_are_in_the_loxone_write_mapping(monkeypatch, marker) -> None:
    """The real mapping, not a stub: it only knew the heat pump's ``set_enable``.

    An empty address is the activation flag (publish only), found in the browser check.
    """
    from integrations import ehal_debug_mapping as mapping

    consumer = _heat_pump() | {"ehal_bindings": {ENABLE: "", TARGET: marker}}
    monkeypatch.setattr(mapping, "_all_live_consumers", lambda: [consumer])
    monkeypatch.setattr(mapping, "_all_live_batteries", lambda: [])
    monkeypatch.setattr(mapping, "_load_house_doc_or_none", lambda: None)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: False)
    assert mapping.loxone_write_field_to_io() == {ENABLE: ENABLE, TARGET: marker or TARGET}
    fields = ewt.allowed_probe_fields()
    assert fields.index(TARGET) == fields.index(ENABLE) + 1
    assert OFFSET not in fields and SG_READY not in fields


def test_store_target_finds_a_consumer_named_after_its_meter(monkeypatch) -> None:
    """The Kennung drops the ``zaehler_`` prefix of the consumer id."""
    monkeypatch.setattr(
        "integrations.ehal_debug_mapping._all_live_consumers",
        lambda: [_heat_pump() | {"id": "zaehler_waermepumpe"}],
    )
    assert _bounds(TARGET)[:2] == (0.0, 48.0)
