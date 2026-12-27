"""Tests für Live-Verbrauchs-Snapshots (Sankey, Live-Modus)."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from data import live_consumption as lc
from integrations.ehal_live import LiveFlexPowerResult

_FILTER_CONTEXTS = {
    "pool_filter": {
        "native_start_hour": 10,
        "native_duration_hours": 4.0,
        "source_label": "loxone",
    }
}
_SLOT = datetime(2026, 7, 9, 12, 5, tzinfo=ZoneInfo("Europe/Vienna"))


def test_is_dead_telemetry_snapshot_detects_all_zero_read():
    snapshot = {
        "house_kw": 0.0,
        "pv_kw": 0.0,
        "grid_kw": 0.0,
        "battery_kw": 0.0,
    }
    assert lc.is_dead_telemetry_snapshot(snapshot) is True


def test_is_dead_telemetry_snapshot_allows_normal_reading():
    snapshot = {
        "house_kw": 0.56,
        "pv_kw": 0.0,
        "grid_kw": -0.01,
        "battery_kw": 0.57,
    }
    assert lc.is_dead_telemetry_snapshot(snapshot) is False


def test_reject_live_matrix_snapshot_negative_house():
    """A live matrix snapshot with negative house power is rejected as ``negative_house``."""
    snapshot = {
        "house_kw": -0.04,
        "baseload_kw": 0.0,
        "pv_kw": 0.03,
        "grid_kw": 0.15,
        "battery_kw": -0.21,
    }
    assert lc.reject_live_matrix_snapshot_reason(snapshot) == "negative_house"
    assert lc.reject_live_matrix_snapshot_reason(
        {"house_kw": 0.55, "pv_kw": 0.03, "grid_kw": 0.5, "battery_kw": -0.2}
    ) is None


def test_fetch_live_flex_kw_for_ui_passes_filter_contexts_from_main_state():
    main_state = {"filter_contexts": _FILTER_CONTEXTS}
    flex_result = LiveFlexPowerResult(
        kw={"swimspa": 0.0, "pool_filter": 0.18},
        chart_kw={"pool_filter": 0.18},
        measured_ids=frozenset({"swimspa", "pool_filter"}),
    )
    with patch.object(
        lc.ehal_live,
        "resolve_flexible_consumers_live_power",
        return_value=flex_result,
    ) as resolve:
        with patch.object(lc, "_ui_slot_datetime", return_value=_SLOT):
            result = lc.fetch_live_flex_kw_for_ui(main_state)

    resolve.assert_called_once_with(
        filter_contexts=_FILTER_CONTEXTS,
        slot_datetime=_SLOT,
    )
    assert result["pool_filter"] == 0.18
    assert result["swimspa"] == 0.0


def test_fetch_live_consumption_snapshot_uses_ui_flex_resolution():
    main_state = {"filter_contexts": _FILTER_CONTEXTS}
    live_power = {
        "house": 0.5,
        "pv": 3.6,
        "grid": -3.1,
        "battery": -0.03,
    }
    with patch.object(lc.ehal_live, "read_live_power_kw", return_value=live_power):
        with patch.object(
            lc,
            "fetch_live_flex_kw_for_ui",
            return_value={"swimspa": 0.0, "pool_filter": 0.18},
        ) as fetch_flex:
            snapshot = lc.fetch_live_consumption_snapshot(main_state)

    fetch_flex.assert_called_once_with(main_state)
    assert snapshot is not None
    assert snapshot["flex_kw"]["pool_filter"] == 0.18
    assert snapshot["flex_kw"]["swimspa"] == 0.0
    assert snapshot["baseload_kw"] == 0.32


def test_fetch_live_consumption_snapshot_reads_sankey_path_not_legacy_loxone():
    with patch.object(
        lc.ehal_live,
        "fetch_live_power",
        side_effect=AssertionError("legacy Loxone path must not be used"),
    ):
        with patch.object(lc.ehal_live, "read_live_power_kw", return_value=None):
            assert lc.fetch_live_consumption_snapshot({}) is None


def test_apply_live_snapshot_maps_runtime_flex_to_canonical_ids():
    matrix = [
        {
            "hour": 8,
            "expected_p_act": 0.5,
            "expected_flex_kw": {"ev": 0.0},
            "expected_p_pv": 1.0,
        }
    ]
    snapshot = {
        "baseload_kw": 0.3,
        "house_kw": 1.7,
        "flex_kw": {"ev": 1.4},
        "pv_kw": 2.0,
    }
    consumer = {
        "id": "ev",
        "name": "Smart",
    }
    with patch.object(lc.config, "get_flexible_consumers", return_value=[consumer]):
        updated = lc.apply_live_snapshot_to_matrix(matrix, snapshot, hour_index=0, baseload_kw=0.3)
        forecast = lc.apply_live_snapshot_to_matrix(matrix, snapshot, hour_index=0, baseload_kw=None)

    assert updated[0]["expected_flex_kw"] == {"ev": 1.4}
    assert updated[0]["consumption_mode"] == "live_snapshot"
    assert (updated[0]["expected_p_act"], updated[0]["expected_p_total"]) == (0.3, 1.7)
    assert (forecast[0]["expected_p_act"], forecast[0]["expected_p_total"]) == (0.5, 1.9)


def test_filter_contexts_for_ui_uses_config_fallback_without_main_state():
    consumer = {
        "id": "pool_filter",
        "filter_schedule": {
            "enabled": True,
            "config_fallback": {
                "native_start_hour": 10,
                "native_duration_hours": 4.0,
            },
        },
    }
    with patch.object(lc.config, "get_flexible_consumers", return_value=[consumer]):
        contexts = lc.filter_contexts_for_ui(None)

    assert contexts == {
        "pool_filter": {
            "native_start_hour": 10.0,
            "native_duration_hours": 4.0,
            "source_label": "config_fallback",
        }
    }


def test_chart_debug_dump_replay_filter_attribution():
    """A low shared-meter reading is assigned to the pool filter, not the SwimSpa."""
    from integrations import loxone_client as lox

    consumers = [
        {
            "id": "swimspa",
            "nominal_power_kw": 2.8,
            "signal_type": "power",
            "ehal_bindings": {
                "flex.swimspa.sens_power_act": "Ernie_Swim-Spa-P_act",
            },
            "loxone_inputs": {
                "subtract_consumer_ids": ["pool_filter"],
            },
        },
        {
            "id": "pool_filter",
            "nominal_power_kw": 0.18,
            "signal_type": "binary",
            "ehal_bindings": {
                "flex.pool_filter.sens_power_act": "homie_bwa_spa_filter2",
                "sens_filter_active": "homie_bwa_spa_filter1",
            },
            "loxone_inputs": {
                "signal_type": "binary",
            },
        },
    ]

    def _reads(io_name: str):
        mapping = {
            "Ernie_Swim-Spa-P_act": 0.15,
            "homie_bwa_spa_filter2": 0.0,
            "homie_bwa_spa_filter1": 0.0,
        }
        return mapping.get(io_name)

    with patch.object(lox, "fetch_loxone_generic_value", side_effect=_reads):
        live = lox.resolve_flexible_consumers_live_power(
            consumers=consumers,
            filter_contexts=_FILTER_CONTEXTS,
            slot_datetime=_SLOT,
        )

    assert live.kw["pool_filter"] == 0.18
    assert live.kw["swimspa"] == 0.0
