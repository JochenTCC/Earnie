"""HeatControl P6: the building as a second, leaky level beside the store (design § 8.8)."""
from __future__ import annotations

from types import SimpleNamespace

import pulp
import pytest

from optimizer.thermal_store_model import (
    BuildingLevelModel,
    StoreLevelModel,
    StoreSegment,
    add_building_level,
    add_store_level,
)


def _solve(prices: list[float], store: StoreLevelModel, building: BuildingLevelModel | None,
           max_heat_kwh: float = 10.0, segments: bool = False):
    """Buy heat per slot at ``prices`` into the store; the building takes heat from the store."""
    prob = pulp.LpProblem("toy", pulp.LpMinimize)
    buy = [pulp.LpVariable(f"buy_{t}", 0.0, max_heat_kwh) for t in range(len(prices))]
    prob += pulp.lpSum(p * h for p, h in zip(prices, buy))
    model = SimpleNamespace(prob=prob)
    book = list(range(len(prices)))
    house = add_building_level(model, "h", building, book) if building is not None else None
    flows = house.flows_at if house is not None else None
    if segments:
        level = add_store_level(
            model, "s", store, book, lambda _t: 0.0,
            generator_kwh_at=lambda t: buy[t], house_flows_at=flows,
        )
    else:
        level = add_store_level(model, "s", store, book, lambda t: buy[t], house_flows_at=flows)
    assert prob.solve(pulp.PULP_CBC_CMD(msg=0)) == pulp.LpStatusOptimal
    return [b.varValue or 0.0 for b in buy], level, house


def _store(n: int, need: float, **kw) -> StoreLevelModel:
    base = dict(
        capacity_kwh=4.0, start_kwh=2.0, efficiency=1.0, drain_kwh=[need] * n, terminal_min_kwh=2.0
    )
    return StoreLevelModel(**{**base, **kw})


def _building(n: int, need: float, **kw) -> BuildingLevelModel:
    base = dict(
        capacity_kwh=20.0, start_kwh=10.0, target_kwh=10.0, leak_per_slot=0.0,
        need_kwh=[need] * n, charge_max_kwh=[10.0] * n, terminal_min_kwh=10.0,
    )
    return BuildingLevelModel(**{**base, **kw})


def test_without_flows_the_building_stays_at_the_target():
    prices = [1.0] * 4
    buy, level, house = _solve(prices, _store(4, 2.0), _building(4, 2.0))
    assert sum(buy) == pytest.approx(8.0)
    for slot in range(4):
        assert house.level.level_kwh(slot) == pytest.approx(10.0)
        assert house.flow_kwh(slot) == pytest.approx(0.0)
    assert level.slack_kwh() == pytest.approx(0.0)


def test_cheap_heat_is_stored_in_the_building():
    """The store alone holds 2 kWh above its start; the building takes the rest of the cheap slot."""
    prices = [1.0, 10.0, 10.0, 10.0]
    alone, _level, _ = _solve(prices, _store(4, 2.0), None)
    with_house, level, house = _solve(prices, _store(4, 2.0), _building(4, 2.0))
    assert alone[0] == pytest.approx(4.0)  # need of slot 0 plus the store's room
    assert with_house[0] == pytest.approx(8.0)  # the whole need of the window, at once
    assert house.level.level_kwh(0) == pytest.approx(14.0)
    assert sum(with_house[1:]) == pytest.approx(0.0)  # loss-free: the same heat, cheaper
    assert level.slack_kwh() == pytest.approx(0.0)
    assert house.level.slack_kwh() == pytest.approx(0.0)


def test_the_comfort_band_bounds_the_building():
    prices = [1.0] + [10.0] * 7
    _buy, _level, house = _solve(
        prices, _store(8, 2.0), _building(8, 2.0, capacity_kwh=12.0), max_heat_kwh=30.0
    )
    assert max(house.level.level_kwh(slot) for slot in range(8)) <= 12.0 + 1e-6
    assert house.level.slack_kwh() == pytest.approx(0.0)


def test_the_charge_rate_caps_the_extra_heat():
    prices = [1.0, 10.0, 10.0, 10.0]
    _buy, _level, house = _solve(
        prices, _store(4, 2.0), _building(4, 2.0, charge_max_kwh=[3.0] * 4)
    )
    assert house.flow_kwh(0) == pytest.approx(1.0)  # 3 kWh into the house, 2 of them its need
    assert house.level.level_kwh(0) == pytest.approx(11.0)


def test_the_building_gives_heat_back_by_taking_less():
    """Expensive first slots: the house cools inside its band instead of buying heat."""
    prices = [10.0, 10.0, 1.0, 1.0]
    buy, _level, house = _solve(prices, _store(4, 2.0, start_kwh=0.0, terminal_min_kwh=0.0), _building(4, 2.0))
    assert buy[0] == pytest.approx(0.0)
    assert buy[1] == pytest.approx(0.0)
    assert house.level.level_kwh(1) == pytest.approx(6.0)
    assert house.level.level_kwh(3) == pytest.approx(10.0)  # back at the target at the end


def test_losses_make_storing_in_the_building_cost():
    """A leaky house gives back part of the extra heat to the outside; a small spread does not pay."""
    prices = [9.8] + [10.0] * 7
    _buy, _level, house = _solve(
        prices, _store(8, 2.0), _building(8, 2.0, leak_per_slot=0.05)
    )
    assert house.level.level_kwh(0) == pytest.approx(10.0)


def test_the_flows_reach_the_sink_segments():
    """With COP segments the building's extra heat leaves the store like any draw.

    A slot drains before it charges, so heat bought in a slot reaches the house from the next
    slot on; over two cheap slots the house takes what the store cannot hold.
    """
    n = 5
    store = _store(
        n, 2.0, capacity_kwh=4.0, start_kwh=2.0,
        segments=(StoreSegment(2.0, [3.0] * n), StoreSegment(2.0, [3.0] * n)),
    )
    prices = [1.0, 1.0, 10.0, 10.0, 10.0]
    alone, _level, _ = _solve(prices, store, None, segments=True)
    buy, level, house = _solve(prices, store, _building(n, 2.0), segments=True)
    assert level.slack_kwh() == pytest.approx(0.0)
    assert house.level.level_kwh(1) > 10.0
    assert sum(buy[:2]) > sum(alone[:2]) + 1e-6
    assert sum(buy) == pytest.approx(sum(alone))


def test_invalid_building_fails_loud():
    with pytest.raises(ValueError, match="Komfortbands"):
        _building(2, 1.0, target_kwh=25.0)
    with pytest.raises(ValueError, match="Kapazität"):
        _building(2, 1.0, capacity_kwh=0.0, target_kwh=0.0)
    with pytest.raises(ValueError, match="negativ"):
        _building(2, -1.0)


def test_a_leaky_building_does_not_sit_below_its_target():
    """Below the target the house would lose less heat: that is a lower room temperature, not a
    shift, so the plan gains nothing by cooling it on flat prices."""
    prices = [2.0] * 4
    buy, _level, house = _solve(prices, _store(4, 2.0), _building(4, 2.0, leak_per_slot=0.1))
    assert sum(buy) == pytest.approx(8.0)
    for slot in range(4):
        assert house.level.level_kwh(slot) >= 10.0 - 1e-6


def test_heat_above_the_target_leaks():
    building = _building(3, 0.0, start_kwh=14.0, need_kwh=[0.0] * 3, charge_max_kwh=[0.0] * 3,
                         leak_per_slot=0.1, terminal_min_kwh=None)
    _buy, _level, house = _solve([1.0] * 3, _store(3, 0.0, terminal_min_kwh=None), building)
    expected = 14.0
    for slot in range(3):
        expected = expected - 0.1 * (expected - 10.0)
        assert house.level.level_kwh(slot) == pytest.approx(expected)
