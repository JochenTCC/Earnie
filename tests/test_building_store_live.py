"""HeatControl P6 in Live: EHAL function, room temperature start, MILP level and room offset."""
from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ehal.heat_fields import KIND_ROOM_TEMP, KIND_SET_ROOM_OFFSET
from optimizer.building_store import ComfortBand
from optimizer.thermal_live_building import (
    BUILDING_SOURCE_INCOMPLETE,
    BUILDING_SOURCE_MEASURED,
    BUILDING_SOURCE_NO_STORE,
    BUILDING_SOURCE_NOT_MAPPED,
    BUILDING_SOURCE_OFF,
    BUILDING_SOURCE_ROOM_IMPLAUSIBLE,
    BUILDING_SOURCE_ROOM_NO_VALUE,
    LiveBuilding,
    building_function_state,
    need_kw_by_hour,
    resolve_live_building,
    room_offset_k,
    room_offsets,
)
from optimizer.thermal_store_model import StoreLevelVars

_CID = "wp_heating"
OFFSET_KEY = f"heatpump.{_CID}.{KIND_SET_ROOM_OFFSET}"
_BAND_FIELDS = {"comfort_below_k": 0.5, "comfort_above_k": 1.0}


def _consumer(bindings: dict[str, str], **thermal) -> dict:
    return {
        "id": _CID,
        "name": "WP",
        "type": "thermal_annual",
        "ehal_bindings": dict(bindings),
        "thermal": {
            "living_area_m2": 150.0,
            "building_mass": "schwer",
            "target_temp_c": 21.5,
            "heating_limit_c": 15.0,
            **thermal,
        },
    }


_MAPPED = {KIND_ROOM_TEMP: "Earnie_Raum_Temp", OFFSET_KEY: ""}


def _resolve(consumer: dict, *, has_store: bool = True, room: float | None = 21.0):
    return resolve_live_building(
        consumer,
        consumer["thermal"],
        has_store=has_store,
        room_temp_c=room,
        heat_loss_kw_per_k=0.15,
        ambient_c=[0.0, 5.0, 16.0],
        gain_kw_by_hour=[0.5, 0.5, 0.5],
        heat_power_kw=6.0,
    )


# --- EHAL function and resolution ------------------------------------------------------------


def test_the_function_needs_room_temperature_and_offset():
    assert building_function_state(_consumer({}))[0] == "not_configured"
    # The room temperature alone is a feedback read (P1), not a start of P6.
    assert building_function_state(_consumer({KIND_ROOM_TEMP: "T"}))[0] == "not_configured"
    state, missing = building_function_state(_consumer({OFFSET_KEY: ""}))
    assert (state, missing) == ("incomplete", (KIND_ROOM_TEMP,))
    assert building_function_state(_consumer(_MAPPED))[0] == "available"


def test_without_a_comfort_band_nothing_changes():
    assert _resolve(_consumer(_MAPPED)) == (None, BUILDING_SOURCE_OFF)


def test_the_house_stays_passive_until_everything_is_there(caplog):
    with caplog.at_level(logging.INFO):
        assert _resolve(_consumer({}, **_BAND_FIELDS)) == (None, BUILDING_SOURCE_NOT_MAPPED)
        assert _resolve(_consumer({OFFSET_KEY: ""}, **_BAND_FIELDS)) == (
            None, BUILDING_SOURCE_INCOMPLETE
        )
        assert _resolve(_consumer(_MAPPED, **_BAND_FIELDS), has_store=False) == (
            None, BUILDING_SOURCE_NO_STORE
        )
        assert _resolve(_consumer(_MAPPED, **_BAND_FIELDS), room=None) == (
            None, BUILDING_SOURCE_ROOM_NO_VALUE
        )
        # A hub default of 0 °C is no room temperature to plan from.
        assert _resolve(_consumer(_MAPPED, **_BAND_FIELDS), room=0.0) == (
            None, BUILDING_SOURCE_ROOM_IMPLAUSIBLE
        )
    text = caplog.text
    assert "unplausibel" in text
    assert "unvollständig gemappt" in text
    assert "nur neben einem Wärmespeicher" in text
    assert "liefert aber keinen Wert" in text


def test_a_mapped_house_with_a_reading_is_planned():
    building, source = _resolve(_consumer(_MAPPED, comfort_area_share=0.5, **_BAND_FIELDS))
    assert source == BUILDING_SOURCE_MEASURED
    assert building.room_temp_c == 21.0
    assert building.capacity_kwh_per_k == pytest.approx(150.0 * 0.13 * 0.5)
    assert building.charge_max_kw == pytest.approx(3.0)
    # Need: share × (H × (target − T_out) − gains), none above the heating limit.
    assert building.need_kw_by_hour == [
        pytest.approx(0.5 * (0.15 * 21.5 - 0.5)),
        pytest.approx(0.5 * (0.15 * 16.5 - 0.5)),
        0.0,
    ]


def test_the_level_starts_at_the_measured_room_temperature_and_ends_at_the_target():
    building, _ = _resolve(_consumer(_MAPPED, **_BAND_FIELDS), room=20.8)
    model = building.level_model([0, 0, 1, 2], 0.25)
    c = building.capacity_kwh_per_k
    assert model.capacity_kwh == pytest.approx(c * 1.5)
    assert model.start_kwh == pytest.approx(c * (20.8 - 21.0))  # below the band: 21.0 is its bottom
    assert model.target_kwh == pytest.approx(c * 0.5)
    assert model.terminal_min_kwh == pytest.approx(c * 0.5)
    assert model.leak_per_slot == pytest.approx(0.25 * 0.15 / c)
    assert model.need_kwh[2] == pytest.approx(building.need_kw_by_hour[1] * 0.25)


def test_no_need_above_the_heating_limit():
    band = ComfortBand(0.5, 0.5, 1.0)
    assert need_kw_by_hour(
        band, target_c=21.0, heating_limit_c=15.0, heat_loss_kw_per_k=0.2,
        ambient_c=[15.0, 20.0], gain_kw_by_hour=None,
    ) == [0.0, 0.0]


# --- room offset ----------------------------------------------------------------------------


def _building(**kw) -> LiveBuilding:
    base = dict(
        band=ComfortBand(0.5, 1.0, 1.0), capacity_kwh_per_k=10.0, target_c=21.5,
        room_temp_c=21.5, heat_loss_kw_per_k=0.15, need_kw_by_hour=[1.0], charge_max_kw=6.0,
    )
    return LiveBuilding(**{**base, **kw})


def _levels(kwh: list[float]):
    return StoreLevelVars(
        levels={slot: SimpleNamespace(varValue=v) for slot, v in enumerate(kwh)}, slack={}
    )


def test_the_offset_is_the_planned_room_temperature_an_hour_ahead():
    building = _building()
    # Level 5 kWh = target; one hour (4 slots) ahead the plan is 3 kWh above: +0.3 K.
    levels = _levels([5.5, 6.0, 7.0, 8.0, 9.0])
    assert room_offset_k(building, levels, [0, 1, 2, 3, 4], 0.25) == pytest.approx(0.3)
    # Inside the band: never below −below or above +above.
    assert room_offset_k(building, _levels([0.0] * 4), [0, 1, 2, 3], 0.25) == pytest.approx(-0.5)
    assert room_offset_k(building, _levels([40.0] * 4), [0, 1, 2, 3], 0.25) == pytest.approx(1.0)


def test_room_offsets_from_the_model():
    model = SimpleNamespace(
        dt_h=0.25,
        live_building_levels={
            _CID: (_building(), SimpleNamespace(level=_levels([4.0] * 4)), [0, 1, 2, 3])
        },
    )
    assert room_offsets(model) == {_CID: pytest.approx(-0.1)}
    assert room_offsets(SimpleNamespace(dt_h=0.25)) == {}


# --- writes ---------------------------------------------------------------------------------


def test_the_offset_is_written_when_mapped():
    from integrations.loxone_writes import _flexible_consumer_output_values

    consumer = _consumer({OFFSET_KEY: ""})
    values = _flexible_consumer_output_values(
        consumer, {_CID: 0.0}, {}, room_offsets={_CID: 0.7}
    )
    assert values == {OFFSET_KEY: 0.7}
    assert _flexible_consumer_output_values(consumer, {_CID: 0.0}, {}, room_offsets={}) == {
        OFFSET_KEY: 0.0
    }
    assert _flexible_consumer_output_values(consumer, {_CID: 0.0}, {}) == {}


def test_the_signal_catalog_offers_the_offset_as_optional_write():
    from ehal.signal_catalog import iter_catalog_entries

    house = {"profiles": [{"id": "p", "consumers": [_consumer({})]}]}
    entries = [e for e in iter_catalog_entries(house, {}) if e.ehal_id == OFFSET_KEY]
    assert [(e.direction, e.is_required) for e in entries] == [("write", False)]


def test_the_ha_watchdog_sets_the_offset_to_zero():
    from ehal.push_signals import Signal
    from integrations.ha_carrier_yaml import _watchdog_automation

    sig = Signal(group="Waermepumpe", ehal_id=OFFSET_KEY, old_name="", title="x", digital=False)
    text = "\n".join(_watchdog_automation([sig], None, timeout_s=300, boolean_invert={}))
    assert f"ENTITY_heatpump_{_CID}_set_temperature_room_offset" in text
    assert "value: 0" in text


# --- Live MILP --------------------------------------------------------------------------------


def _cheap_hours_kwh(model, matrix) -> float:
    from tests.test_thermal_store_model import _CHEAP_HOURS, _power

    return sum(
        _power(model, t) * 0.25
        for t in range(len(matrix))
        if matrix[t]["slot_datetime"].hour in _CHEAP_HOURS
    )


def test_live_charges_the_building_in_the_cheap_hours():
    from tests.test_thermal_store_model import _plan, _solve_live

    # A store without boost (42–47 °C, 10 kWh) cannot hold the day's heat of the cheap hours.
    small = replace(_plan(44.0), boost_k=0.0)
    plain_model, matrix = _solve_live(small)
    building = _building(
        band=ComfortBand(1.0, 1.0, 1.0), need_kw_by_hour=[1.0] * 24, room_temp_c=21.5,
    )
    # The harness's draw is all space heat; the building's need equals it.
    plan = replace(
        small,
        building=building,
        building_source=BUILDING_SOURCE_MEASURED,
        space_kw_by_hour=[1.0] * len(small.draw_kw_by_hour),
    )
    model, matrix = _solve_live(plan)
    _building_, levels, book = model.live_building_levels[_CID]
    assert levels.level.slack_kwh() == pytest.approx(0.0, abs=1e-6)
    assert _cheap_hours_kwh(model, matrix) > _cheap_hours_kwh(plain_model, matrix) + 1e-3
    # The house is warmer than the target right after the cheap hours and back at the end.
    after_cheap = max(t for t in book if matrix[t]["slot_datetime"].hour == 5)
    assert building.temp_c(levels.level.level_kwh(after_cheap)) > 21.5 + 1e-3
    assert building.temp_c(levels.level.level_kwh(book[-1])) >= 21.5 - 1e-6
    _store, store_levels = model.live_store_levels[_CID]
    assert store_levels.slack_kwh() == pytest.approx(0.0, abs=1e-6)


def test_live_without_a_building_is_unchanged():
    from tests.test_thermal_store_model import _plan, _solve_live

    model, _matrix = _solve_live(_plan(44.0))
    assert model.live_building_levels is None


# --- the Live store plan reads the room temperature ----------------------------------------


@pytest.fixture
def live_house(monkeypatch):
    """H, COP scale and gains of the house without the archive (no network in tests)."""
    from optimizer.thermal_parameters import SOURCE_YEAR_SIM, ThermalParameters

    monkeypatch.setattr(
        "optimizer.thermal_parameters.house_thermal_parameters",
        lambda *_a, **_k: ThermalParameters(2025, 3000.0, 0.15, SOURCE_YEAR_SIM, heat_pump_cop_scale=1.0),
    )
    monkeypatch.setattr(
        "optimizer.thermal_live_gains.live_gain_kw_by_hour",
        lambda *_a, horizon, **_k: ([0.0] * horizon, "none"),
    )


def _store_consumer(bindings: dict[str, str], **thermal) -> dict:
    consumer = _consumer(bindings, **thermal)
    consumer["nominal_power_kw"] = 2.0
    consumer["heat_source"] = {"type": "heat_pump", "heat_pump_type": "erde"}
    consumer["thermal"].update(
        {
            "persons": 2,
            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
            "heating_surface_w_per_m2": 25.0,
            "heat_storage": {
                "volume_liters": 500.0, "heat_loss_kw_per_k": 0.02, "setpoint_c": 45.0,
                "tolerance_c": 5.0,
            },
        }
    )
    return consumer


def _live_plan(consumer: dict, values: dict[str, float | None]):
    from unittest.mock import patch

    from optimizer.thermal_live_store import plan_live_store_for_thermal_consumer

    with patch(
        "integrations.loxone_client.fetch_loxone_generic_value",
        side_effect=lambda io_name: values.get(str(io_name)),
    ):
        return plan_live_store_for_thermal_consumer(
            consumer,
            house_profile={"consumers": [consumer], "latitude": 47.4, "longitude": 9.7},
            ambient_forecast_c=[2.0] * 4,
            solar_forecast_kw=[0.0] * 4,
        )


def test_the_live_plan_starts_the_house_at_the_measured_room_temperature(live_house):
    plan = _live_plan(_store_consumer(_MAPPED, **_BAND_FIELDS), {"Earnie_Raum_Temp": 21.2})
    assert plan.building_source == BUILDING_SOURCE_MEASURED
    assert plan.building.room_temp_c == pytest.approx(21.2)
    assert plan.building.charge_max_kw > 0.0


def test_the_live_plan_without_a_reading_keeps_the_house_passive(live_house):
    plan = _live_plan(_store_consumer(_MAPPED, **_BAND_FIELDS), {})
    assert plan.building is None
    assert plan.building_source == BUILDING_SOURCE_ROOM_NO_VALUE


def test_observability_records_the_building_only_with_a_comfort_band(live_house):
    from unittest.mock import patch

    from optimizer.thermal_live_store import build_heat_storage_observability

    def snapshot(consumer, values):
        with patch(
            "integrations.loxone_client.fetch_loxone_generic_value",
            side_effect=lambda io_name: values.get(str(io_name)),
        ):
            return build_heat_storage_observability(
                consumer,
                house_profile={"consumers": [consumer], "latitude": 47.4, "longitude": 9.7},
                ambient_forecast_c=[2.0] * 4,
                solar_forecast_kw=[0.0] * 4,
            )

    plain = snapshot(_store_consumer(_MAPPED), {"Earnie_Raum_Temp": 21.2})
    assert "building" not in plain
    item = snapshot(_store_consumer(_MAPPED, **_BAND_FIELDS), {"Earnie_Raum_Temp": 21.2})
    assert item["building"]["source"] == BUILDING_SOURCE_MEASURED
    assert item["building"]["room_temp_c"] == pytest.approx(21.2)


def test_the_store_gives_the_house_its_building_need_not_the_simulated_space_heat(live_house):
    """The store drain holds the building level's need, so ``less`` never credits the store
    with heat the drain did not take (review finding on the P6 commit)."""
    from optimizer.thermal_live_level import _draw_with_building_need

    plan = _live_plan(
        _store_consumer(_MAPPED, comfort_area_share=0.5, **_BAND_FIELDS), {"Earnie_Raum_Temp": 21.2}
    )
    assert plan.building is not None
    draw = plan.hourly_draw_at_min_kw()
    store_draw = _draw_with_building_need(plan, draw)
    share = plan.building.band.area_share
    need = plan.building.need_kw_by_hour
    for hour, kw in enumerate(draw):
        rest = kw - share * plan.space_kw_by_hour[hour]
        assert store_draw[hour] == pytest.approx(rest + need[hour])
        # The drain always covers the most the house may take less.
        assert store_draw[hour] >= need[hour] - 1e-9
    passive = replace(plan, building=None)
    assert _draw_with_building_need(passive, draw) == draw
