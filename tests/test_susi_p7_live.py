"""SUSI P7 stage 4 — Live: heat pumps without own COP points plan with the scaled default curve.

Design: internal doc susi-p7-cop § 6.4 (D3: the default curve never opens the band above the
setpoint or the forced charge of SG-Ready state 4).
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from ehal.heat_fields import KIND_SOURCE_TEMP
from optimizer.heat_pump_default_cop import default_cop_curve
from optimizer.thermal_live_cop import (
    EFFICIENCY_DEFAULT_CURVE,
    EFFICIENCY_JAZ,
    LiveEfficiency,
    efficiency_observability,
    resolve_live_efficiency,
)
from optimizer.thermal_parameters import SOURCE_YEAR_SIM, ThermalParameters
from tests.test_heat_control_cop import _cop_plan, _run_model
from tests.test_thermal_store_model import _BAND, _CID, _plan

_PROFILE = {"latitude": 47.4, "longitude": 9.7}
_SCALE = 0.93


def _consumer(hp_type: str = "luft", **thermal) -> dict:
    return {
        "id": _CID,
        "type": "thermal_annual",
        "nominal_power_kw": 2.0,
        "thermal": {
            "living_area_m2": 140.0,
            "building_class": 3,
            "persons": 2,
            "heat_source": {"type": "heat_pump", "heat_pump_type": hp_type},
            "heating_surface_w_per_m2": 25.0,
            **thermal,
        },
    }


@pytest.fixture
def reference_scale(monkeypatch):
    seen: list[dict] = []

    def fake(thermal, *, house_profile=None, reference_year=None):
        seen.append({"thermal": thermal, "house_profile": house_profile})
        return ThermalParameters(2025, 3000.0, 0.2, SOURCE_YEAR_SIM, heat_pump_cop_scale=_SCALE)

    monkeypatch.setattr("optimizer.thermal_parameters.house_thermal_parameters", fake)
    return seen


def _default_efficiency(hp_type: str = "luft") -> LiveEfficiency:
    return LiveEfficiency(
        source=EFFICIENCY_DEFAULT_CURVE,
        curve=default_cop_curve(hp_type, scale=_SCALE),
        scale=_SCALE,
    )


# --- resolve ---------------------------------------------------------------------------------


def test_air_heat_pump_without_points_gets_the_scaled_default_curve(reference_scale):
    efficiency = resolve_live_efficiency(_consumer(), {}, house_profile=_PROFILE)

    assert efficiency.source == EFFICIENCY_DEFAULT_CURVE
    assert efficiency.by_temperature and not efficiency.own_curve
    # Air: the outdoor forecast per slot is the source.
    assert efficiency.source_temp_c is None
    assert efficiency.scale == pytest.approx(_SCALE)
    assert efficiency.curve.cop_at(-7.0, 35.0) == pytest.approx(3.4 * _SCALE)
    assert reference_scale[0]["house_profile"] is _PROFILE


def test_brine_heat_pump_holds_the_norm_source_temperature(reference_scale):
    efficiency = resolve_live_efficiency(_consumer("erde"), {}, house_profile=_PROFILE)

    assert efficiency.source_temp_c == pytest.approx(5.0)
    assert efficiency.curve.cop_at(5.0, 35.0) == pytest.approx(5.2 * _SCALE)


def test_a_mapped_source_signal_does_not_replace_the_default_curves_source(reference_scale):
    efficiency = resolve_live_efficiency(
        _consumer(), {KIND_SOURCE_TEMP: 9.0}, house_profile=_PROFILE
    )
    assert efficiency.source == EFFICIENCY_DEFAULT_CURVE
    assert efficiency.source_temp_c is None


def test_default_curve_needs_the_house_profile():
    with pytest.raises(ValueError, match="Hausprofil"):
        resolve_live_efficiency(_consumer(), {})


def test_default_curve_fails_loud_without_a_reference_scale(monkeypatch):
    monkeypatch.setattr(
        "optimizer.thermal_parameters.house_thermal_parameters",
        lambda *_a, **_k: ThermalParameters(2025, 3000.0, 0.2, SOURCE_YEAR_SIM),
    )
    with pytest.raises(ValueError, match="COP-Skalierungsfaktor"):
        resolve_live_efficiency(_consumer(), {}, house_profile=_PROFILE)


def test_without_living_area_and_for_other_sources_the_jaz_stays():
    legacy = _consumer(living_area_m2=0.0)
    assert resolve_live_efficiency(legacy, {}, house_profile=_PROFILE).source == EFFICIENCY_JAZ
    gas = _consumer()
    gas["thermal"]["heat_source"] = {"type": "gas"}
    assert resolve_live_efficiency(gas, {}, house_profile=_PROFILE) == LiveEfficiency()


# --- D3: no band above the setpoint, no state 4 ----------------------------------------------


def test_default_curve_never_releases_the_band_above_the_setpoint():
    plan = replace(
        _plan(44.0), efficiency=_default_efficiency(), store_max_c=60.0, target_mapped=True,
        boost_k=5.0,
    )
    assert not plan.band_released
    assert plan.charge_max_c == pytest.approx(_BAND.setpoint_c + 5.0)
    # The same plan with own points opens it (HeatControl P5, unchanged).
    own = _cop_plan(store_max_c=60.0, target_mapped=True, boost_k=5.0)
    assert own.band_released and own.charge_max_c == pytest.approx(60.0)


def test_default_curve_never_forces_a_charge():
    from optimizer.heat_storage_target import forced_charge_ids

    plan = replace(_plan(44.0), efficiency=_default_efficiency())
    assert forced_charge_ids(_run_model(plan), [{"k_act": -1.0}], 0.0) == []
    assert forced_charge_ids(_run_model(_cop_plan()), [{"k_act": -1.0}], 0.0) == [_CID]


def test_default_curve_prices_the_band_with_segments():
    from optimizer.thermal_live_store import live_store_level_model
    from tests.test_thermal_store_model import _matrix

    plan = replace(_plan(44.0), efficiency=_default_efficiency(), boost_k=5.0)
    store = live_store_level_model(_matrix(24), plan, 1.0)

    assert len(store.segments) == 2
    lower, upper = store.segments
    curve = default_cop_curve("luft", scale=_SCALE)
    assert lower.cop[0] == pytest.approx(curve.cop_at(plan.ambient_c[0], _BAND.setpoint_c))
    assert upper.cop[0] < lower.cop[0]


def test_observability_marks_the_default_curve_and_its_scale():
    data = efficiency_observability(_default_efficiency(), 3.5)
    assert data["source"] == EFFICIENCY_DEFAULT_CURVE
    assert data["default_curve"] is True
    assert data["cop_scale"] == pytest.approx(_SCALE)
    assert data["cop_points"] == 0


# --- scale factor of the reference year ------------------------------------------------------


def test_reference_year_result_carries_the_scale_factor():
    from optimizer.thermal_house import house_year_result

    temps = [-8.0] * 60 + [8.0] * 60 + [18.0] * 245
    kwargs = dict(
        living_area_m2=140.0,
        building_class=3,
        heat_efficiency=3.5,
        persons=3,
        latitude=47.4,
        longitude=9.7,
        target_temp_c=21.0,
        heating_limit_c=15.0,
        hp_electric_kw=3.0,
        daily_temps=temps,
        daily_radiation_mj=[0.0] * len(temps),
    )
    default = house_year_result(
        **kwargs, heat_pump_cop={"heat_pump_type": "luft", "heating_surface_w_per_m2": 70.0}
    )
    own = house_year_result(
        **kwargs,
        heat_pump_cop={
            "heat_pump_type": "luft",
            "heating_surface_w_per_m2": 70.0,
            "cop_points": [
                {"source_c": 0, "sink_c": 35, "cop": 4.0},
                {"source_c": 0, "sink_c": 60, "cop": 2.5},
            ],
        },
    )

    assert default.heat_pump_cop_scale is not None and default.heat_pump_cop_scale > 0.0
    assert own.heat_pump_cop_scale is None
    assert house_year_result(**kwargs).heat_pump_cop_scale is None
