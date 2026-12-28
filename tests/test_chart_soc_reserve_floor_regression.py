"""Chart 1 keeps the planned SoC in line with the reserve floor."""
from __future__ import annotations

import plotly.graph_objects as go
import pandas as pd
import pytest

from optimizer import battery as bat
from optimizer.battery import IDLE_DRAIN_KEY
from optimizer.ess_min_soc import (
    DEVICE_MIN_SOC_KEY,
    hold_mode_with_device_floor,
    planned_mode_as_sent,
)
from optimizer.milp_result import DISCHARGE_FLOOR_SOC_KEY
from optimizer.sim_chart_rows import (
    COL_RESERVE_FLOOR_SOC,
    COL_SOC,
    slot_reserve_above_device,
)
from optimizer.sim_house_batteries import (
    HouseBatteryControl,
    house_chart_row,
    step_house_batteries,
)
from optimizer.simulation import simulate_horizon
from tests.test_ess_mode_soc_underlay import _BATTERY, _chart_df
from tests.test_reserve_price_floor import (
    _BASE_SOC,
    _FLOOR_SOC,
    _SOC_TOL,
    _START,
    _battery,
    _matrix,
    _prepared,
    _reserve,
    _schedule,
)
from ui.chart_soc_underlay import (
    SOC_UNDERLAY_RESERVE_FLOOR,
    _ESS_UNDERLAY_TRACE_NAMES,
    add_ess_mode_soc_underlay_traces,
)
from ui.charts import ChartSlotAxis

_PRICES = [20.0] * 16 + [40.0] * 8
_START_SOC = 18.0
COL_ACTION = "Geplante Batterie-Aktion (kW)"


def _rows(
    battery: dict, prices: list[float] = _PRICES, start_soc: float = _START_SOC
) -> tuple[list[dict], list[dict]]:
    matrix = _matrix(prices, load_kw=1.5)
    schedule = _schedule(matrix, start_soc, battery)
    rows = simulate_horizon(
        matrix,
        start_soc,
        battery_params=battery,
        k_push=5.0,
        verbose=False,
        matrix_prepared=True,
        flexible_consumers=[],
        commit_hours=len(matrix),
        horizon_schedule=schedule,
    )
    return schedule, rows


def _simulated_soc(battery: dict) -> tuple[list[dict], list[float]]:
    schedule, rows = _rows(battery)
    return schedule, [float(row[COL_SOC]) for row in rows] + [float(rows[-1]["_horizon_end_soc"])]


def test_simulated_soc_stops_at_the_device_minimum_soc() -> None:
    battery = {
        **_prepared(_reserve(basis=(20.0, _START)), **{IDLE_DRAIN_KEY: 0.12}),
        DEVICE_MIN_SOC_KEY: _FLOOR_SOC,
    }
    schedule, soc = _simulated_soc(battery)
    assert sum(slot["milp_plan"]["p_discharge"] for slot in schedule) > 0.0, "no discharge planned"
    assert min(soc) >= _FLOOR_SOC - _SOC_TOL


def test_discharge_stops_at_the_reserve_floor_without_the_device_channel() -> None:
    battery = _prepared(_reserve(basis=(20.0, _START)), **{IDLE_DRAIN_KEY: 0.12})
    schedule, soc = _simulated_soc(battery)
    drain_pct = 0.12 * 0.25 / 15.0 * 100.0
    checked = 0
    for t, slot in enumerate(schedule):
        floors = slot.get(DISCHARGE_FLOOR_SOC_KEY)
        if not floors:
            continue
        checked += 1
        assert soc[t + 1] >= min(floors["house"], soc[t]) - drain_pct - _SOC_TOL, f"slot {t}"
    assert checked


def test_no_reserve_leaves_the_discharge_down_to_min_soc() -> None:
    schedule, soc = _simulated_soc(_battery())
    assert not any(DISCHARGE_FLOOR_SOC_KEY in slot for slot in schedule)
    assert min(soc) == pytest.approx(_BASE_SOC, abs=_SOC_TOL)


def test_several_batteries_stop_only_the_battery_with_the_floor() -> None:
    house = [_battery(id="a"), _battery(id="b")]
    controls = tuple(HouseBatteryControl(i, bat.MODE_AUTOMATIK, 0.0) for i in ("a", "b"))
    end, _ = step_house_batteries(
        controls,
        house,
        {"a": 13.0, "b": 13.0},
        pv=0.0,
        con=10.0,
        total_flex=0.0,
        discharge_floors={"a": _FLOOR_SOC},
    )
    assert end["a"] == pytest.approx(_FLOOR_SOC)
    assert end["b"] < _FLOOR_SOC


def test_forced_charge_slot_has_no_reserve_band() -> None:
    charge = bat.steuerbefehl_for_mode(bat.MODE_ZWANGS_LADEN, 5.0)
    hold = bat.steuerbefehl_for_mode(bat.MODE_ENTLADESPERRE, 0.0)
    df = _chart_df([charge, hold, hold, hold], [5.0, 13.0, 13.0, 13.0])
    df[COL_RESERVE_FLOOR_SOC] = [13.0] * 4
    fig = go.Figure()
    add_ess_mode_soc_underlay_traces(
        fig, df, ChartSlotAxis.from_dataframe(df), battery_params=_BATTERY
    )
    name = _ESS_UNDERLAY_TRACE_NAMES[SOC_UNDERLAY_RESERVE_FLOOR]
    traces = [trace for trace in fig.data if trace.name == name]
    assert len(traces) == 1
    first = min(pd.Timestamp(x).replace(tzinfo=None) for x in traces[0].x)
    assert first >= pd.Timestamp(df["slot_datetime"].iloc[1]).replace(tzinfo=None)


def test_plan_shows_a_hold_at_the_device_floor_as_automatik() -> None:
    battery = {**_prepared(_reserve(basis=(20.0, _START))), DEVICE_MIN_SOC_KEY: _FLOOR_SOC}
    _, rows = _rows(battery, [20.0] * 8 + [40.0] * 4 + [20.0] * 8)
    at_floor = [r for r in rows if float(r[COL_SOC]) <= _FLOOR_SOC + 1.0]
    above = [r for r in rows if float(r[COL_SOC]) > _FLOOR_SOC + 1.0]
    assert at_floor
    assert not any("Entladesperre" in r["Steuerbefehl"] for r in at_floor)
    assert any("Entladesperre" in r["Steuerbefehl"] for r in above)


@pytest.mark.parametrize(
    ("soc", "above_device", "device", "expected"),
    [
        (13.0, False, 13.0, bat.MODE_AUTOMATIK),
        (15.0, False, 13.0, bat.MODE_ENTLADESPERRE),
        (13.0, True, 13.0, bat.MODE_ENTLADESPERRE),
        (13.0, False, None, bat.MODE_ENTLADESPERRE),
    ],
)
def test_planned_hold_follows_the_live_conversion(soc, above_device, device, expected) -> None:
    params = _battery() if device is None else {**_battery(), DEVICE_MIN_SOC_KEY: device}
    assert (
        planned_mode_as_sent(
            bat.MODE_ENTLADESPERRE,
            soc=soc,
            battery_params=params,
            reserve_above_device=above_device,
        )
        == expected
    )


@pytest.mark.parametrize("house", [["house"], ["house", "second"]], ids=["one", "several"])
@pytest.mark.parametrize("below", [0.0, 1.0, 2.0])
def test_plan_start_shows_the_mode_the_live_cycle_sends(below, house) -> None:
    """The first plan row shows the same battery mode as the live cycle sends."""
    device = _FLOOR_SOC - below
    primary = {**_prepared(_reserve(basis=(10.0, _START))), DEVICE_MIN_SOC_KEY: device}
    prices = [35.0] * 16 + [40.0] * 8
    matrix = _matrix(prices, load_kw=1.5)
    schedule, rows = _rows(primary, prices, start_soc=device)
    if len(house) == 1:
        command = rows[0]["Steuerbefehl"]
    else:
        slot = schedule[0]
        batteries = [{**primary, "id": "house"}, _battery(id="second")]
        row, _ = house_chart_row(
            matrix[0],
            dict.fromkeys(house, device),
            batteries,
            primary,
            [],
            slot["milp_plan"],
            dict.fromkeys(house, device),
            {},
            {},
            discharge_floors=slot.get(DISCHARGE_FLOOR_SOC_KEY),
            reserve_above_device=slot_reserve_above_device(slot),
        )
        command = row["Steuerbefehl"]
    _, converted = hold_mode_with_device_floor(
        (bat.MODE_ENTLADESPERRE, 0.0, device),
        soc_reading=device,
        battery_params=primary,
        matrix=matrix,
        dt_h=0.25,
    )
    assert converted == (below == 0.0)
    expected = "Automatikbetrieb" if converted else "Entladesperre aktiv"
    assert command == expected


def _band_figure(rows: list[dict]) -> tuple[pd.DataFrame, list[go.Scatter]]:
    df = _chart_df([row["Steuerbefehl"] for row in rows], [float(row[COL_SOC]) for row in rows])
    df[COL_RESERVE_FLOOR_SOC] = [row.get(COL_RESERVE_FLOOR_SOC, float("nan")) for row in rows]
    for column in ("Simulierter SoC A (%)", "Simulierter SoC B (%)"):
        if column in rows[0]:
            df[column] = [row[column] for row in rows]
    if COL_ACTION in rows[0]:
        df[COL_ACTION] = [row[COL_ACTION] for row in rows]
    fig = go.Figure()
    add_ess_mode_soc_underlay_traces(
        fig, df, ChartSlotAxis.from_dataframe(df), battery_params=_BATTERY
    )
    name = _ESS_UNDERLAY_TRACE_NAMES[SOC_UNDERLAY_RESERVE_FLOOR]
    return df, [trace for trace in fig.data if trace.name == name]


def _band_slots(rows: list[dict]) -> set[int]:
    df, traces = _band_figure(rows)
    starts = [pd.Timestamp(x).replace(tzinfo=None) for x in df["slot_datetime"]]
    marked: set[int] = set()
    for trace in traces:
        xs = [pd.Timestamp(x).replace(tzinfo=None) for x in trace.x]
        marked |= {i for i, start in enumerate(starts) if min(xs) <= start < max(xs)}
    return marked


def test_self_consumption_above_the_reserve_floor_has_no_band() -> None:
    battery = _prepared(_reserve(basis=(10.0, _START)))
    _, rows = _rows(battery, [40.0] * 24, start_soc=40.0)
    soc = [float(row[COL_SOC]) for row in rows] + [float(rows[-1]["_horizon_end_soc"])]
    assert all(COL_RESERVE_FLOOR_SOC in row for row in rows), "floor not raised in every slot"
    expected = {t for t in range(len(rows)) if soc[t + 1] <= _FLOOR_SOC + 0.5}
    assert expected, "plan never reaches the floor"
    assert len(expected) < len(rows), "plan never runs above the floor"
    assert _band_slots(rows) == expected


def test_reserve_band_splits_where_the_soc_leaves_the_floor() -> None:
    auto = bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0)
    soc = [20.0, 16.0, 13.0, 13.0, 18.0, 13.0, 13.0]
    rows = [
        {"Steuerbefehl": auto, COL_SOC: value, COL_RESERVE_FLOOR_SOC: 13.0} for value in soc
    ]
    assert _band_slots(rows) == {1, 2, 4, 5, 6}


@pytest.mark.parametrize(
    ("primary", "plant", "expected"),
    [([20.0] * 4, [12.5] * 4, set()), ([20.0, 13.0, 13.0, 13.0], [36.0] * 4, {0, 1, 2, 3})],
    ids=["above_the_floor", "at_the_floor"],
)
def test_last_slot_of_several_batteries_uses_the_primary_soc(primary, plant, expected) -> None:
    auto = bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0)
    rows = [
        {
            "Steuerbefehl": auto,
            COL_SOC: total,
            "Simulierter SoC A (%)": first,
            "Simulierter SoC B (%)": 60.0,
            COL_RESERVE_FLOOR_SOC: 13.0,
        }
        for first, total in zip(primary, plant)
    ]
    assert _band_slots(rows) == expected
    drawn = [float(y) for trace in _band_figure(rows)[1] for y in trace.y]
    assert all(min(primary) <= y <= max(primary) for y in drawn)


@pytest.mark.parametrize(
    ("start", "action_kw", "marked"),
    [(13.0, 3.0, False), (13.0, 0.0, True), (14.5, -3.0, True)],
    ids=["charges_away", "stays", "discharges_to_the_floor"],
)
def test_last_slot_is_judged_by_its_end(start, action_kw, marked) -> None:
    auto = bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0)
    rows = [
        {"Steuerbefehl": auto, COL_SOC: soc, COL_ACTION: action, COL_RESERVE_FLOOR_SOC: 13.0}
        for soc, action in ((30.0, 0.0), (start, action_kw))
    ]
    assert (1 in _band_slots(rows)) is marked
