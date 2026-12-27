"""Thermal loads that the plan adds again are not counted twice in the measured base load."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from data import cons_data_store as store
from data import profile_manager as pm
from data.cons_data_house_profile import cons_data_consumer_ids
from data.modeled_climate import ModeledClimateContext
from opendata.http import ApiUnreachableError

BASE_KW = 0.5
HOUR = 14
PLAN_SLOT = datetime(2026, 7, 27, HOUR)
MONDAYS = ("2026-07-06", "2026-07-13")
ACTUAL_KW = {"2026-07-06": 1.2, "2026-07-13": 0.4}
REFERENCE_KW = 0.3


def _heat_pump(**extra) -> dict:
    return {"id": "wp", "label": "Haus Wärme", "type": "thermal_annual",
            "nominal_power_kw": 2.0, **extra}


def _house(consumers: list[dict], *, cooling: bool = False) -> dict:
    return {
        "id": "home", "latitude": 47.4, "longitude": 9.7, "timezone_name": "Europe/Vienna",
        "cooling_enabled": cooling, "consumers": consumers,
    }


AIR_CONDITIONING = _house([_heat_pump(cooling={"type": "split"})], cooling=True)
UNPLANNED_HEAT_PUMP = _house([_heat_pump(optimizer_flex=False)])
CASES = pytest.mark.parametrize(
    ("house", "flex", "column"),
    [
        (AIR_CONDITIONING, [{"id": "wp", "daily_target_source": "thermal_annual"}], "wp_cooling"),
        (UNPLANNED_HEAT_PUMP, [], "wp"),
    ],
    ids=["air-conditioning", "heat-pump-optimizer-flex-false"],
)


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """``plan(house, flex, rows)`` → (base load in the profile, planned kW) of ``PLAN_SLOT``."""
    paths = {name: str(tmp_path / f"{name}.csv") for name in ("base", "total", "flex")}
    monkeypatch.setattr(pm, "consumption_profiles_file", lambda: paths["base"])
    monkeypatch.setattr(pm, "total_consumption_profiles_file", lambda: paths["total"])
    monkeypatch.setattr(pm, "flexible_consumer_profiles_file", lambda: paths["flex"])
    monkeypatch.setattr("optimizer.absent_mode.resolve_live_absent_skip_ids", lambda _p: set())

    def _actual(_self, *args) -> float:
        slot = args[-1]
        return ACTUAL_KW[slot.strftime("%Y-%m-%d")] if slot.hour == HOUR else 0.0

    monkeypatch.setattr(ModeledClimateContext, "cooling_kw_at", _actual)
    monkeypatch.setattr(ModeledClimateContext, "thermal_consumer_kw_at", _actual)
    monkeypatch.setattr(
        "optimizer.house_cooling._reference_year_hourly_kw", lambda _c, _p: [REFERENCE_KW] * 8760
    )
    monkeypatch.setattr(
        "data.consumption_profiles._modeled_consumer_hourly_kw",
        lambda _c, *, hours: [REFERENCE_KW] * hours,
    )

    def _run(house: dict, flex: list[dict], rows: pd.DataFrame) -> tuple[float, float]:
        monkeypatch.setattr(
            pm.config, "get_resolved_runtime_settings", lambda: {"_house_profile": house}
        )
        monkeypatch.setattr(pm.config, "get_flexible_consumers", lambda: flex)
        monkeypatch.setattr(
            "data.cons_data_house_profile.resolve_runtime_house_profile", lambda: house
        )
        monkeypatch.setattr(
            "data.cons_data_house_profile.expected_cons_data_consumer_ids",
            lambda: cons_data_consumer_ids(house),
        )
        monkeypatch.setattr(store, "load_cons_data", lambda *_a, **_k: rows)
        pm.generate_consumption_profile()
        profile = pd.read_csv(paths["base"], sep=";").set_index(["Month", "Weekday", "Hour"])
        key = (PLAN_SLOT.month, PLAN_SLOT.weekday(), PLAN_SLOT.hour)
        return profile["Consumption"].loc[key], pm._load_consumption_profile([PLAN_SLOT])[0]

    return _run


def _rows(baseload_kw: dict[str, float], source: str, **columns: dict[str, float]) -> pd.DataFrame:
    index = pd.DatetimeIndex([f"{day} {HOUR}:00" for day in baseload_kw], name="timestamp")
    data = {f"{cid}_kw": list(values.values()) for cid, values in columns.items()}
    base = list(baseload_kw.values())
    total = [sum(parts) for parts in zip(base, *data.values())]
    return pd.DataFrame(
        {"total_kw": total, "baseload_kw": base, "pv_kw": 0.0, "source": source, **data},
        index=index,
    )


def _unmetered_rows() -> pd.DataFrame:
    return _rows({day: BASE_KW + ACTUAL_KW[day] for day in MONDAYS}, store.SOURCE_MEASURED)


@CASES
def test_unmetered_thermal_load_counts_once(plan, house, flex, column):
    base, planned = plan(house, flex, _unmetered_rows())

    assert base == pytest.approx(BASE_KW)
    assert planned == pytest.approx(BASE_KW + REFERENCE_KW)


@CASES
def test_separately_metered_load_is_not_taken_out_twice(plan, house, flex, column):
    """Hours with an own cons_data column are not subtracted a second time."""
    rows = _rows(dict.fromkeys(MONDAYS, BASE_KW), store.SOURCE_MEASURED, **{column: ACTUAL_KW})

    base, planned = plan(house, flex, rows)

    assert base == pytest.approx(BASE_KW)
    assert planned == pytest.approx(BASE_KW + REFERENCE_KW)


@CASES
def test_metered_and_unmetered_hours_mix(plan, house, flex, column):
    """A mix of metered and unmetered hours gives the plain base load."""
    first, second = MONDAYS
    rows = _rows(
        {first: BASE_KW, second: BASE_KW + ACTUAL_KW[second]},
        store.SOURCE_MEASURED,
        **{column: {first: ACTUAL_KW[first], second: 0.0}},
    )

    assert plan(house, flex, rows)[0] == pytest.approx(BASE_KW)


@CASES
def test_synthetic_rows_stay_unchanged(plan, house, flex, column):
    rows = _rows(dict.fromkeys(MONDAYS, BASE_KW), store.SOURCE_SYNTHETIC, **{column: ACTUAL_KW})

    assert plan(house, flex, rows)[0] == pytest.approx(BASE_KW)


def test_planned_heat_pump_is_not_taken_out(plan):
    """A heat pump planned by the optimizer is not subtracted."""
    flex = [{"id": "wp", "daily_target_source": "thermal_annual"}]
    rows = _rows(dict.fromkeys(MONDAYS, BASE_KW), store.SOURCE_MEASURED, wp=ACTUAL_KW)

    base, planned = plan(_house([_heat_pump()]), flex, rows)

    assert base == planned == pytest.approx(BASE_KW)


@pytest.mark.parametrize("kind", ["thermal_annual", "generic"])
def test_consumer_with_a_recorded_csv_stays_in_the_base_load(plan, monkeypatch, kind):
    """A consumer with a recorded profile CSV stays in the base load."""
    consumer = {"id": "wp", "type": kind, "earnie_role": "known", "optimizer_flex": False,
                "profile_csv": "wp.csv", "use_profile_csv": True}
    monkeypatch.setattr(
        "data.consumption_profiles.csv_kw_at_datetime",
        lambda _path, slot: ACTUAL_KW.get(slot.strftime("%Y-%m-%d"), 0.0),
    )

    base, planned = plan(_house([consumer]), [], _unmetered_rows())

    assert base == planned == pytest.approx(BASE_KW + 0.8)


@CASES
def test_unreachable_archive_takes_the_reference_year_with_a_warning(
    plan, monkeypatch, caplog, house, flex, column
):
    def _down(*_a):
        raise ApiUnreachableError("API nicht erreichbar")

    monkeypatch.setattr(ModeledClimateContext, "cooling_kw_at", _down)
    monkeypatch.setattr(ModeledClimateContext, "thermal_consumer_kw_at", _down)

    base, _planned = plan(house, flex, _unmetered_rows())

    assert base == pytest.approx(BASE_KW + 0.8 - REFERENCE_KW)
    assert "Archivwetter der gemessenen Stunden nicht ladbar" in caplog.text


def test_cut_off_at_zero_after_averaging(plan, caplog):
    """The base load is cut off at 0 kW only after averaging; a cut-off is warned."""
    rows = _rows({"2026-07-06": 0.9, "2026-07-13": 1.5}, store.SOURCE_MEASURED)

    assert plan(UNPLANNED_HEAT_PUMP, [], rows)[0] == pytest.approx(0.4)
    assert "zählen mit 0 kW" not in caplog.text

    low = _rows(dict.fromkeys(MONDAYS, 0.1), store.SOURCE_MEASURED)
    assert plan(UNPLANNED_HEAT_PUMP, [], low)[0] == 0.0
    assert "zählen mit 0 kW" in caplog.text
