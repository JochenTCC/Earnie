"""SUSI P7 — default COP curve, heating-surface field and its migration step.

Design: internal doc susi-p7-cop.
"""
from __future__ import annotations

import copy

import pytest

from house_config.heating_surface import suggest_heating_surfaces
from house_config.heating_systems import (
    HEATING_SURFACE_KEY,
    apply_heating_system,
    normalize_heating_system,
    serialize_heating_system,
)
from optimizer.heat_pump_default_cop import (
    HOT_WATER_SINK_C,
    default_cop_curve,
    flow_temperature_c,
    jaz_scale_factor,
)
from runtime_store.migration.steps import heating_surface as step

# --- default curve ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hp_type", "source_c", "cop"),
    [("luft", -7.0, 3.4), ("erde", 5.0, 5.2), ("grundwasser", 10.0, 6.5)],
)
def test_default_curve_passes_through_the_norm_point(hp_type, source_c, cop):
    assert default_cop_curve(hp_type).cop_at(source_c, 35.0) == pytest.approx(cop, abs=1e-9)


def test_air_curve_rises_with_the_outdoor_temperature_and_is_held_above_12_c():
    curve = default_cop_curve("luft")
    values = [curve.cop_at(t, 35.0) for t in (-15.0, -7.0, 2.0, 7.0, 12.0)]
    assert values == sorted(values)
    # Typical data-sheet range at W35 (A2 about 4, A7 about 4.5-5).
    assert 3.8 < curve.cop_at(2.0, 35.0) < 4.4
    assert 4.3 < curve.cop_at(7.0, 35.0) < 5.0
    assert curve.cop_at(20.0, 35.0) == pytest.approx(curve.cop_at(12.0, 35.0))


@pytest.mark.parametrize("hp_type", ["erde", "grundwasser"])
def test_ground_source_curves_do_not_follow_the_outdoor_air(hp_type):
    curve = default_cop_curve(hp_type)
    assert curve.cop_at(-15.0, 35.0) == pytest.approx(curve.cop_at(15.0, 35.0))


@pytest.mark.parametrize("hp_type", ["luft", "erde", "grundwasser"])
def test_hot_water_costs_more_than_floor_heating(hp_type):
    curve = default_cop_curve(hp_type)
    assert curve.cop_at(0.0, HOT_WATER_SINK_C) < curve.cop_at(0.0, flow_temperature_c(25.0))


def test_flow_temperature_after_susi():
    assert flow_temperature_c(25.0) == pytest.approx(40.03, abs=0.01)
    assert flow_temperature_c(70.0) == pytest.approx(55.03, abs=0.01)
    assert flow_temperature_c(85.0) == pytest.approx(60.03, abs=0.01)
    with pytest.raises(ValueError, match="Heizflächenleistung"):
        flow_temperature_c(0.0)


def test_scale_factor_makes_the_seasonal_factor_equal_the_jaz():
    curve = default_cop_curve("luft")
    sources = [-10.0, 0.0, 5.0, 10.0, 15.0]
    heat = [30.0, 20.0, 10.0, 5.0, 2.0]
    sinks = [40.0] * 5
    factor = jaz_scale_factor(curve, jaz=3.5, source_c=sources, heat_kwh=heat, sink_c=sinks)
    scaled = default_cop_curve("luft", scale=factor)
    electric = sum(h / scaled.cop_at(s, k) for s, h, k in zip(sources, heat, sinks))
    assert sum(heat) / electric == pytest.approx(3.5)


def test_scale_factor_fails_loud_without_heat():
    with pytest.raises(ValueError, match="keinen Wärmebedarf"):
        jaz_scale_factor(
            default_cop_curve("luft"), jaz=3.5, source_c=[0.0], heat_kwh=[0.0], sink_c=[40.0]
        )


# --- heating-surface field ----------------------------------------------------------------


def _hp_entry(**extra):
    return {
        "id": "wp",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "heating_power_kw": 8.0,
        **extra,
    }


def test_heat_pump_entry_requires_the_heating_surface():
    with pytest.raises(ValueError, match="heating_surface_w_per_m2"):
        normalize_heating_system(_hp_entry(), 0)
    spec = normalize_heating_system(_hp_entry(heating_surface_w_per_m2=70), 0)
    assert spec[HEATING_SURFACE_KEY] == 70.0
    assert serialize_heating_system(spec)[HEATING_SURFACE_KEY] == 70.0


def test_heating_surface_must_be_positive():
    with pytest.raises(ValueError, match="> 0 W/m²"):
        normalize_heating_system(_hp_entry(heating_surface_w_per_m2=0), 0)


def test_heating_surface_is_rejected_on_a_boiler():
    raw = {
        "id": "gas",
        "heat_source": {"type": "gas"},
        "heating_power_kw": 10.0,
        "heating_surface_w_per_m2": 70,
    }
    with pytest.raises(ValueError, match="nur für Wärmepumpen"):
        normalize_heating_system(raw, 0)


def test_apply_places_the_heating_surface_into_the_consumer():
    consumer: dict = {"id": "heizung", "type": "thermal_annual", "thermal": {}}
    apply_heating_system(consumer, normalize_heating_system(_hp_entry(heating_surface_w_per_m2=25), 0))
    assert consumer["thermal"][HEATING_SURFACE_KEY] == 25.0
    gas = normalize_heating_system(
        {"id": "gas", "heat_source": {"type": "gas"}, "heating_power_kw": 10.0}, 0
    )
    apply_heating_system(consumer, gas)
    assert HEATING_SURFACE_KEY not in consumer["thermal"]


# --- migration step dm6.heating_surface ---------------------------------------------------


def _house(profiles: list[tuple[str, int | None, list[str]]]) -> dict:
    out = []
    for pid, building_class, system_ids in profiles:
        thermal = {} if building_class is None else {"building_class": building_class}
        consumers = [
            {"id": f"heizung_{sid}", "type": "thermal_annual", "heating_system_id": sid}
            for sid in system_ids
        ]
        out.append({"id": pid, "thermal": thermal, "consumers": consumers})
    return {"profiles": out}


def _components(*ids: str, with_gas: bool = True) -> dict:
    systems = [
        {"id": sid, "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
         "heating_power_kw": 8.0}
        for sid in ids
    ]
    if with_gas:
        systems.append({"id": "gas", "heat_source": {"type": "gas"}, "heating_power_kw": 10.0})
    return {"earnie_data_model": 6, "heating_systems": systems}


@pytest.mark.parametrize(("building_class", "w_per_m2"), [(1, 25.0), (2, 25.0), (3, 70.0), (4, 85.0)])
def test_suggestion_follows_the_building_class_of_the_house(building_class, w_per_m2):
    (s,) = suggest_heating_surfaces(_components("wp"), _house([("a", building_class, ["wp"])]))
    assert (s.system_id, s.w_per_m2, s.basis) == ("wp", w_per_m2, "reference")


def test_variant_takes_the_highest_class_of_the_houses():
    house = _house([("a", 2, ["wp"]), ("b", 4, [])])
    by_id = {s.system_id: s for s in suggest_heating_surfaces(_components("wp", "variant"), house)}
    assert by_id["wp"].w_per_m2 == 25.0
    assert (by_id["variant"].w_per_m2, by_id["variant"].basis) == (85.0, "all_houses")


def test_without_houses_the_default_class_is_used():
    (s,) = suggest_heating_surfaces(_components("wp"), None)
    assert s.basis == "default"
    assert s.w_per_m2 > 0


def test_step_writes_the_suggestion_and_names_it_in_the_todo():
    docs = {
        "components.json": _components("wp"),
        "house_profiles.json": _house([("a", 3, ["wp"])]),
    }
    before = copy.deepcopy(docs)
    assert step.detect(docs)
    result = step.apply(docs, {})
    assert result.changed_files == ("components.json",)
    systems = {s["id"]: s for s in result.docs["components.json"]["heating_systems"]}
    assert systems["wp"][HEATING_SURFACE_KEY] == 70.0
    assert HEATING_SURFACE_KEY not in systems["gas"]
    assert docs == before  # pure
    assert not step.detect(result.docs)
    (todo,) = step.manual_todos(before, result.docs)
    assert "`wp`: 70 W/m²" in todo.text_de


def test_step_keeps_an_existing_value():
    components = _components("wp", with_gas=False)
    components["heating_systems"][0][HEATING_SURFACE_KEY] = 40.0
    assert not step.detect({"components.json": components})


# --- year model ---------------------------------------------------------------------------


def _year(heat_pump_cop):
    from optimizer.thermal_house import house_year_result

    # Offline climate: a cold winter and a mild spring, daily means repeated over the hours.
    temps = [-8.0] * 60 + [8.0] * 60 + [18.0] * 245
    return house_year_result(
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
        heat_pump_cop=heat_pump_cop,
    )


_SPEC = {"heat_pump_type": "luft", "heating_surface_w_per_m2": 70.0}


def test_year_model_heat_pump_cop_follows_the_outdoor_temperature():
    result = _year(_SPEC)
    cold = result.daily_heat_kwh[10] / result.daily_electric_kwh[10]
    mild = result.daily_heat_kwh[90] / result.daily_electric_kwh[90]
    assert cold < mild
    # Scaled to the JAZ: the year's SPF stays close to the configured 3.5.
    spf = sum(result.daily_heat_kwh) / sum(result.daily_electric_kwh)
    assert spf == pytest.approx(3.5, rel=0.05)


def test_year_model_moves_electricity_into_the_cold_days():
    flat = _year(None)
    by_cop = _year(_SPEC)
    # Same heat pump, same JAZ: the cold days take a larger share of the year's electricity.
    share_flat = sum(flat.daily_electric_kwh[:60]) / sum(flat.daily_electric_kwh)
    share_cop = sum(by_cop.daily_electric_kwh[:60]) / sum(by_cop.daily_electric_kwh)
    assert share_cop > share_flat


def test_year_model_without_cop_keeps_heat_equal_to_electricity_times_jaz():
    result = _year(None)
    for heat, electric in zip(result.daily_heat_kwh, result.daily_electric_kwh):
        assert heat == pytest.approx(electric * 3.5, abs=0.01)


def test_heat_pump_cop_spec_fails_loud_without_heating_surface():
    from optimizer.heat_pump_default_cop import heat_pump_cop_spec

    with pytest.raises(ValueError, match="Heizflächenleistung"):
        heat_pump_cop_spec({"heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}})
    assert heat_pump_cop_spec({"heat_source": {"type": "gas"}}) is None
    spec = heat_pump_cop_spec(
        {
            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
            "heating_surface_w_per_m2": 25.0,
        }
    )
    assert spec == {"heat_pump_type": "erde", "heating_surface_w_per_m2": 25.0}


def test_heat_pump_cop_spec_fails_loud_on_a_zero_heating_surface():
    """Review 2026-12-11: a 0 from the form reached flow_temperature_c as a bare error."""
    from optimizer.heat_pump_default_cop import heat_pump_cop_spec

    with pytest.raises(ValueError, match="Hauskonfigurator"):
        heat_pump_cop_spec(
            {
                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
                "heating_surface_w_per_m2": 0.0,
            }
        )


def test_configurator_skips_the_year_estimate_while_the_heating_surface_is_zero():
    from house_config.heating_systems import HEATING_SURFACE_KEY
    from ui.house_config_profile_thermal_annual import _heating_surface_ready

    heat_pump = {"heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}}
    assert not _heating_surface_ready({**heat_pump, HEATING_SURFACE_KEY: 0.0})
    assert not _heating_surface_ready(heat_pump)
    assert _heating_surface_ready({**heat_pump, HEATING_SURFACE_KEY: 25.0})
    assert _heating_surface_ready({"heat_source": {"type": "gas"}})
