"""L2: a heat pump's rules stay inside the store the MILP plans L3 with (spec § 4.8).

Regression: the rules moved a heat pump's energy without any thermal bound. A study house
(615 l store, ±2 kWh of electricity around the store's middle) let L2 pull 8.8 kWh forward
into the PV surplus and hold 7 kWh back in a lock, while L3 stayed inside the store. That broke
the fairness rule "same windows and constraints" (§ 3.2) and made L2 − L3 too small for every
house with a heat pump and a store.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from optimizer.hp_store import HP_STORE_CONTEXT_KEY, HpStoreBalance, next_hp_level_kwh
from optimizer.sim_baseline import (
    DEFAULT_RULE_PARAMS,
    RuleHpStore,
    build_rule_based_flex_kw_per_hour,
)
from optimizer.slot_duration import DEFAULT_DT_H, energy_kwh_from_kw
from simulation import reference_ladder

DAY = datetime(2026, 1, 12)
SLOTS = 96
COP = 3.0
HEAT_PUMP = {
    "id": "wp",
    "type": "thermal_annual",
    "nominal_power_kw": 2.0,
    "min_power_kw": 2.0,
    "min_on_quarterhours": 1,
}
TARGET_KWH = 8.0
PLANNED_KW = TARGET_KWH / (SLOTS * DEFAULT_DT_H)
NO_BATTERY = {
    "battery_capacity_kwh": 0.0,
    "efficiency": 1.0,
    "min_soc": 0.0,
    "max_soc": 100.0,
    "max_power_kw": 0.0,
}
EPS = 1e-6


def _slot(index: int) -> datetime:
    return DAY + timedelta(minutes=15 * index)


def _matrix(pv: dict[int, float] | None = None) -> list[dict]:
    return [
        {
            "slot_datetime": _slot(t),
            "date": _slot(t).date(),
            "expected_p_pv": (pv or {}).get(t, 0.0),
            "expected_p_act": 1.0,
        }
        for t in range(SLOTS)
    ]


def _prices(special: dict[int, float] | None = None) -> dict[datetime, float]:
    return {_slot(t): (special or {}).get(t, 20.0) for t in range(2 * SLOTS)}


def _balance(capacity_kwh: float = 4.0, start_kwh: float = 2.0) -> HpStoreBalance:
    """The year model's heat follows the planned profile, so the L1 timing keeps the level."""
    drain = PLANNED_KW * DEFAULT_DT_H * COP
    return HpStoreBalance(
        capacity_kwh=capacity_kwh,
        start_kwh=start_kwh,
        cop=[COP] * SLOTS,
        drain_kwh=[drain] * SLOTS,
    )


def _build(matrix, prices, store: RuleHpStore | None):
    return build_rule_based_flex_kw_per_hour(
        matrix,
        {"wp": TARGET_KWH},
        {"wp": list(range(SLOTS))},
        [HEAT_PUMP],
        {"wp": [1.0] * SLOTS},
        prices,
        DEFAULT_RULE_PARAMS,
        book_indices=list(range(SLOTS)),
        battery_params=NO_BATTERY,
        initial_soc=50.0,
        hp_stores={} if store is None else {"wp": store},
    )


def _levels(balance: HpStoreBalance, kw: list[float]) -> list[float]:
    """Level after each slot without the clamp, so an overfill or a run-dry shows."""
    level = balance.start_kwh
    out = []
    for t, power in enumerate(kw):
        leak = balance.leak_per_slot
        level = (
            (1.0 - leak) * level
            + leak * balance.leak_ref_kwh
            + power * DEFAULT_DT_H * balance.cop[t]
            - balance.drain_kwh[t]
        )
        out.append(level)
    return out


def _kw(result) -> list[float]:
    return [slot["wp"] for slot in result.per_slot]


def test_without_a_store_the_surplus_takes_the_whole_day():
    """The unbounded rule the bug ran on: kept for heat sources without the SE's store."""
    result = _build(_matrix(pv={t: 10.0 for t in range(16)}), _prices(), None)
    assert sum(_kw(result)[:16]) * DEFAULT_DT_H == pytest.approx(TARGET_KWH)


def test_the_surplus_fills_the_store_only_up_to_its_capacity():
    balance = _balance()
    store = RuleHpStore(balance=balance, level_kwh=balance.start_kwh)
    result = _build(_matrix(pv={t: 10.0 for t in range(16)}), _prices(), store)
    kw = _kw(result)
    assert max(_levels(balance, kw)) <= balance.capacity_kwh + EPS
    assert energy_kwh_from_kw(kw) == pytest.approx(TARGET_KWH)
    # It still uses the surplus as far as the store has room.
    assert sum(kw[:16]) * DEFAULT_DT_H > PLANNED_KW * 16 * DEFAULT_DT_H


def test_an_empty_store_runs_the_pump_through_the_lock():
    """A long morning lock: the store runs dry, so the pump runs anyway, like SG-Ready."""
    balance = _balance(start_kwh=0.5)
    store = RuleHpStore(balance=balance, level_kwh=balance.start_kwh)
    locked = {t: 80.0 for t in range(40)}
    result = _build(_matrix(), _prices(locked), store)
    kw = _kw(result)
    assert min(_levels(balance, kw)) >= -EPS
    assert any(kw[t] > 0.0 for t in range(40))
    assert energy_kwh_from_kw(kw) == pytest.approx(TARGET_KWH)


def test_the_store_level_follows_every_booked_slot():
    balance = _balance()
    store = RuleHpStore(balance=balance, level_kwh=balance.start_kwh)
    result = _build(_matrix(pv={t: 10.0 for t in range(16)}), _prices(), store)
    level = balance.start_kwh
    for t, power in enumerate(_kw(result)):
        level = next_hp_level_kwh(balance, level, power * DEFAULT_DT_H * COP, t)
    assert store.level_kwh == pytest.approx(level)


def test_the_leak_counts_in_the_bound():
    """A leak toward a low reference empties the store: the bound must let less heat in."""
    tight = HpStoreBalance(
        capacity_kwh=4.0, start_kwh=4.0, cop=[COP] * SLOTS, drain_kwh=[0.0] * SLOTS,
        leak_per_slot=0.5, leak_ref_kwh=0.0,
    )
    low, high = RuleHpStore(balance=tight, level_kwh=4.0).power_bounds_kw(0)
    assert low == 0.0
    assert high == pytest.approx((4.0 - 2.0) / (COP * DEFAULT_DT_H))


LADDER_PUMP = {"id": "wp", "daily_target_source": "thermal_annual", "nominal_power_kw": 2.0}


def _pump_ctx(balance: HpStoreBalance, day_target_kwh: float) -> dict:
    """An SE context as ``thermal_flex_context`` builds it: slot-aligned year-model electricity."""
    return {
        HP_STORE_CONTEXT_KEY: balance,
        "daily_targets": {DAY.date(): day_target_kwh},
        "slot_energy_kwh": [day_target_kwh / SLOTS] * SLOTS,
        "targets_slot_aligned": True,
    }


def test_the_ladder_gives_only_heat_pumps_with_a_store_balance_one(monkeypatch):
    balance = _balance(start_kwh=1.5)
    consumers = [
        LADDER_PUMP,
        {"id": "gas", "daily_target_source": "thermal_annual", "nominal_power_kw": 2.0},
        {"id": "ev", "type": "ev"},
    ]
    monkeypatch.setattr(
        reference_ladder,
        "_resolve_thermal_flex_contexts",
        lambda matrix, pumps, contexts: {
            "wp": _pump_ctx(balance, TARGET_KWH),
            "gas": {"daily_targets": {}},
        },
    )
    stores = reference_ladder._rule_hp_stores(
        SimpleNamespace(matrix=_matrix()), consumers, list(range(SLOTS))
    )
    assert list(stores) == ["wp"]
    assert stores["wp"].carry_balance is balance
    assert stores["wp"].level_kwh == 1.5
    assert stores["wp"].carry_level_kwh == 1.5


def _ladder_store(monkeypatch, day_target_kwh: float) -> RuleHpStore:
    balance = _balance()
    monkeypatch.setattr(
        reference_ladder,
        "_resolve_thermal_flex_contexts",
        lambda matrix, pumps, contexts: {"wp": _pump_ctx(balance, day_target_kwh)},
    )
    return reference_ladder._rule_hp_stores(
        SimpleNamespace(matrix=_matrix()), [LADDER_PUMP], list(range(SLOTS))
    )["wp"]


def test_the_window_bound_scales_the_days_heat_to_its_target_like_l3(monkeypatch):
    """Review 2026-12-13: L3 scales each day's heat to the day's target; L2 must use the same.

    Half the year model's electricity as the day's target: unscaled, the store would run dry and
    force the pump through every lock; scaled, a pump that delivers the target ends the day where
    it started.
    """
    store = _ladder_store(monkeypatch, TARGET_KWH / 2)
    assert sum(store.balance.drain_kwh) == pytest.approx(TARGET_KWH / 2 * COP)
    half_kw = PLANNED_KW / 2
    for t in range(SLOTS):
        store.book(t, half_kw)
    assert store.level_kwh == pytest.approx(store.carry_balance.start_kwh)


def test_the_next_window_starts_from_the_unscaled_level_like_l3(monkeypatch):
    """L3 carries the level with the unscaled balance (``hp_store_levels_after_window``)."""
    store = _ladder_store(monkeypatch, TARGET_KWH / 2)
    expected = store.carry_balance.start_kwh
    for t in range(SLOTS):
        store.book(t, PLANNED_KW / 2)
        expected = next_hp_level_kwh(
            store.carry_balance, expected, PLANNED_KW / 2 * DEFAULT_DT_H * COP, t
        )
    assert store.next_window_level_kwh == pytest.approx(expected)
    assert store.next_window_level_kwh != pytest.approx(store.level_kwh)


def test_the_ladder_hands_each_window_the_store_level_of_the_one_before(monkeypatch):
    from simulation import engine, engine_scenario

    anchors = [datetime(2025, 1, 12), datetime(2025, 1, 13), datetime(2025, 1, 14)]
    started_with: list[dict] = []

    def fake_window(_anchor, soc, **kwargs):
        started_with.append(dict(kwargs["hp_store_kwh"]))
        level = kwargs["hp_store_kwh"].get("wp", 0.0) + 1.0
        return reference_ladder._WindowResult([], {}, soc, [], [], 0, {}, {"wp": level})

    monkeypatch.setattr(engine, "list_simulation_anchors", lambda *_args: anchors)
    monkeypatch.setattr(engine_scenario, "_flexible_consumers_from_scenario", lambda _params: [])
    monkeypatch.setattr(engine_scenario, "_scenario_to_battery_params", lambda _params: {})
    monkeypatch.setattr(engine_scenario, "scenario_standby_power_kw", lambda _params: 0.0)
    monkeypatch.setattr("config.get_backtesting_feed_in_settings", lambda runtime_override=None: None)
    monkeypatch.setattr(reference_ladder, "_shape_source", lambda _cache, _params: None)
    monkeypatch.setattr(reference_ladder, "_window_rows", fake_window)
    monkeypatch.setattr(
        reference_ladder, "validate_window_consumption", lambda _rows, _meta: SimpleNamespace(ok=True)
    )
    monkeypatch.setattr(reference_ladder.PlausibilityReport, "add", lambda _self, _result: None)
    reference_ladder._compute_ladder_step(
        pd.Timestamp("2025-01-12"),
        pd.Timestamp("2025-01-14"),
        {},
        pd.DataFrame(),
        SimpleNamespace(load=lambda: None),
        initial_soc=50.0,
        horizon_mode="fixed_24h",
        rule_params=DEFAULT_RULE_PARAMS,
    )
    assert started_with == [{}, {"wp": 1.0}, {"wp": 2.0}]


# --- review 2026-12-13: the day's heat comes from the book's part of the day, like L3 --------


def _two_day_matrix() -> list[dict]:
    from tests.test_susi_p7_se_store import _DAY as P7_DAY

    rows = []
    for offset in range(2):
        day = P7_DAY + timedelta(days=offset)
        for hour in range(24):
            rows.append(
                {
                    "hour": hour,
                    "date": day,
                    "slot_datetime": datetime.combine(day, datetime.min.time()) + timedelta(hours=hour),
                    "k_act": 20.0,
                    "price_buy": 0.2,
                    "expected_p_act": 0.5,
                    "expected_p_pv": 0.0,
                    "consumption_mode": "profile_spec",
                }
            )
    return rows


def _real_pump_context(matrix):
    from house_config.planning_flex_bridge import planning_thermal_to_milp
    from optimizer.thermal_flex_context import resolve_thermal_flex_contexts
    from tests.test_susi_p7_se_store import _profile, _pump

    pump = _pump(heat_storage={"volume_liters": 800.0, "tolerance_c": 20.0})
    consumer = planning_thermal_to_milp(dict(pump))
    ctx = resolve_thermal_flex_contexts(matrix, [consumer], _profile(pump))[consumer["id"]]
    return consumer, ctx


def test_l2_scales_with_the_same_day_energy_as_l3_on_a_book_that_cuts_both_days():
    """A sunrise-like book (12:00 to 12:00): each date's target counts only its book slots."""
    from optimizer.milp_horizon import _build_milp_model
    from optimizer.thermal_flex_milp import (
        _add_one_thermal_flex_consumer,
        thermal_effective_kwh_by_day,
    )

    matrix = _two_day_matrix()
    book = list(range(12, 36))
    consumer, ctx = _real_pump_context(matrix)
    battery = {
        "min_soc": 10.0, "max_soc": 100.0, "max_power_kw": 0.1,
        "battery_capacity_kwh": 0.1, "efficiency": 0.95,
    }
    remaining = {consumer["id"]: sum(ctx["slot_energy_kwh"][t] for t in book)}
    model = _build_milp_model(matrix, len(matrix), battery, 50.0, [consumer], 0.0, remaining, {})
    l3 = _add_one_thermal_flex_consumer(model, matrix, book, consumer, ctx, running_day=None)

    l2 = thermal_effective_kwh_by_day(matrix, book, consumer, ctx, dt_h=model.dt_h)

    assert l2 == pytest.approx(l3)
    for day, kwh in l2.items():
        book_part = sum(ctx["slot_energy_kwh"][t] for t in book if matrix[t]["date"] == day)
        assert kwh == pytest.approx(book_part, abs=1e-3)
        # The whole date's target is what the first fix wrongly scaled to.
        assert kwh < ctx["daily_targets"][day] - 1e-3


def test_the_ladder_store_on_a_cut_book_keeps_a_pump_that_follows_the_model_level(monkeypatch):
    """With the right day energy, a pump that runs like the year model ends where it started."""
    matrix = _two_day_matrix()
    book = list(range(12, 36))
    consumer, ctx = _real_pump_context(matrix)
    monkeypatch.setattr(
        reference_ladder, "_resolve_thermal_flex_contexts",
        lambda _matrix, _pumps, _contexts: {consumer["id"]: ctx},
    )
    store = reference_ladder._rule_hp_stores(SimpleNamespace(matrix=matrix), [consumer], book)[
        consumer["id"]
    ]
    for t in book:
        store.book(t, ctx["slot_energy_kwh"][t] / DEFAULT_DT_H)
    assert store.level_kwh == pytest.approx(store.carry_balance.start_kwh, abs=1e-6)
