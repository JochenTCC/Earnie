"""Tests for entity-scoped status.json payload builder."""
from __future__ import annotations

import pytest

from integrations.loxone_status_json import build_loxone_status_payload


@pytest.fixture(autouse=True)
def _loud_mode(monkeypatch) -> None:
    """The payload of Loud mode; the config of the tests is in Silent mode."""
    monkeypatch.setattr("integrations.ehal_live_release.silent_now", lambda: False)


@pytest.fixture(autouse=True)
def _clear_ehal_published_ledger() -> None:
    """Isolate from ``ehal_published.json`` written by parallel xdist workers."""
    from integrations.ehal_write import clear_published_for_tests

    clear_published_for_tests()
    yield
    clear_published_for_tests()


def test_status_payload_defaults_plant_keys() -> None:
    payload = build_loxone_status_payload(
        loxone_sent={},
        consumers=[],
        plant_io_index={},
        now_ts=1_700_000_000.9,
    )
    assert payload["heartbeat_earnie"] == 1_700_000_000
    assert "heartbeat_ts" not in payload
    assert payload["set_ess_active_power"] == 0.0
    assert payload["set_ess_charge_power_limit"] == 0.0
    assert payload["set_ess_discharge_power_limit"] == 0.0
    # No battery binds the mode: an unbound 0.0 would look like a real Automatik command.
    assert "set_ess_mode" not in payload


def test_status_payload_flat_ess_mode_placeholder_only_when_bound() -> None:
    # Activated (empty Merker) qualified key → the index carries the qualified id.
    payload = build_loxone_status_payload(
        loxone_sent={},
        consumers=[],
        plant_io_index={"ess.house.set_ess_mode": "ess.house.set_ess_mode"},
        now_ts=1_700_000_000,
    )
    assert payload["set_ess_mode"] == 0.0
    sent = build_loxone_status_payload(
        loxone_sent={"Earnie_Steuerbefehl": 2.0},
        consumers=[],
        plant_io_index={"Earnie_Steuerbefehl": "ess.house.set_ess_mode"},
        now_ts=1_700_000_000,
    )
    assert sent["set_ess_mode"] == 2.0


def test_status_payload_maps_plant_merker_to_ehal_kw() -> None:
    payload = build_loxone_status_payload(
        loxone_sent={
            "Earnie_Batterie_Sollleistung": -2.5,
            "Earnie_LadeLeistungs-Limit": 5.0,
            "Earnie_EntladeLeistungs-Limit": 4.0,
            "Earnie_Steuerbefehl": 1.0,
        },
        consumers=[],
        plant_io_index={
            "Earnie_Batterie_Sollleistung": "set_ess_active_power",
            "Earnie_LadeLeistungs-Limit": "set_ess_charge_power_limit",
            "Earnie_EntladeLeistungs-Limit": "set_ess_discharge_power_limit",
            "Earnie_Steuerbefehl": "set_ess_mode",
        },
        now_ts=100.0,
    )
    assert payload["set_ess_active_power"] == -2.5
    assert payload["set_ess_charge_power_limit"] == 5.0
    assert payload["set_ess_discharge_power_limit"] == 4.0
    assert payload["set_ess_mode"] == 1.0


def test_status_payload_export_limit_defaults_to_unconstrained(monkeypatch) -> None:
    """Nothing sent yet must not read as 0 kW (= Einspeisesperre) on the VI."""
    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", lambda: 15.0
    )
    payload = build_loxone_status_payload(
        loxone_sent={}, consumers=[], plant_io_index={}, now_ts=100.0
    )
    assert payload["grid.meter.set_grid_export_power_limit"] == 15.0
    assert "set_grid_export_power_limit" not in payload


def test_status_payload_export_limit_fallback_when_plant_unknown(monkeypatch) -> None:
    def _boom() -> float:
        raise RuntimeError("config unavailable")

    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", _boom
    )
    payload = build_loxone_status_payload(
        loxone_sent={}, consumers=[], plant_io_index={}, now_ts=100.0
    )
    assert payload["grid.meter.set_grid_export_power_limit"] == 1000.0


def test_status_payload_export_limit_sent_value_wins(monkeypatch) -> None:
    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", lambda: 15.0
    )
    payload = build_loxone_status_payload(
        loxone_sent={"Earnie_EinspeiseLeistungs-Limit": 0.0},
        consumers=[],
        plant_io_index={
            "Earnie_EinspeiseLeistungs-Limit": "grid.meter.set_grid_export_power_limit"
        },
        now_ts=100.0,
    )
    assert payload["grid.meter.set_grid_export_power_limit"] == 0.0


def test_status_payload_export_limit_accepts_bare_io_index(monkeypatch) -> None:
    """plant_io_index may still carry the bare kind; wire key is always qualified."""
    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", lambda: 15.0
    )
    payload = build_loxone_status_payload(
        loxone_sent={"Earnie_EinspeiseLeistungs-Limit": 3.5},
        consumers=[],
        plant_io_index={
            "Earnie_EinspeiseLeistungs-Limit": "set_grid_export_power_limit"
        },
        now_ts=100.0,
    )
    assert payload["grid.meter.set_grid_export_power_limit"] == 3.5
    assert "set_grid_export_power_limit" not in payload


def test_status_payload_export_limit_merges_bare_published_ledger(monkeypatch) -> None:
    """Stale bare ledger entries still fill the qualified VI Check key."""
    from integrations.ehal_write import clear_published_for_tests, write_field

    clear_published_for_tests()
    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", lambda: 15.0
    )
    write_field("set_grid_export_power_limit", 7.0)
    try:
        payload = build_loxone_status_payload(
            loxone_sent={}, consumers=[], plant_io_index={}, now_ts=100.0
        )
    finally:
        clear_published_for_tests()
    assert payload["grid.meter.set_grid_export_power_limit"] == 7.0
    assert "set_grid_export_power_limit" not in payload


def test_status_payload_ev_and_flex_namespaced_keys() -> None:
    from integrations.ehal_write import clear_published_for_tests

    clear_published_for_tests()
    consumers = [
        {
            "id": "garage",
            "type": "ev",
            "ehal_bindings": {
                "set_evcs_max_current": "Earnie_EAuto_Soll_A",
                "set_evcs_mode": "Earnie_EAuto_Modus",
            },
        },
        {
            "id": "waschmaschine",
            "type": "generic",
            "ehal_bindings": {
                "flex.waschmaschine.set_enable": "Earnie_Verbraucher_Waschmaschine_Freigabe",
            },
        },
        {
            "id": "waermepumpe",
            "type": "thermal_annual",
            "ehal_bindings": {
                "flex.waermepumpe.set_enable": "Earnie_Waermepumpe_Freigabe",
            },
        },
        {
            "id": "pool_swimspa",
            "type": "thermal_rc",
            "ehal_bindings": {
                "flex.pool_swimspa.set_enable": "Earnie_Pool_Freigabe",
            },
        },
    ]
    payload = build_loxone_status_payload(
        loxone_sent={
            "Earnie_EAuto_Soll_A": 16.0,
            "Earnie_EAuto_Modus": 2.0,
            "Earnie_Verbraucher_Waschmaschine_Freigabe": 1.0,
            "Earnie_Waermepumpe_Freigabe": 1.0,
            "Earnie_Pool_Freigabe": 0.0,
            "Earnie_Pool_Filter_Freigabe": 1.0,
        },
        consumers=consumers,
        plant_io_index={},
        now_ts=50.0,
    )
    # Q8: qualified Check keys only — no legacy Merker / flex.* peers.
    assert "ev.garage.Earnie_EAuto_Soll_A" not in payload
    assert "flex.waschmaschine.Earnie_Verbraucher_Freigabe" not in payload
    assert "Earnie_Pool_Freigabe" not in payload
    assert "Earnie_Pool_Filter_Freigabe" not in payload
    assert payload["evcs.garage.set_evcs_max_current"] == 16.0
    assert payload["evcs.garage.set_evcs_mode"] == 2.0
    assert payload["consumer.waschmaschine.set_enable"] == 1.0
    assert payload["heatpump.waermepumpe.set_enable"] == 1.0
    assert payload["pool.pool_swimspa.set_enable"] == 0.0
    assert payload["pool.pool_filter.set_enable"] == 1.0


def test_status_payload_maps_legacy_swimspa_enable_to_pool_keys() -> None:
    from integrations.ehal_write import clear_published_for_tests

    clear_published_for_tests()
    consumers = [
        {
            "id": "swimspa",
            "type": "thermal_rc",
            "ehal_bindings": {
                "flex.swimspa.set_enable": "Earnie_SwimSpa_Freigabe",
            },
        },
        {
            "id": "pool_filter",
            "daily_target_source": "loxone_remaining_hours",
            "ehal_bindings": {
                "flex.pool_filter.set_enable": "Earnie_Swimspa_Filter_Freigabe",
            },
        },
    ]
    payload = build_loxone_status_payload(
        loxone_sent={
            "Earnie_SwimSpa_Freigabe": 1.0,
            "Earnie_Swimspa_Filter_Freigabe": 0.0,
        },
        consumers=consumers,
        plant_io_index={},
        now_ts=50.0,
    )
    assert "Earnie_Pool_Freigabe" not in payload
    assert "Earnie_Pool_Filter_Freigabe" not in payload
    assert payload["pool.swimspa.set_enable"] == 1.0
    assert payload["pool.pool_filter.set_enable"] == 0.0


def test_status_payload_greenfield_pool_uses_configured_enable_only() -> None:
    """Only the configured Freigabe name is read — no SwimSpa alias remap."""
    consumers = [
        {
            "id": "pool_swimspa",
            "type": "thermal_rc",
            "ehal_bindings": {"flex.pool_swimspa.set_enable": "Earnie_Pool_Freigabe"},
        },
        {
            "id": "pool_filter",
            "type": "generic",
            "ehal_bindings": {"flex.pool_filter.set_enable": "Earnie_Pool_Filter_Freigabe"},
        },
    ]
    payload = build_loxone_status_payload(
        loxone_sent={
            "Earnie_Pool_Freigabe": 1.0,
            "Earnie_Swimspa_Filter_Freigabe": 0.0,
        },
        consumers=consumers,
        plant_io_index={},
        now_ts=50.0,
    )
    assert payload["pool.pool_swimspa.set_enable"] == 1.0
    assert "Earnie_Pool_Freigabe" not in payload
    assert "Earnie_Pool_Filter_Freigabe" not in payload


def _clear_powerstation_cache():
    from optimizer import powerstation_live as psl

    psl._last_powerstation_sent.clear()
    return psl


def test_powerstation_values_use_entity_scoped_keys_and_leave_house_keys_alone() -> None:
    """A powerstation write must not overwrite the house battery's flat status keys."""
    psl = _clear_powerstation_cache()
    psl._last_powerstation_sent["ess.ecoflow_delta_3.set_ess_charge_power_limit"] = 0.0
    psl._last_powerstation_sent["ess.ecoflow_delta_3.set_ess_mode"] = 1.0
    try:
        payload = build_loxone_status_payload(
            loxone_sent={"Earnie_LadeLeistungs-Limit": 5.0, "Earnie_Steuerbefehl": 2.0},
            consumers=[],
            plant_io_index={
                "Earnie_LadeLeistungs-Limit": "set_ess_charge_power_limit",
                "Earnie_Steuerbefehl": "set_ess_mode",
            },
            now_ts=100.0,
        )
    finally:
        psl._last_powerstation_sent.clear()
    assert payload["set_ess_charge_power_limit"] == 5.0  # house battery, not the pack's 0.0
    assert payload["set_ess_mode"] == 2.0
    assert payload["ess.ecoflow_delta_3.set_ess_charge_power_limit"] == 0.0
    assert payload["ess.ecoflow_delta_3.set_ess_mode"] == 1.0


def test_quellenwahl_uses_entity_scoped() -> None:
    psl = _clear_powerstation_cache()
    key = "ess.ecoflow_delta_3.set_ess_source_select"
    psl._last_powerstation_sent[key] = 1.0
    try:
        payload = build_loxone_status_payload(
            loxone_sent={}, consumers=[], plant_io_index={}, now_ts=100.0
        )
    finally:
        psl._last_powerstation_sent.clear()
    assert payload[key] == 1.0
    assert "set_ess_source_select" not in payload


def test_two_powerstations_do_not_collide() -> None:
    psl = _clear_powerstation_cache()
    psl._last_powerstation_sent["ess.pack_a.set_ess_charge_power_limit"] = 1.5
    psl._last_powerstation_sent["ess.pack_b.set_ess_charge_power_limit"] = 0.0
    try:
        payload = build_loxone_status_payload(
            loxone_sent={}, consumers=[], plant_io_index={}, now_ts=100.0
        )
    finally:
        psl._last_powerstation_sent.clear()
    assert payload["ess.pack_a.set_ess_charge_power_limit"] == 1.5
    assert payload["ess.pack_b.set_ess_charge_power_limit"] == 0.0
    assert payload["set_ess_charge_power_limit"] == 0.0  # untouched plant default


def test_write_path_caches_entity_scoped_key_not_flat_kind(monkeypatch) -> None:
    """End to end: ``_write_powerstation_loxone`` → status payload."""
    from unittest.mock import MagicMock

    psl = _clear_powerstation_cache()
    field = "ess.ecoflow_delta_3.set_ess_charge_power_limit"
    monkeypatch.setattr(
        psl, "_resolve_marker", lambda key: ("set_ess_charge_power_limit", "Earnie_Delta3_LadeLeistungs-Limit")
    )
    monkeypatch.setattr(
        "integrations.loxone_writes._publish_setpoint_traced",
        lambda qid, value, *, io_name="": MagicMock(success=True),
    )
    try:
        psl._write_powerstation_loxone({field: 2000.0})  # W → 2.0 kW
        payload = build_loxone_status_payload(
            loxone_sent={"Earnie_LadeLeistungs-Limit": 5.0},
            consumers=[],
            plant_io_index={"Earnie_LadeLeistungs-Limit": "set_ess_charge_power_limit"},
            now_ts=100.0,
        )
    finally:
        psl._last_powerstation_sent.clear()
    assert payload[field] == 2.0
    assert payload["set_ess_charge_power_limit"] == 5.0
