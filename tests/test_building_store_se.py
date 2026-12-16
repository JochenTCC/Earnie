"""HeatControl P6 in the Szenarien-Explorer: comfort band, house level, L2 rule and carry."""
from __future__ import annotations

import pytest

from house_config.house_thermal import normalize_house_thermal
from house_config.planning_flex_bridge import planning_thermal_to_milp
from optimizer.building_store import comfort_band
from optimizer.hp_store import (
    HP_STORE_CONTEXT_KEY,
    HpHouseBalance,
    HpStoreBalance,
    hp_store_balance,
    house_carry_key,
    house_flow_bounds_kwh,
    next_hp_level_kwh,
    next_hp_levels_kwh,
)
from optimizer.slot_duration import DEFAULT_DT_H
from optimizer.thermal_house import house_capacity_kwh_per_k
from optimizer.thermal_flex_context import resolve_thermal_flex_contexts
from tests.test_hp_store import _matrix, _profile, _pump

_STORE = {"volume_liters": 500.0, "tolerance_c": 4.0, "heat_loss_kw_per_k": 0.002}
_H = 0.2


def _band(**extra) -> dict:
    return {"comfort_below_k": 0.5, "comfort_above_k": 1.0, **extra}


# --- Configuration


def test_without_the_comfort_band_the_balance_is_unchanged() -> None:
    pump = _pump(heat_storage=_STORE)
    plain = hp_store_balance("wp_heating", pump, [0.5] * 4, [4.0] * 4, start_levels_kwh=None)
    zero = hp_store_balance(
        "wp_heating", {**pump, "comfort_below_k": 0.0, "comfort_above_k": 0.0},
        [0.5] * 4, [4.0] * 4, start_levels_kwh=None,
    )
    assert comfort_band(pump) is None
    assert plain.house is None
    assert zero == plain


def test_the_house_beside_a_store_is_its_own_level() -> None:
    pump = _pump(heat_storage=_STORE, **_band(comfort_area_share=0.5))
    balance = hp_store_balance(
        "wp_heating", pump, [0.5] * 4, [4.0] * 4, start_levels_kwh=None,
        house_heat_loss_kw_per_k=_H, input_power_kw=1.6,
    )
    house = balance.house
    per_k = house_capacity_kwh_per_k(157.0, None) * 0.5
    assert house.capacity_kwh == pytest.approx(per_k * 1.5)
    assert house.target_kwh == pytest.approx(per_k * 0.5)
    assert house.start_kwh == pytest.approx(house.target_kwh)
    # The time constant does not depend on the share: H and C scale alike.
    assert house.leak_per_slot == pytest.approx(DEFAULT_DT_H * _H / (per_k / 0.5))
    assert house.charge_max_kwh == [pytest.approx(1.6 * 4.0 * 0.5 * DEFAULT_DT_H)] * 4
    need = house.need_kwh(balance.drain_kwh)
    assert need[0] == pytest.approx(0.5 * (2.0 - house.hot_water_kwh))
    # The store itself is the one of P4.
    plain = hp_store_balance(
        "wp_heating", _pump(heat_storage=_STORE), [0.5] * 4, [4.0] * 4, start_levels_kwh=None
    )
    assert (balance.capacity_kwh, balance.start_kwh, balance.leak_per_slot) == (
        plain.capacity_kwh, plain.start_kwh, plain.leak_per_slot
    )


def test_without_a_store_the_level_is_the_comfort_band() -> None:
    pump = _pump(**_band())
    balance = hp_store_balance(
        "wp_heating", pump, [0.5] * 4, [4.0] * 4, start_levels_kwh=None,
        house_heat_loss_kw_per_k=_H,
    )
    per_k = house_capacity_kwh_per_k(157.0, None)
    assert balance.house is None
    assert balance.capacity_kwh == pytest.approx(per_k * 1.5)
    assert balance.leak_ref_kwh == pytest.approx(per_k * 0.5)
    assert balance.start_kwh == pytest.approx(balance.leak_ref_kwh)
    assert balance.leak_above_ref_only
    # Below the target nothing leaks back in; above it the excess leaks.
    below = balance.leak_ref_kwh - 1.0
    assert next_hp_level_kwh(balance, below, 0.0, 0) == pytest.approx(below - 2.0)
    above = balance.leak_ref_kwh + 1.0
    assert next_hp_level_kwh(balance, above, 2.0, 0) == pytest.approx(
        above - balance.leak_per_slot
    )


def test_the_house_level_is_carried_under_its_own_key() -> None:
    pump = _pump(heat_storage=_STORE, **_band())
    balance = hp_store_balance(
        "wp_heating", pump, [0.5] * 4, [4.0] * 4,
        start_levels_kwh={"wp_heating": 1.0, house_carry_key("wp_heating"): 3.0},
        house_heat_loss_kw_per_k=_H, input_power_kw=1.6,
    )
    assert balance.start_kwh == pytest.approx(1.0)
    assert balance.house.start_kwh == pytest.approx(3.0)


def test_missing_inputs_fail_loud() -> None:
    with pytest.raises(ValueError, match="Wärmeverlust"):
        hp_store_balance("wp_heating", _pump(**_band()), [0.5], [4.0], start_levels_kwh=None)
    with pytest.raises(ValueError, match="Leistung"):
        hp_store_balance(
            "wp_heating", _pump(heat_storage=_STORE, **_band()), [0.5], [4.0],
            start_levels_kwh=None, house_heat_loss_kw_per_k=_H,
        )


def test_the_house_block_validates_the_comfort_band() -> None:
    base = {"living_area_m2": 140.0}
    assert "comfort_below_k" not in normalize_house_thermal(base, label="t")
    out = normalize_house_thermal({**base, **_band(comfort_area_share=0.6)}, label="t")
    assert (out["comfort_below_k"], out["comfort_above_k"], out["comfort_area_share"]) == (0.5, 1.0, 0.6)
    with pytest.raises(ValueError, match="comfort_below_k"):
        normalize_house_thermal({**base, "comfort_below_k": -0.5}, label="t")
    with pytest.raises(ValueError, match="comfort_area_share"):
        normalize_house_thermal({**base, **_band(comfort_area_share=1.5)}, label="t")
    # Below the UI's minimum: a stored value the number input could not show.
    with pytest.raises(ValueError, match="comfort_area_share"):
        normalize_house_thermal({**base, **_band(comfort_area_share=0.01)}, label="t")
    with pytest.raises(ValueError, match="Wohnfläche"):
        normalize_house_thermal({"living_area_m2": 0.0, **_band()}, label="t")


# --- MILP


@pytest.fixture
def fixed_heat_loss(monkeypatch):
    """H of the house without the archive calibration (no network in tests)."""
    from types import SimpleNamespace

    monkeypatch.setattr(
        "optimizer.thermal_parameters.house_thermal_parameters",
        lambda *_a, **_k: SimpleNamespace(house_heat_loss_kw_per_k=_H),
    )


def _dear_hours_kwh(pump_source: dict) -> tuple[float, object]:
    from tests.test_hp_store import _solve

    model, ctx, _on = _solve(pump_source)
    dear = sum(
        (model.consumer_p["wp_heating"][hour].varValue or 0.0)
        if "wp_heating" in model.consumer_p
        else (model.consumer_on["wp_heating"][hour].varValue or 0.0)
        for hour in range(8, 21)
    )
    return dear, (model, ctx)


def test_the_se_shifts_more_heat_with_the_building_as_a_store(fixed_heat_loss) -> None:
    small_store = {"volume_liters": 200.0, "tolerance_c": 2.0, "heat_loss_kw_per_k": 0.001}
    without, _ = _dear_hours_kwh(_pump(heat_storage=small_store))
    with_house, (model, ctx) = _dear_hours_kwh(
        _pump(heat_storage=small_store, comfort_below_k=1.0, comfort_above_k=1.0)
    )
    assert ctx[HP_STORE_CONTEXT_KEY].house is not None
    assert with_house < without
    slack = model.hp_store_slack[house_carry_key("wp_heating")]
    assert sum((b.varValue or 0.0) + (a.varValue or 0.0) for b, a in slack) == pytest.approx(
        0.0, abs=1e-6
    )


def test_the_se_context_builds_the_house_level_from_the_house(fixed_heat_loss) -> None:
    pump = _pump(heat_storage=_STORE, **_band())
    consumer = planning_thermal_to_milp(pump)
    contexts = resolve_thermal_flex_contexts(_matrix(), [consumer], _profile(pump))
    house = contexts["wp_heating"][HP_STORE_CONTEXT_KEY].house
    assert house is not None
    assert house.leak_per_slot > 0.0
    assert len(house.charge_max_kwh) == 24


# --- L2 rule and carry


def _rule_balance() -> HpStoreBalance:
    house = HpHouseBalance(
        capacity_kwh=10.0, start_kwh=4.0, target_kwh=4.0, leak_per_slot=0.0, area_share=1.0,
        hot_water_kwh=0.0, charge_max_kwh=[3.0] * 3,
    )
    return HpStoreBalance(
        capacity_kwh=4.0, start_kwh=2.0, cop=[4.0] * 3, drain_kwh=[1.0] * 3, leak_ref_kwh=2.0,
        house=house,
    )


def test_the_rule_puts_the_store_excess_into_the_house() -> None:
    balance = _rule_balance()
    store, house = next_hp_levels_kwh(balance, 2.0, 4.0, 3.0, 0)
    # Store free = 2 + 3 − 1 = 4, two above its reference; the house takes them (rate 3 − need 1).
    assert (store, house) == (pytest.approx(2.0), pytest.approx(6.0))


def test_the_rule_takes_heat_back_only_from_an_empty_store() -> None:
    balance = _rule_balance()
    assert next_hp_levels_kwh(balance, 1.5, 4.0, 0.0, 0) == (pytest.approx(0.5), pytest.approx(4.0))
    store, house = next_hp_levels_kwh(balance, 0.5, 4.0, 0.0, 0)
    assert (store, house) == (pytest.approx(0.0), pytest.approx(3.5))


def test_the_house_widens_the_rules_power_bounds() -> None:
    from optimizer.sim_reference_flex import RuleHpStore

    balance = _rule_balance()
    alone = RuleHpStore(balance=HpStoreBalance(**{**balance.__dict__, "house": None}), level_kwh=0.5)
    with_house = RuleHpStore(balance=balance, level_kwh=0.5, house_kwh=4.0)
    low_alone, high_alone = alone.power_bounds_kw(0)
    low, high = with_house.power_bounds_kw(0)
    assert low < low_alone
    assert high > high_alone
    _free, least, most = house_flow_bounds_kwh(balance, 4.0, 0)
    assert (least, most) == (pytest.approx(-1.0), pytest.approx(2.0))


def test_levels_after_window_carry_the_house(monkeypatch) -> None:
    from types import SimpleNamespace

    from optimizer.targets import consumer_column_name
    from simulation import anchor_step

    consumer = planning_thermal_to_milp(_pump())
    balance = _rule_balance()
    monkeypatch.setattr(
        anchor_step, "_resolve_thermal_flex_contexts",
        lambda *_a: {"wp_heating": {HP_STORE_CONTEXT_KEY: balance}},
    )
    column = consumer_column_name(consumer)
    rows = [{column: 3.0 / (4.0 * DEFAULT_DT_H)}]  # 3 kWh of heat
    after = anchor_step.hp_store_levels_after_window(
        [SimpleNamespace()], rows, [consumer], {}, {"wp_heating": 2.0}
    )
    assert after == {
        "wp_heating": pytest.approx(2.0),
        house_carry_key("wp_heating"): pytest.approx(6.0),
    }
