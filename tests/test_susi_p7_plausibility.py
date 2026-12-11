"""SUSI P7 review fix: the SE plausibility check counts a heat pump store in heat.

The MILP books the pump's heat with the slot's COP and rod heat as heat (day floor in heat);
the book is the year model's electricity. The check converts the delivered heat back with the
year model's COP over the window (``simulation.plausibility.plausibility_flex_kwh``).
"""
from __future__ import annotations

from datetime import datetime

import pytest

from optimizer.hp_store import HP_STORE_CONTEXT_KEY, HpStoreBalance
from simulation.plausibility import PLAUSIBILITY_HP_COP_KEY, plausibility_flex_kwh

_PUMP = {"id": "wp", "name": "WP", "daily_target_source": "thermal_annual"}
_ROD = {
    "id": "wp_heating_rod",
    "name": "WP Heizstab",
    "daily_target_source": "heating_rod",
    "parent_id": "wp",
    "parent_heat_electric": True,
    "parent_heat_efficiency": 3.5,
}
_T0 = datetime(2026, 1, 14, 10, 0)
_T1 = datetime(2026, 1, 14, 10, 15)
# Year model: 1 kWh in each slot at COP 2 and 4 → 6 kWh heat for 2 kWh, window COP 3.
_COP = {"wp": {_T0.isoformat(): [2.0, 1.0], _T1.isoformat(): [4.0, 1.0]}}


def _rows(pump_kw: tuple[float, float], rod_kw: tuple[float, float] = (0.0, 0.0)) -> list[dict]:
    from optimizer.targets import consumer_column_name

    pump, rod = consumer_column_name(_PUMP), consumer_column_name(_ROD)
    return [
        {"slot_datetime": _T0, pump: pump_kw[0], rod: rod_kw[0]},
        {"slot_datetime": _T1, pump: pump_kw[1], rod: rod_kw[1]},
    ]


def test_heat_made_in_the_better_slot_counts_as_the_books_electricity():
    # 1.5 kWh in the COP-4 slot = 6 kWh heat, the year model's whole window.
    rows = _rows((0.0, 6.0))
    delivered = {"wp": 1.5}

    out = plausibility_flex_kwh(delivered, [_PUMP], rows=rows, hp_cop=_COP)

    assert out == {"wp": pytest.approx(2.0)}


def test_rod_heat_counts_inside_the_pump_at_the_windows_cop():
    # 0.5 kWh pump at COP 4 (2 kWh heat) plus 1 kWh rod heat → 3 kWh heat / COP 3.
    rows = _rows((0.0, 2.0), rod_kw=(4.0, 0.0))
    delivered = {"wp": 0.5, "wp_heating_rod": 1.0}

    out = plausibility_flex_kwh(delivered, [_PUMP, _ROD], rows=rows, hp_cop=_COP)

    assert out == {"wp": pytest.approx(1.0), "wp_heating_rod": 0.0}


def test_without_a_cop_per_slot_the_rod_keeps_the_jaz():
    out = plausibility_flex_kwh({"wp": 2.0, "wp_heating_rod": 3.5}, [_PUMP, _ROD])
    assert out == {"wp": 2.0, "wp_heating_rod": pytest.approx(1.0)}


def test_pump_energy_on_a_slot_without_cop_fails_loud():
    rows = _rows((1.0, 0.0))
    rows[0]["slot_datetime"] = datetime(2026, 1, 14, 9, 0)
    with pytest.raises(ValueError, match="ohne COP"):
        plausibility_flex_kwh({"wp": 0.25}, [_PUMP], rows=rows, hp_cop=_COP)


def test_cop_without_rows_fails_loud():
    with pytest.raises(ValueError, match="ohne die Zeilen"):
        plausibility_flex_kwh({"wp": 0.25}, [_PUMP], hp_cop=_COP)


def test_window_without_model_electricity_uses_the_mean_cop():
    cop = {"wp": {_T0.isoformat(): [2.0, 0.0], _T1.isoformat(): [4.0, 0.0]}}
    out = plausibility_flex_kwh({"wp": 0.25}, [_PUMP], rows=_rows((1.0, 0.0)), hp_cop=cop)
    assert out == {"wp": pytest.approx(0.25 * 2.0 / 3.0)}


def test_window_check_accepts_a_pump_that_saves_electricity_with_the_cop(monkeypatch):
    from simulation import plausibility

    # Year model 10 kWh per slot; the plan makes all 60 kWh heat at COP 4 with 15 kWh.
    rows = _rows((0.0, 60.0))
    cop = {"wp": {_T0.isoformat(): [2.0, 10.0], _T1.isoformat(): [4.0, 10.0]}}
    meta = {
        "window_end": _T1,
        "consumption_source": "profile_spec",
        "spec_total_kwh": 20.0,
        "spec_baseload_kwh": 0.0,
        "spec_flex_targets_kwh": {"wp": 20.0},
        "_flexible_consumers": [_PUMP],
        PLAUSIBILITY_HP_COP_KEY: cop,
    }
    monkeypatch.setattr(plausibility, "baseload_kwh_from_chart_rows", lambda *_a, **_k: 0.0)
    monkeypatch.setattr(plausibility, "_fixed_load_kwh_in_rows", lambda *_a: 0.0)

    result = plausibility.validate_window_consumption(rows, meta)

    # Counted as electricity the window would read 15 of 20 kWh and fail.
    assert result.optimized_flex_kwh == pytest.approx(20.0)
    assert result.ok


def test_anchor_step_stashes_cop_and_model_electricity(monkeypatch):
    from simulation import anchor_step

    balance = HpStoreBalance(capacity_kwh=5.0, start_kwh=2.0, cop=[2.0, 4.0], drain_kwh=[2.0, 4.0])
    monkeypatch.setattr(
        anchor_step,
        "_resolve_thermal_flex_contexts",
        lambda *_a: {"wp": {HP_STORE_CONTEXT_KEY: balance}},
    )
    monkeypatch.setattr(anchor_step, "is_thermal_flex_consumer", lambda c: c["id"] == "wp")
    meta: dict = {}

    anchor_step._stash_heat_pump_cop(
        meta, [{"slot_datetime": _T0}, {"slot_datetime": _T1}], [_PUMP], {}
    )

    assert meta[PLAUSIBILITY_HP_COP_KEY] == {
        "wp": {_T0.isoformat(): [2.0, 1.0], _T1.isoformat(): [4.0, 1.0]}
    }
    other: dict = {}
    anchor_step._stash_heat_pump_cop(other, [{"slot_datetime": _T0}], [], {})
    assert other == {}


def test_sunrise_window_cop_covers_only_the_book(monkeypatch):
    """Review 2026-12-11: the full-horizon rows include slots before the book (SA0 to SA1)."""
    from optimizer.targets import consumer_column_name
    from simulation import anchor_step

    before = datetime(2026, 1, 14, 9, 45)
    pump = consumer_column_name(_PUMP)
    rows = [{"slot_datetime": before, pump: 0.0}, *_rows((0.0, 6.0))]
    # The pre-book slot has a poor COP and model electricity; it must not dilute the book's COP 3.
    cop = {"wp": {before.isoformat(): [1.0, 10.0], **_COP["wp"]}}
    meta = {"step_slot_datetimes": [_T0, _T1], PLAUSIBILITY_HP_COP_KEY: cop}
    monkeypatch.setattr(anchor_step, "_delivered_flex_kwh_from_rows", lambda *_a, **_k: {"wp": 1.5})

    anchor_step._stash_sunrise_full_horizon_flex(meta, rows, [_PUMP])

    assert meta["plausibility_optimized_flex_kwh"] == pytest.approx(2.0)
