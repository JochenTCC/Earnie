"""Tests for Live heat-storage floor planner (2.7.b)."""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import pytest

from optimizer.thermal_house import house_capacity_kwh_per_k
from optimizer.thermal_live_store import (
    _MAX_HOUSE_CLIMB_K_PER_H,
    _resolve_house_live_params,
    _space_heat_demand_kw,
    build_heat_storage_observability,
    map_forced_hours_to_slot_indices,
    plan_live_store_horizon,
)
from optimizer.thermal_model import ThermalBand, capacity_kwh_per_k_from_volume


def _band() -> ThermalBand:
    return ThermalBand(setpoint_c=45.0, tolerance_c=5.0)


def test_plan_forces_wp_when_start_below_floor():
    band = _band()
    capacity = capacity_kwh_per_k_from_volume(500.0)
    plan = plan_live_store_horizon(
        start_temp_c=38.0,
        ambient_forecast_c=[0.0] * 6,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.02,
        wp_electric_kw=2.0,
        jaz=3.5,
        living_area_m2=0.0,
        persons=0,
    )
    assert any(plan.forced_hour_flags)
    assert plan.floor_electric_kwh > 0.0
    assert plan.start_temp_c == 38.0


def test_plan_opp_cap_when_below_setpoint_after_floor():
    band = _band()
    capacity = capacity_kwh_per_k_from_volume(800.0)
    plan = plan_live_store_horizon(
        start_temp_c=42.0,
        ambient_forecast_c=[15.0] * 4,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.005,
        wp_electric_kw=2.0,
        jaz=4.0,
        living_area_m2=0.0,
        persons=0,
    )
    # Start above floor (40): may not force; still headroom to setpoint 45.
    assert plan.opp_cap_electric_kwh > 0.0
    assert len(plan.store_temp_c) == 4
    assert len(plan.q_sim_kwh) == 4
    assert plan.q_sim_kwh[0] == pytest.approx(
        capacity * plan.store_temp_c[0]
    )


def test_plan_opp_cap_zero_at_setpoint():
    band = _band()
    capacity = capacity_kwh_per_k_from_volume(500.0)
    plan = plan_live_store_horizon(
        start_temp_c=45.0,
        ambient_forecast_c=[20.0] * 4,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.001,
        wp_electric_kw=2.0,
        jaz=4.0,
        living_area_m2=0.0,
        persons=0,
    )
    assert plan.opp_cap_electric_kwh == 0.0


def test_plan_t_low_forces_near_term_when_eq_ok():
    band = _band()
    capacity = capacity_kwh_per_k_from_volume(500.0)
    plan = plan_live_store_horizon(
        start_temp_c=42.0,
        ambient_forecast_c=[18.0] * 4,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.001,
        wp_electric_kw=2.0,
        jaz=4.0,
        temp_low_c=38.0,
        living_area_m2=0.0,
        persons=0,
        used_measured_low=True,
    )
    assert plan.forced_hour_flags[0] is True
    assert plan.floor_electric_kwh > 0.0


def test_plan_missing_t_low_skips_hint():
    band = _band()
    capacity = capacity_kwh_per_k_from_volume(500.0)
    warm = plan_live_store_horizon(
        start_temp_c=42.0,
        ambient_forecast_c=[18.0] * 4,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.001,
        wp_electric_kw=2.0,
        jaz=4.0,
        temp_low_c=None,
        living_area_m2=0.0,
        persons=0,
    )
    cold_bottom = plan_live_store_horizon(
        start_temp_c=42.0,
        ambient_forecast_c=[18.0] * 4,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.001,
        wp_electric_kw=2.0,
        jaz=4.0,
        temp_low_c=38.0,
        living_area_m2=0.0,
        persons=0,
    )
    assert warm.forced_hour_flags[0] is False or warm.floor_electric_kwh <= cold_bottom.floor_electric_kwh
    assert cold_bottom.forced_hour_flags[0] is True


def _stratified_plan(*, temp_low_c: float | None, used_measured_eq: bool = True):
    """Reference plant 2026-12-03: band 33 ± 2 on the bottom sensor, store stratified."""
    return plan_live_store_horizon(
        start_temp_c=41.6,
        ambient_forecast_c=[15.0] * 6,
        band=ThermalBand(setpoint_c=33.0, tolerance_c=2.0),
        capacity_kwh_per_k=capacity_kwh_per_k_from_volume(887.0),
        heat_loss_kw_per_k=0.05,
        wp_electric_kw=1.9,
        jaz=4.3,
        temp_low_c=temp_low_c,
        living_area_m2=0.0,
        persons=0,
        used_measured_eq=used_measured_eq,
        used_measured_low=temp_low_c is not None,
    )


def test_stratified_store_starts_when_the_bottom_sensor_reaches_the_band():
    """The controller switches on the bottom sensor (S5), not on T_eq.

    T_eq 41.6 °C lies far above the band 31–35 °C, but the bottom sensor is 1 K above the
    band floor: the controller starts within the next hour or two. Before, the floor ran on
    T_eq alone and expected no start within six hours.
    """
    plan = _stratified_plan(temp_low_c=32.0)
    first = next((i for i, f in enumerate(plan.forced_hour_flags) if f), None)
    assert first is not None and first <= 1
    assert plan.stratification_k == pytest.approx(9.6)
    # The plan runs on the bottom sensor; the heat content adds the stratification back.
    assert plan.start_temp_c == pytest.approx(32.0)
    assert plan.temp_eq_c == pytest.approx(41.6)
    capacity = capacity_kwh_per_k_from_volume(887.0)
    assert plan.q_sim_kwh[0] == pytest.approx(capacity * (plan.store_temp_c[0] + 9.6))


def test_stratified_store_level_and_room_are_on_the_bottom_sensor():
    """Level model, charge room and floor share one space: the bottom sensor.

    Before, the floor and the MILP store level started from T_eq: a store with T_eq above
    the charge maximum counted as full although the bottom sensor was near the band floor.
    """
    from optimizer.thermal_live_level import live_store_level_model

    plan = _stratified_plan(temp_low_c=32.0)
    capacity = capacity_kwh_per_k_from_volume(887.0)
    matrix = [
        {"date": date(2026, 12, 3), "hour": 16 + h, "slot_datetime": datetime(2026, 12, 3, 16 + h)}
        for h in range(6)
    ]
    level = live_store_level_model(matrix, plan, 1.0)
    assert level.start_kwh == pytest.approx(capacity * (32.0 - 31.0))
    assert level.start_kwh < level.capacity_kwh
    assert plan.charge_room_heat_kwh > capacity * (33.0 - 32.0)


def test_implausible_t_low_is_ignored_with_a_warning(caplog):
    """A broken bottom sensor (0 °C) must not shift the plan by 40 K or force the WP."""
    import logging

    from optimizer.thermal_live_store import resolve_heat_storage_readings

    consumer = {
        "id": "waermepumpe",
        "thermal": {
            "heat_storage": {
                "volume_liters": 887.0,
                "heat_loss_kw_per_k": 0.01,
                "setpoint_c": 33.0,
                "tolerance_c": 2.0,
            }
        },
    }
    with patch(
        "integrations.ehal_live.fetch_heat_storage_temps",
        return_value={"temp_eq_c": 41.6, "temp_low_c": -0.5},
    ):
        with caplog.at_level(logging.WARNING, logger="optimizer.thermal_live_store"):
            readings = resolve_heat_storage_readings(consumer)
    assert readings.temp_low_c is None
    assert readings.used_measured_low is False
    assert "T_low" in caplog.text


def test_stratification_not_applied_without_measured_t_eq():
    """A T_eq fallback (setpoint) says nothing about the stratification."""
    plan = _stratified_plan(temp_low_c=32.0, used_measured_eq=False)
    assert plan.stratification_k == 0.0


def test_unstratified_store_keeps_the_t_eq_floor():
    plan = _stratified_plan(temp_low_c=None)
    assert plan.stratification_k == 0.0
    assert not any(plan.forced_hour_flags)


def test_map_forced_hours_to_quarter_slots():
    day = date(2026, 1, 15)
    matrix = [
        {
            "date": day,
            "hour": 10,
            "slot_datetime": datetime(2026, 1, 15, 10, 0),
            "consumption_mode": "live_snapshot",
        },
        {
            "date": day,
            "hour": 10,
            "slot_datetime": datetime(2026, 1, 15, 10, 15),
            "consumption_mode": "live_snapshot",
        },
        {
            "date": day,
            "hour": 11,
            "slot_datetime": datetime(2026, 1, 15, 11, 0),
            "consumption_mode": "live_snapshot",
        },
        {
            "date": day,
            "hour": 11,
            "slot_datetime": datetime(2026, 1, 15, 11, 15),
            "consumption_mode": "live_snapshot",
        },
    ]
    # Force hour offset 0 only → first two QH (10:00 and 10:15)
    forced = map_forced_hours_to_slot_indices(matrix, [True, False])
    assert forced == [0, 1]


def test_charge_room_counts_the_band_room_and_the_horizon_draw():
    """HeatControl P4: the room gates Live planning; the store level decides the amount."""
    capacity = capacity_kwh_per_k_from_volume(500.0)
    plan = plan_live_store_horizon(
        start_temp_c=42.0,
        ambient_forecast_c=[15.0] * 4,
        band=_band(),
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.005,
        wp_electric_kw=2.0,
        jaz=4.0,
        living_area_m2=0.0,
        persons=0,
    )
    loss_at_min = 4 * 0.005 * (40.0 - 15.0)
    assert plan.charge_room_heat_kwh == pytest.approx(capacity * 3.0 + loss_at_min)
    assert plan.charge_room_electric_kwh == pytest.approx(plan.charge_room_heat_kwh / 4.0)


def test_a_store_above_its_charge_maximum_has_no_room_without_draw():
    plan = plan_live_store_horizon(
        start_temp_c=60.0,
        ambient_forecast_c=[40.0] * 4,
        band=_band(),
        capacity_kwh_per_k=capacity_kwh_per_k_from_volume(887.0),
        heat_loss_kw_per_k=0.0,
        wp_electric_kw=1.9,
        jaz=4.0,
        living_area_m2=0.0,
        persons=0,
    )
    assert plan.charge_room_heat_kwh == 0.0


def test_hot_store_floor_does_not_force_within_few_hours():
    """Regression Shadow 66 °C: a year-calibrated H must not empty the buffer by ~14:00."""
    band = ThermalBand(setpoint_c=47.0, tolerance_c=5.0)
    capacity = capacity_kwh_per_k_from_volume(887.0)
    # A short-forecast H (inflated ~8760/n) used to force WP in ~3 h; H now comes
    # from ThermalParameters (reference-year calibration, ~0.1 kW/K for 157 m²).
    ambient = [8.0] * 8 + [14.0] * 16 + [8.0] * 24
    plan = plan_live_store_horizon(
        start_temp_c=66.6,
        ambient_forecast_c=ambient,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=0.01,
        wp_electric_kw=1.9,
        jaz=4.3,
        temp_low_c=56.1,
        living_area_m2=157.0,
        building_mass="mittel",
        target_temp_c=21.5,
        heating_limit_c=15.0,
        house_heat_loss_kw_per_k=0.1,
        persons=2,
        used_measured_eq=True,
        used_measured_low=True,
    )
    first = next((i for i, f in enumerate(plan.forced_hour_flags) if f), None)
    assert plan.opp_cap_electric_kwh == 0.0
    # The inflated H forced within ~3 h. The plan runs on T_low (56.1 °C), which reaches
    # the band floor 42 °C after about 10 h at this draw.
    assert first is None or first >= 8
    assert plan.store_temp_c[3] > 52.0


@patch("optimizer.thermal_live_store.resolve_heat_storage_readings")
def test_build_heat_storage_observability_includes_q(mock_readings):
    from optimizer.thermal_live_store import HeatStorageReadings

    mock_readings.return_value = HeatStorageReadings(
        temp_eq_c=42.0,
        temp_low_c=38.0,
        used_measured_eq=True,
        used_measured_low=True,
    )
    consumer = {
        "id": "wp_heating",
        "type": "thermal_annual",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "nominal_power_kw": 3.0,
        "thermal": {
            "living_area_m2": 0.0,
            "heat_storage": {
                "volume_liters": 500.0,
                "heat_loss_kw_per_k": 0.02,
                "setpoint_c": 45.0,
                "tolerance_c": 5.0,
            },
        },
    }
    item = build_heat_storage_observability(
        consumer,
        house_profile={"consumers": [consumer]},
        ambient_forecast_c=[10.0] * 4,
    )
    assert item is not None
    assert item["kind"] == "heat_storage"
    assert item["readings_c"]["temp_eq"] == 42.0
    # The plan runs on the bottom sensor; the heat content stays on T_eq.
    assert item["readings_c"]["plan_start"] == 38.0
    assert item["readings_c"]["stratification_k"] == 4.0
    capacity = capacity_kwh_per_k_from_volume(500.0)
    assert item["heat_content_kwh"]["q_meas"] == pytest.approx(
        round(capacity * 42.0, 3)
    )
    assert len(item["horizon_q_sim_kwh"]) == 4


def test_space_heat_climb_rate_limited_at_band_min():
    """Regression: full C·ΔT climb emptied a warm store in one hour (~4.8 kW)."""
    living = 157.0
    mass = "leicht"
    house_c = house_capacity_kwh_per_k(living, mass)
    house = _resolve_house_live_params(
        living_area_m2=living,
        building_mass=mass,
        target_temp_c=21.5,
        house_tolerance_c=0.5,
        house_heat_loss_kw_per_k=0.12,
        heating_limit_c=15.0,
        start_house_temp_c=21.0,  # band_min
        max_heat=8.17,
    )
    demand = _space_heat_demand_kw(house, 21.0, 13.0)
    full_climb = 0.5 * house_c  # pre-fix: recover whole tolerance in 1 h
    expected = house.house_h * (21.0 - 13.0) + _MAX_HOUSE_CLIMB_K_PER_H * house_c
    assert full_climb > 3.5
    assert demand < full_climb
    assert demand == pytest.approx(expected, rel=1e-6)
    assert demand < 2.0


def test_live_horizon_need_uses_the_store_plan_not_hdd(monkeypatch):
    """Regression: Live+heat_storage remaining was full-calendar HDD (e.g. 25.57 kWh)."""
    from datetime import date, datetime, time

    from optimizer.targets import resolve_thermal_annual_horizon_kwh
    from optimizer.thermal_live_store import LiveStorePlan
    from optimizer.thermal_model import ThermalBand

    profile = {
        "id": "example_efh",
        "latitude": 47.4,
        "longitude": 9.7,
        "consumers": [
            {
                "id": "waermepumpe",
                "type": "thermal_annual",
                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
                "nominal_power_kw": 1.9,
                "thermal": {
                    "living_area_m2": 157.0,
                    "heat_storage": {
                        "volume_liters": 887.0,
                        "heat_loss_kw_per_k": 0.01,
                        "setpoint_c": 47.0,
                        "tolerance_c": 5.0,
                    },
                },
            }
        ],
    }
    day = date(2026, 10, 14)
    matrix = [
        {
            "date": day,
            "slot_datetime": datetime.combine(day, time(14, 45)),
            "consumption_mode": "live_snapshot",
        }
    ]
    fake_plan = LiveStorePlan(
        forced_hour_flags=[False] * 4,
        floor_electric_kwh=3.25,
        opp_cap_electric_kwh=0.0,
        start_temp_c=54.7,
        temp_low_c=54.3,
        used_measured_eq=True,
        used_measured_low=True,
        band=ThermalBand(47.0, 5.0),
        electric_by_hour=[0.0] * 4,
    )

    monkeypatch.setattr(
        "config.get_resolved_runtime_settings",
        lambda: {"_house_profile": profile},
    )
    monkeypatch.setattr(
        "optimizer.absent_mode.resolve_absent_status",
        lambda _profile: {"effective": False},
    )
    monkeypatch.setattr(
        "optimizer.targets._live_heat_storage_horizon_need_kwh",
        lambda source, house_profile, optimization_matrix: round(
            fake_plan.floor_electric_kwh + fake_plan.opp_cap_electric_kwh, 3
        ),
    )
    # If live path were skipped, HDD would still be computed — force a large dummy.
    monkeypatch.setattr(
        "optimizer.thermal_flex_context.thermal_daily_kwh_for_date",
        lambda *_a, **_k: 25.57,
    )

    consumer = {"id": "waermepumpe", "daily_target_source": "thermal_annual"}
    need = resolve_thermal_annual_horizon_kwh(consumer, matrix)
    assert need == pytest.approx(3.25)
