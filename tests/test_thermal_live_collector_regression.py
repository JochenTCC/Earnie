"""Regression: Live heat storage must apply collector heat when solar is omitted.

Bugfix (2026-10-14 / verified 2026-10-15): Live callers never passed
``solar_forecast_kw``, so the planner defaulted to zeros and the store never
collected via the solar thermal collector. ``plan_live_store_for_thermal_consumer``
must auto-resolve collector yield when the arg is ``None``.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from optimizer.thermal_live_store import (
    HeatStorageReadings,
    plan_live_store_for_thermal_consumer,
)

_SETPOINT_C = 47.0
_HORIZON = 6
# Sunny midday-ish collector heat into the store (kW_th ≈ kWh/h).
_SUNNY_MIDDAY_KW = [0.0, 0.5, 2.5, 3.0, 2.8, 1.5]


def _consumer() -> dict:
    return {
        "id": "wp",
        "type": "thermal_annual",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "nominal_power_kw": 1.9,
        "thermal": {
            "living_area_m2": 0.0,
            "persons": 1,
            "solar_thermal_area_m2": 10.3,
            "solar_thermal_tilt_deg": 18.0,
            "solar_thermal_azimuth_deg": 28.0,
            "heat_storage": {
                "volume_liters": 887.0,
                "heat_loss_kw_per_k": 0.005,
                "setpoint_c": _SETPOINT_C,
                "tolerance_c": 5.0,
            },
        },
    }


_PROFILE = {"latitude": 47.4, "longitude": 9.7}


@patch("optimizer.thermal_live_store.resolve_heat_storage_readings")
def test_live_store_rises_above_setpoint_when_solar_omitted(
    mock_readings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """solar_forecast_kw=None must still heat the store on a sunny midday profile."""
    mock_readings.return_value = HeatStorageReadings(
        temp_eq_c=_SETPOINT_C,
        temp_low_c=None,
        used_measured_eq=True,
        used_measured_low=False,
    )
    monkeypatch.setattr(
        "optimizer.thermal_live_store.resolve_live_collector_solar_kw",
        lambda *_a, **_k: (list(_SUNNY_MIDDAY_KW), "open_meteo"),
    )

    with_solar = plan_live_store_for_thermal_consumer(
        _consumer(),
        house_profile=_PROFILE,
        ambient_forecast_c=[18.0] * _HORIZON,
        solar_forecast_kw=None,
    )
    without_solar = plan_live_store_for_thermal_consumer(
        _consumer(),
        house_profile=_PROFILE,
        ambient_forecast_c=[18.0] * _HORIZON,
        solar_forecast_kw=[0.0] * _HORIZON,
    )

    assert with_solar is not None
    assert without_solar is not None
    assert max(with_solar.store_temp_c) > _SETPOINT_C
    assert max(without_solar.store_temp_c) <= _SETPOINT_C + 0.05
    assert max(with_solar.store_temp_c) > max(without_solar.store_temp_c)


def test_matrix_store_plan_reads_collector_and_gains_from_matrix_slot_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Backlog (review 2026-11-30): the store plan read the collector irradiance and the
    window gains from ``planning_now()`` at read time. Built after an hour boundary, it asked
    for 10:00 while the matrix starts at 09:00, so the replay asked for hours the cycle did
    not record and failed loud."""
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    import optimizer.thermal_live_store as tls

    monkeypatch.setattr(
        "runtime_store.planning_clock.planning_now", lambda: datetime(2026, 7, 1, 10, 5)
    )
    monkeypatch.setattr(
        tls,
        "resolve_heat_storage_readings",
        lambda *_a, **_k: HeatStorageReadings(
            temp_eq_c=_SETPOINT_C,
            temp_low_c=None,
            used_measured_eq=True,
            used_measured_low=False,
        ),
    )
    monkeypatch.setattr(tls, "_live_ambient_forecast", lambda horizon, **_k: [18.0] * horizon)
    starts: dict[str, datetime] = {}

    def collector(_thermal, _profile, horizon, *, start=None):
        starts["collector"] = start
        return [0.0] * horizon, "open_meteo"

    def gains(_consumer, _profile, *, start, horizon, baseload_kw_by_hour):
        starts["gains"] = start
        return [0.0] * horizon, "open_meteo"

    monkeypatch.setattr(tls, "resolve_live_collector_solar_kw", collector)
    monkeypatch.setattr("optimizer.thermal_live_gains.live_gain_kw_by_hour", gains)
    monkeypatch.setattr(
        "optimizer.thermal_parameters.house_thermal_parameters",
        lambda *_a, **_k: SimpleNamespace(house_heat_loss_kw_per_k=0.2, heat_pump_cop_scale=1.0),
    )
    consumer = _consumer()
    consumer["thermal"] = {**consumer["thermal"], "living_area_m2": 120.0}
    matrix = [
        {"slot_datetime": datetime(2026, 7, 1, 9, 45) + i * timedelta(minutes=15), "expected_p_act": 0.3}
        for i in range(4 * _HORIZON)
    ]

    plan = tls.live_store_plan_for_matrix(consumer, _PROFILE, matrix)

    assert plan is not None
    assert starts["collector"] == datetime(2026, 7, 1, 9, 0)
    assert starts["gains"] == datetime(2026, 7, 1, 9, 0)


def test_matrix_house_plan_without_living_area_reads_collector_from_matrix_slot_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review of 25af1436: the plan without store and without Wohnfläche (legacy warm-water
    path) still read the collector from ``planning_now()``; built after an hour boundary the
    replay asked for hours the cycle did not record."""
    from datetime import datetime, timedelta

    import optimizer.thermal_live_store as tls

    monkeypatch.setattr(
        "optimizer.thermal_live_house.planning_now", lambda: datetime(2026, 7, 1, 10, 5)
    )
    monkeypatch.setattr(tls, "_live_ambient_forecast", lambda horizon, **_k: [18.0] * horizon)
    starts: dict[str, datetime] = {}

    def collector(_thermal, _profile, horizon, *, start=None):
        starts["collector"] = start
        return [0.0] * horizon, "open_meteo"

    monkeypatch.setattr(tls, "resolve_live_collector_solar_kw", collector)
    consumer = _consumer()
    consumer["thermal"] = {
        k: v for k, v in consumer["thermal"].items() if k != "heat_storage"
    }
    matrix = [
        {"slot_datetime": datetime(2026, 7, 1, 9, 45) + i * timedelta(minutes=15), "expected_p_act": 0.3}
        for i in range(4 * _HORIZON)
    ]

    plan = tls.live_house_plan_for_matrix(consumer, _PROFILE, matrix)

    assert plan is not None
    assert starts["collector"] == datetime(2026, 7, 1, 9, 0)
