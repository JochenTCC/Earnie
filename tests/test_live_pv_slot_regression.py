"""Regression: the plan used the PV forecast for the current slot, the control the measurement (review December 2026)."""
from __future__ import annotations

from typing import Any

import pytest

from data import live_consumption, live_pv_slot
from integrations import ehal_live, ehal_live_inv
from optimizer.inv_ac_power_limit import allocate_inv_ac_limits_kw
from optimizer.milp import milp_optimizer
from optimizer.milp_inverter import house_balance_pv_kw, raw_pv_kw_by_inverter


def _inverter(inv_id: str, **extra: Any) -> dict[str, Any]:
    return {"id": inv_id, "label": inv_id, "type": "hybrid", "ac_connection": "grid_tied", "control": "full",
            "efficiency": 0.97, "max_ac_power_kw": 8.0, **extra}  # fmt: skip


def _pv(pv_id: str, inv_id: str, kwp: float = 10.0) -> dict[str, Any]:
    return {"id": pv_id, "label": pv_id, "pv_kwp": kwp, "pv_tilt": 30.0, "pv_azimuth": 180.0, "inverter_id": inv_id}


_BATTERY = {
    "id": "bat", "battery_capacity_kwh": 10.0, "min_soc": 10.0, "max_soc": 100.0, "max_charge_power_kw": 5.0,
    "max_discharge_power_kw": 5.0, "max_power_kw": 5.0, "efficiency": 0.95, "standby_power_kw": 0.0, "control": "full",
    "inverter_id": "a", "ac_connection": "grid_tied",
}  # fmt: skip


class Plant:
    """Configured plant, measured power per inverter and the state of the last write."""

    def __init__(self) -> None:
        self.inverters = [_inverter("a")]
        self.pv_systems = [_pv("roof", "a")]
        self.scoped_w: dict[str, float] = {}
        self.house_export_kw: float | None = None

    def row(self, forecast: dict[str, float], *, k_push: float = 5.0) -> dict[str, Any]:
        return {"hour": 12, "expected_p_pv": sum(forecast.values()), "expected_p_pv_by_system": dict(forecast),
                "expected_p_act": 0.5, "k_act": 25.0, "k_push_act": k_push}  # fmt: skip

    def apply(self, row: dict[str, Any], pv_kw: float, *, grid: float = 0.5, battery: float = 0.0) -> dict[str, Any]:
        live = {"pv": pv_kw, "grid": grid, "battery": battery, "house": pv_kw + grid + battery}
        snapshot = live_consumption.build_consumption_snapshot(live, {})
        return live_consumption.apply_live_snapshot_to_matrix(
            [row], snapshot, baseload_kw=snapshot["baseload_kw"]
        )[0]

    def balance_kw(self, row: dict[str, Any]) -> float:
        return house_balance_pv_kw(row, inverters=self.inverters, pv_systems=self.pv_systems)


@pytest.fixture
def plant(monkeypatch: pytest.MonkeyPatch) -> Plant:
    from optimizer import live_export_limit

    state = Plant()
    monkeypatch.setattr("config.get_flexible_consumers", lambda *_a, **_k: [])
    monkeypatch.setattr("config.get_planning_inverters", lambda: state.inverters)
    monkeypatch.setattr("config.get_planning_pv_systems", lambda: state.pv_systems)
    monkeypatch.setattr(ehal_live, "collect_scoped_pv_live_w", lambda: dict(state.scoped_w))
    monkeypatch.setattr(live_export_limit, "load_house_doc", lambda: {})
    monkeypatch.setattr(live_export_limit, "plant_max_export_power_kw", lambda _doc: state.house_export_kw)
    monkeypatch.setattr(live_pv_slot, "_last_export_cap_kw", None)
    monkeypatch.setattr(ehal_live_inv, "_curtailed_ids", frozenset())
    return state


@pytest.mark.parametrize(("forecast", "measured"), [(5.0, 0.6), (0.6, 5.0), (0.0, 1.2), (3.0, 0.0)])
def test_the_plan_balances_the_measured_pv(plant: Plant, forecast: float, measured: float) -> None:
    row = plant.apply(plant.row({"roof": forecast}), measured)
    assert row["expected_p_pv"] == measured
    assert plant.balance_kw(row) == pytest.approx(measured)
    assert row["expected_p_pv_by_system_raw"] == {"roof": forecast}


def test_two_inverters_follow_their_own_measurement(plant: Plant) -> None:
    plant.inverters = [_inverter("a"), _inverter("b", efficiency=0.9)]
    plant.pv_systems = [_pv("east", "a", 6.0), _pv("west", "a", 3.0), _pv("shed", "b")]
    plant.scoped_w = {"inv.a.sens_inv_power_pv": 3000.0, "inv.b.sens_inv_power_pv": 1000.0}
    measured = 3.0 * 0.97 + 1.0 * 0.9
    row = plant.apply(plant.row({"east": 1.0, "west": 3.0, "shed": 4.0}), measured)
    assert row["expected_p_pv_by_system"] == pytest.approx({"east": 0.75, "west": 2.25, "shed": 1.0})
    night_forecast = plant.apply(plant.row({"east": 0.0, "west": 0.0, "shed": 0.0}), measured)
    assert night_forecast["expected_p_pv_by_system"] == pytest.approx({"east": 2.0, "west": 1.0, "shed": 1.0})


def test_a_plant_sum_is_split_by_the_forecast(plant: Plant) -> None:
    """OpenEMS measures the plant only."""
    plant.inverters = [_inverter("a"), _inverter("b", efficiency=0.9)]
    plant.pv_systems = [_pv("roof", "a"), _pv("shed", "b")]
    row = plant.apply(plant.row({"roof": 3.0, "shed": 1.0}), 1.9)
    assert plant.balance_kw(row) == pytest.approx(1.9)
    by_system = row["expected_p_pv_by_system"]
    assert by_system["roof"] == pytest.approx(3 * by_system["shed"])


def test_an_island_inverter_keeps_its_forecast(plant: Plant) -> None:
    plant.inverters = [_inverter("a"), _inverter("hut", ac_connection="island")]
    plant.pv_systems = [_pv("roof", "a"), _pv("panel", "hut", 1.0)]
    row = plant.apply(plant.row({"roof": 3.0, "panel": 0.4}), 1.0)
    assert row["expected_p_pv_by_system"]["panel"] == 0.4
    assert plant.balance_kw(row) == pytest.approx(1.0)


# --- curtailed PV: the measurement hides the surplus ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("house_cap", "k_push", "grid", "battery", "expected"),
    [
        (4.0, 5.0, -3.9, 0.0, 6.0),  # at the static limit of the house
        (4.0, 5.0, -1.0, 0.0, 2.0),  # below it: nothing is held down
        (None, -2.0, 0.1, 0.0, 6.0),  # negative price
        (None, -2.0, 1.5, 0.0, 2.0),  # negative price, but the house draws from the grid
        (None, -2.0, 0.0, 1.0, 2.0),  # the battery covers the house: no surplus
        (None, 5.0, -3.9, 0.0, 2.0),
    ],
)
def test_the_forecast_stays_only_while_the_export_is_held_down(plant, house_cap, k_push, grid, battery, expected):
    plant.house_export_kw = house_cap
    row = plant.apply(plant.row({"roof": 6.0}, k_push=k_push), 2.0 * 0.97, grid=grid, battery=battery)
    assert row["expected_p_pv_by_system"]["roof"] == pytest.approx(expected)
    assert row["expected_p_pv"] == pytest.approx(2.0 * 0.97, abs=0.01)


def test_the_limit_of_the_last_cycle_still_holds_at_the_measurement(plant: Plant) -> None:
    live_pv_slot.note_export_cap(0.0)
    row = plant.apply(plant.row({"roof": 6.0}), 0.5, grid=0.0)
    assert row["expected_p_pv_by_system"]["roof"] == 6.0


def test_curtailment_does_not_oscillate(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    """6 kW available, 0.5 kW load, full battery, negative feed-in price: the AC limit stays, cycle after cycle."""
    limit, limits = 8.0, []
    for _cycle in range(5):
        measured = min(6.0 * 0.97, limit)
        rows = [plant.row({"roof": 6.0}, k_push=-2.0) for _ in range(4)]
        rows[0] = plant.apply(rows[0], measured, grid=0.5 - measured)
        result = milp_optimizer(
            rows, current_hour=12, current_soc=100.0, battery_params=[_BATTERY], k_push=-2.0, verbose=False, consumers=[],
            consumer_remaining_kwh=None, charging_contexts=None, inverter_params=plant.inverters, pv_systems=plant.pv_systems,
        )  # fmt: skip
        limit = allocate_inv_ac_limits_kw(
            inverters=plant.inverters, writable_ids={"a"}, plant_curtail_kw=result[5].get("p_pv_curtail") or 0.0,
            matrix_row=rows[0], pv_systems=plant.pv_systems, pv_kwp_by_inverter={"a": 10.0},
            force_discharge_kw_by_inverter={"a": 5.0}, planned_discharge_by_inverter={}, planned_charge_by_inverter={},
        )["a"]  # fmt: skip
        monkeypatch.setattr(ehal_live_inv, "_curtailed_ids", frozenset({"a"} if limit < 8.0 else ()))
        limits.append(limit)
    assert limits == pytest.approx([0.5] * 5, abs=0.02)


@pytest.mark.parametrize("fails", [False, True])
def test_a_lowered_ac_limit_is_remembered_until_the_release(plant, monkeypatch, fails):
    """The write loop itself: only a successful write counts."""
    released = {"inv.a.set_inv_ac_power_limit": 8000.0}

    def fields(*, plant_curtail_kw, **_kwargs):
        return {"inv.a.set_inv_ac_power_limit": 500.0} if plant_curtail_kw else released

    class Adapter:
        def write_mapped_fields(self, _fields):
            return object() if fails else None

    monkeypatch.setattr(ehal_live_inv, "_inv_limit_fields_w", fields)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "get_network_adapter", Adapter)
    monkeypatch.setattr(ehal_live, "persist_write_error", lambda _error: None)
    monkeypatch.setattr(ehal_live, "build_ehal_write_records", lambda *_a, **_k: [])
    ehal_live_inv.write_inv_ac_limits_from_plan(plant_curtail_kw=5.0)
    assert ehal_live_inv.curtailed_inverter_ids() == (frozenset() if fails else {"a"})
    ehal_live_inv.write_inv_ac_limits_from_plan(plant_curtail_kw=0.0)
    assert ehal_live_inv.curtailed_inverter_ids() == frozenset()


# --- effect on the decision ----------------------------------------------------------------------------------------


def test_the_battery_covers_the_house_when_the_sun_is_gone(plant: Plant) -> None:
    """Forecast 0.55 kW, measured 0, house 0.3 kW: the plan must discharge now, else the control holds the battery."""
    rows = [plant.row({"roof": 0.55}) for _ in range(4)]
    for row in rows:
        row["expected_p_act"] = 0.3
    rows[0] = plant.apply(rows[0], 0.0, grid=0.3)
    raw = raw_pv_kw_by_inverter(rows[0], inverters=plant.inverters, pv_systems=plant.pv_systems)
    assert raw == {"a": 0.0}
    result = milp_optimizer(
        rows, current_hour=12, current_soc=60.0, battery_params=[_BATTERY], k_push=5.0, verbose=False, consumers=[],
        consumer_remaining_kwh=None, charging_contexts=None, inverter_params=plant.inverters, pv_systems=plant.pv_systems,
    )  # fmt: skip
    assert result[5]["p_discharge"] > 0.2
