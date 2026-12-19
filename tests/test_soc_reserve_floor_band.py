"""Chart 1: yellow-orange band on the SoC line where the plan raised the SoC floor (reserve)."""
from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go
import pytest

from optimizer import battery as bat
from optimizer.ess_min_soc import DEVICE_MIN_SOC_KEY
from optimizer.milp_result import RESERVE_FLOOR_SOC_KEY
from optimizer.sim_chart_rows import COL_RESERVE_FLOOR_SOC, _chart_row_from_schedule_slot
from tests.test_ess_mode_soc_underlay import _BATTERY, _chart_df
from tests.test_reserve_price_floor import (
    _BASE_SOC,
    _FLOOR_SOC,
    _SOC_TOL,
    _matrix,
    _prepared,
    _reserve,
    _schedule,
)
from ui.chart_colors import COLOR_SOC_RESERVE_FLOOR
from ui.chart_soc_underlay import (
    ESS_UNDERLAY_HOLD,
    SOC_UNDERLAY_RESERVE_FLOOR,
    _ESS_UNDERLAY_TRACE_NAMES,
    add_ess_mode_soc_underlay_traces,
)
from ui.charts import ChartSlotAxis

_PRICE_STEP = [24.0] * 4 + [18.0] * 2 + [24.0] * 2 + [35.0] * 8
_FLOOR_NAME = _ESS_UNDERLAY_TRACE_NAMES[SOC_UNDERLAY_RESERVE_FLOOR]


def _floor_traces(fig: go.Figure) -> list:
    return [trace for trace in fig.data if trace.name == _FLOOR_NAME]


# --- plan: raised floor per schedule slot -------------------------------------------------


def test_schedule_marks_the_slots_with_the_raised_reserve_floor() -> None:
    schedule = _schedule(_matrix(_PRICE_STEP), _BASE_SOC, _prepared(_reserve(state="empty")))
    # The reserve pays from slot 6 on (24 ct > 18 ct / eta^2 from slots 4-5); the bound at the
    # end of slot 5 already carries it.
    for t in range(5):
        assert RESERVE_FLOOR_SOC_KEY not in schedule[t], f"slot {t} marked"
    for t in range(5, 16):
        assert schedule[t][RESERVE_FLOOR_SOC_KEY] == pytest.approx(_FLOOR_SOC, abs=_SOC_TOL)


def test_flat_prices_mark_no_slot() -> None:
    schedule = _schedule(_matrix([30.0] * 16), _BASE_SOC, _prepared(_reserve(state="empty")))
    assert not any(RESERVE_FLOOR_SOC_KEY in slot for slot in schedule)


def test_device_minimum_soc_alone_marks_no_slot() -> None:
    # Once Earnie wrote set_ess_min_soc the device holds the floor in every slot; the band still
    # shows only the slots where the reserve pays.
    battery = {**_prepared(_reserve()), DEVICE_MIN_SOC_KEY: _FLOOR_SOC}
    schedule = _schedule(_matrix([30.0] * 16), _FLOOR_SOC, battery)
    assert not any(RESERVE_FLOOR_SOC_KEY in slot for slot in schedule)


def test_device_minimum_soc_keeps_the_marks_of_the_paying_slots() -> None:
    plain = _prepared(_reserve(state="empty"))
    device = {**plain, DEVICE_MIN_SOC_KEY: _FLOOR_SOC}
    marked = [
        [t for t, slot in enumerate(_schedule(_matrix(_PRICE_STEP), _FLOOR_SOC, battery))
         if RESERVE_FLOOR_SOC_KEY in slot]
        for battery in (plain, device)
    ]
    assert marked[0], "reserve pays in no slot"
    assert marked[1] == marked[0]


def test_chart_row_carries_the_raised_floor() -> None:
    battery = _prepared(_reserve(state="empty"))
    matrix = _matrix(_PRICE_STEP)
    schedule = _schedule(matrix, _BASE_SOC, battery)
    _, held_row, _, _ = _chart_row_from_schedule_slot(matrix[10], _FLOOR_SOC, battery, [], schedule[10])
    _, free_row, _, _ = _chart_row_from_schedule_slot(matrix[2], _BASE_SOC, battery, [], schedule[2])
    assert held_row[COL_RESERVE_FLOOR_SOC] == pytest.approx(_FLOOR_SOC, abs=_SOC_TOL)
    assert COL_RESERVE_FLOOR_SOC not in free_row


# --- chart: band on the SoC line ----------------------------------------------------------


def test_raised_floor_draws_a_yellow_orange_band_over_the_ess_underlay() -> None:
    hold = bat.steuerbefehl_for_mode(bat.MODE_ENTLADESPERRE, 0.0)
    auto = bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0)
    df = _chart_df([auto, hold, hold, auto], [40.0, 30.0, 30.0, 29.0])
    df[COL_RESERVE_FLOOR_SOC] = [math.nan, 30.0, 30.0, math.nan]
    fig = go.Figure()
    add_ess_mode_soc_underlay_traces(fig, df, ChartSlotAxis.from_dataframe(df), battery_params=_BATTERY)
    floor = _floor_traces(fig)
    assert len(floor) == 1
    assert floor[0].line.color == COLOR_SOC_RESERVE_FLOOR
    hold_traces = [t for t in fig.data if t.name == _ESS_UNDERLAY_TRACE_NAMES[ESS_UNDERLAY_HOLD]]
    assert hold_traces, "ESS underlay lost"
    # narrower than the ESS band and drawn after it, so both stay visible
    assert floor[0].line.width < hold_traces[0].line.width
    assert list(fig.data).index(floor[0]) > list(fig.data).index(hold_traces[0])
    # only the slots with a raised floor: from the start of slot 1 to the end of slot 2
    xs = [pd.Timestamp(x).replace(tzinfo=None) for x in floor[0].x]
    slots = [pd.Timestamp(x).replace(tzinfo=None) for x in df["slot_datetime"]]
    assert min(xs) >= slots[1]
    assert max(xs) <= slots[3]


def test_no_floor_column_or_values_draw_no_band() -> None:
    auto = bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0)
    df = _chart_df([auto, auto], [40.0, 39.0])
    fig = go.Figure()
    add_ess_mode_soc_underlay_traces(fig, df, ChartSlotAxis.from_dataframe(df), battery_params=_BATTERY)
    assert not _floor_traces(fig)
    df[COL_RESERVE_FLOOR_SOC] = [math.nan, math.nan]
    fig = go.Figure()
    add_ess_mode_soc_underlay_traces(fig, df, ChartSlotAxis.from_dataframe(df), battery_params=_BATTERY)
    assert not _floor_traces(fig)
