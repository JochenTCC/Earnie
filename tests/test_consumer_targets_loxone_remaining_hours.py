"""Tests für daily_target_source=loxone_remaining_hours (SwimSpa Filter)."""
from __future__ import annotations

import logging
from datetime import date, datetime
from unittest.mock import patch

import pytest

from data import consumer_targets
import optimizer


def _swimspa_filter() -> dict:
    return {
        "id": "pool_filter",
        "name": "SwimSpa Filter",
        "nominal_power_kw": 0.18,
        "daily_target_kwh": 0.36,
        "daily_target_source": "loxone_remaining_hours",
        "ehal_bindings": {
            "get_filter_remaining_hours": "Ernie_Swimspa_Filter_Sollstunden",
        },
    }


@patch("integrations.ehal_live.read_generic_value")
def test_resolve_loxone_remaining_hours_from_sollstunden(mock_fetch):
    mock_fetch.return_value = 5.0
    today = date.today()
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        _swimspa_filter(),
        today,
        None,
        {},
    )
    assert result == pytest.approx(5.0 * 0.18)
    mock_fetch.assert_called_once_with("Ernie_Swimspa_Filter_Sollstunden")


@patch("integrations.ehal_live.read_generic_value")
def test_resolve_loxone_remaining_hours_from_ehal_binding(mock_fetch):
    mock_fetch.return_value = 2.0
    today = date.today()
    consumer = {
        "id": "pool_filter",
        "nominal_power_kw": 0.18,
        "daily_target_source": "loxone_remaining_hours",
        "ehal_bindings": {"get_filter_remaining_hours": "Earnie_Pool_Filter_Sollstunden"},
        "loxone_target_hours_name": "Ernie_Swimspa_Filter_Sollstunden",
    }
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        consumer,
        today,
        None,
        {},
    )
    assert result == pytest.approx(2.0 * 0.18)
    mock_fetch.assert_called_once_with("Earnie_Pool_Filter_Sollstunden")


@patch("integrations.ehal_live.read_generic_value")
def test_resolve_loxone_remaining_hours_zero_is_inactive(mock_fetch):
    mock_fetch.return_value = 0.0
    today = date.today()
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        _swimspa_filter(),
        today,
        None,
        {},
    )
    assert result == 0.0


@patch("integrations.ehal_live.read_generic_value")
def test_filter_counter_at_zero_is_not_logged_as_warning(mock_fetch, caplog):
    """Regression: a filter counter resting at 0 flooded earnie.log with warnings."""
    mock_fetch.return_value = 0.0
    with caplog.at_level(logging.INFO, logger=consumer_targets.__name__):
        result = consumer_targets._resolve_single_consumer_daily_target_kwh(
            _swimspa_filter(), date.today(), None, {}
        )
    assert result == 0.0
    assert caplog.records == []


@pytest.mark.parametrize("hours", [None, -1.0])
@patch("integrations.ehal_live.read_generic_value")
def test_invalid_filter_counter_is_still_logged_as_warning(mock_fetch, caplog, hours):
    mock_fetch.return_value = hours
    with caplog.at_level(logging.INFO, logger=consumer_targets.__name__):
        result = consumer_targets._resolve_single_consumer_daily_target_kwh(
            _swimspa_filter(), date.today(), None, {}
        )
    assert result == 0.0
    assert [r.levelname for r in caplog.records] == ["WARNING"]


@patch("integrations.ehal_live.read_generic_value")
def test_resolve_loxone_remaining_hours_missing_marker_is_inactive(mock_fetch):
    mock_fetch.return_value = None
    today = date.today()
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        _swimspa_filter(),
        today,
        None,
        {},
    )
    assert result == 0.0


@patch("data.consumer_targets._historical_totals_for_date")
def test_resolve_loxone_remaining_hours_uses_historical_totals_for_other_dates(mock_totals):
    mock_totals.return_value = {"pool_filter": 0.72}
    other_day = date(2020, 1, 1)
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        _swimspa_filter(),
        other_day,
        None,
        {},
    )
    assert result == 0.72
    mock_totals.assert_called_once()


@patch("data.consumer_targets._historical_totals_for_date")
def test_resolve_loxone_remaining_hours_falls_back_to_config_kwh(mock_totals):
    mock_totals.return_value = {}
    other_day = date(2020, 1, 1)
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(
        _swimspa_filter(),
        other_day,
        None,
        {},
    )
    assert result == 0.36


@patch("optimizer._load_consumer_state")
@patch("data.consumer_targets.resolve_consumer_daily_targets")
def test_get_consumer_remaining_kwh_skips_delivered(mock_targets, mock_state):
    mock_targets.return_value = {"pool_filter": 0.9}
    mock_state.return_value = {
        "date": date.today().isoformat(),
        "delivered": {"pool_filter": 0.36},
        "charging_sessions": {},
    }
    remaining = optimizer.get_consumer_remaining_kwh(
        consumers=[_swimspa_filter()],
        consumer_daily_targets_kwh={"pool_filter": 0.9},
    )
    assert remaining["pool_filter"] == pytest.approx(0.9)


@patch("optimizer._load_consumer_state")
@patch("optimizer.resolve_horizon_consumer_targets_kwh")
def test_get_consumer_remaining_kwh_credits_native_filter(
    mock_horizon_targets, mock_state
):
    consumer = {
        **_swimspa_filter(),
        "filter_schedule": {
            "enabled": True,
            "config_fallback": {
                "native_start_hour": 10,
                "native_duration_hours": 4.0,
            },
        },
    }
    mock_horizon_targets.return_value = {"pool_filter": 0.63}
    mock_state.return_value = {
        "date": date.today().isoformat(),
        "delivered": {},
        "charging_sessions": {},
    }
    from datetime import timedelta

    from optimizer.slot_duration import DEFAULT_DT_H, slot_step

    start = datetime(2026, 7, 8, 8, 0)
    n_slots = int(round(12.0 / DEFAULT_DT_H))
    step = slot_step()
    matrix = [
        {
            "hour": (start + step * index).hour,
            "date": date(2026, 7, 8),
            "slot_datetime": start + step * index,
            "expected_p_pv": 0.0,
            "expected_p_act": 0.3,
            "k_act": 14.0,
            "consumption_mode": "forecast",
        }
        for index in range(n_slots)
    ]
    remaining = optimizer.get_consumer_remaining_kwh(
        consumers=[consumer],
        optimization_matrix=matrix,
        consumer_daily_targets_kwh={"pool_filter": 0.63},
    )
    assert remaining["pool_filter"] == pytest.approx(0.0)


@patch("optimizer._load_consumer_state")
@patch("data.consumer_targets.resolve_consumer_daily_targets")
def test_get_consumer_remaining_kwh_still_subtracts_delivered_for_others(
    mock_targets, mock_state
):
    swimspa = {
        "id": "swimspa",
        "daily_target_source": "config",
        "daily_target_kwh": 8.0,
        "nominal_power_kw": 2.8,
    }
    mock_targets.return_value = {"swimspa": 8.0}
    mock_state.return_value = {
        "date": date.today().isoformat(),
        "delivered": {"swimspa": 2.0},
        "charging_sessions": {},
    }
    remaining = optimizer.get_consumer_remaining_kwh(
        consumers=[swimspa],
        consumer_daily_targets_kwh={"swimspa": 8.0},
    )
    assert remaining["swimspa"] == pytest.approx(6.0)
