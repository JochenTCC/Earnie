"""PV snow switch (internal doc ``pv-snow-switch``)."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from data import live_consumption, live_planning_matrix, pv_snow
from runtime_store import pv_snow_state

TZ = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)  # Saturday
QH = timedelta(minutes=15)
INV = "inv.inv_a.sens_inv_power_pv"
PV_WEST = "pv.roof_west.sens_pv_production_active"
PV_EAST = "pv.roof_east.sens_pv_production_active"

PV_SYSTEMS = [
    {"id": "roof_east", "label": "Ost", "pv_kwp": 6.0, "inverter_id": "inv_a"},
    {"id": "roof_west", "label": "West", "pv_kwp": 4.0, "inverter_id": "inv_a"},
]
RAW = {"roof_east": 1.0, "roof_west": 3.0}

FROST = [-2.0] * 24
MILD = [3.0] * 24


def _days(*series, start=NOW.date()):
    return {start + timedelta(days=i): list(s) for i, s in enumerate(series)}


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    path = tmp_path / pv_snow_state.FILENAME
    monkeypatch.setattr(pv_snow_state, "_path", lambda: str(path))
    return path


@pytest.fixture
def forecast(monkeypatch):
    """Open-Meteo day forecasts used by ``planned_ends`` (default: frost every day)."""
    box = {"days": _days(*([FROST] * 15)), "error": None}

    def _fetch(now, *, days):
        if box["error"]:
            raise box["error"]
        return {d: t for d, t in box["days"].items() if d < now.date() + timedelta(days=days)}

    monkeypatch.setattr(pv_snow, "fetch_day_forecasts", _fetch)
    return box


@pytest.fixture
def daemon_env(state_file, forecast, monkeypatch):
    """Clock, timezone, PV systems, live PV and outdoor temperature for the daemon."""
    clock = {"now": NOW}
    live = {"scoped": {INV: 1000.0}, "temp": (-3.0, pv_snow.SOURCE_MEASURED)}
    monkeypatch.setattr(
        "runtime_store.planning_clock.planning_now", lambda tz=None: clock["now"]
    )
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr("config.get_planning_pv_systems", lambda: list(PV_SYSTEMS))
    monkeypatch.setattr(
        "integrations.ehal_live.collect_scoped_pv_live_w", lambda: live["scoped"]
    )
    monkeypatch.setattr(pv_snow, "read_outdoor_now_c", lambda now: live["temp"])
    return clock, live


def _active(planes=("roof_east", "roof_west"), now=NOW):
    return pv_snow_state.activate(
        pv_snow_state.empty_state(), list(planes), now=now, set_by="test"
    )


def _matrix_row(raw=RAW):
    return [{"expected_p_pv": 0.0, "expected_p_pv_by_system_raw": dict(raw)}]


def _write_raw(state_file, planes):
    state_file.write_text(json.dumps({"planes": planes, "history": []}), encoding="utf-8")


# --- state -----------------------------------------------------------------


def test_activate_sets_safety_limit_of_14_days():
    entry = _active(planes=["roof_west"])["planes"]["roof_west"]
    assert entry["until"] == (NOW + timedelta(days=14)).isoformat()
    assert entry["frost_day"] is None and entry["planned_end"] is None
    with pytest.raises(ValueError, match="keine PV-Fläche"):
        _active(planes=())


def test_dev45_file_loads_with_safety_limit(state_file):
    """dev.45 entries (until = next day 12:00, no frost fields) stay active, 14 days."""
    _write_raw(state_file, {
        "roof_west": {
            "factor": 0.0, "since": NOW.isoformat(),
            "until": datetime(2026, 11, 29, 12, 0, tzinfo=TZ).isoformat(),
            "set_by": "ui", "good_cycles": 1,
            "last_counted_slot": NOW.isoformat(),
        }
    })
    entry = pv_snow_state.load_state()["planes"]["roof_west"]
    assert entry["until"] == (NOW + timedelta(days=14)).isoformat()
    assert entry["good_cycles"] == 1
    assert entry["last_counted_slot"] == NOW.isoformat()
    for key in ("frost_day", "last_temp_slot", "planned_end", "planned_end_reason"):
        assert entry[key] is None


def test_first_build_file_without_last_counted_slot_loads(state_file):
    _write_raw(state_file, {
        "roof_west": {"factor": 0.0, "since": NOW.isoformat(),
                      "until": (NOW + timedelta(hours=5)).isoformat(),
                      "set_by": "ui", "good_cycles": 2}
    })
    entry = pv_snow_state.load_state()["planes"]["roof_west"]
    assert entry["last_counted_slot"] is None
    assert entry["good_cycles"] == 2


def test_missing_required_fields_stay_load_errors(state_file):
    _write_raw(state_file, {"roof_west": {"factor": 0.0, "since": NOW.isoformat(),
                                          "good_cycles": 0}})
    with pytest.raises(ValueError, match="until"):
        pv_snow_state.load_state()
    _write_raw(state_file, {"roof_west": {"factor": 0.0, "since": NOW.isoformat(),
                                          "until": NOW.isoformat()}})
    with pytest.raises(ValueError, match="good_cycles"):
        pv_snow_state.load_state()
    entry = _active(planes=["roof_west"])["planes"]["roof_west"]
    del entry["planned_end"]
    _write_raw(state_file, {"roof_west": entry})
    with pytest.raises(ValueError, match="planned_end"):
        pv_snow_state.load_state()


def test_invalid_json_is_a_value_error(state_file):
    state_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="kein gültiges JSON"):
        pv_snow_state.load_state()


def test_missing_file_is_empty_state(state_file):
    assert pv_snow_state.load_state() == pv_snow_state.empty_state()


def test_save_is_atomic_and_roundtrips(state_file, monkeypatch):
    from runtime_store.migration import io_util

    calls = []
    real = io_util.write_json_atomic
    monkeypatch.setattr(
        io_util, "write_json_atomic", lambda path, doc: (calls.append(path), real(path, doc))
    )
    state = _active()
    pv_snow_state.save_state(state)
    assert [str(p) for p in calls] == [str(state_file)]
    assert pv_snow_state.load_state() == state
    assert [p.name for p in state_file.parent.iterdir()] == [state_file.name]


# --- forecast scaling ------------------------------------------------------


def test_apply_snow_factors_only_before_planned_end():
    starts = [NOW, NOW + QH, NOW + 2 * QH]
    by_system = {"roof_east": [1.0, 2.0, 3.0], "roof_west": [2.0, 4.0, 1.0]}
    out = pv_snow.apply_snow_factors(
        by_system, {"roof_west": (0.0, NOW + 2 * QH)}, slot_starts=starts
    )
    assert out == {"roof_east": [1.0, 2.0, 3.0], "roof_west": [0.0, 0.0, 1.0]}
    assert by_system["roof_west"] == [2.0, 4.0, 1.0]


def test_apply_snow_factors_fails_loud_on_unknown_plane_or_length():
    with pytest.raises(ValueError, match="ohne PV-Prognose"):
        pv_snow.apply_snow_factors(
            {"roof_east": [1.0]}, {"carport": (0.0, NOW)}, slot_starts=[NOW]
        )
    with pytest.raises(ValueError, match="Slots"):
        pv_snow.apply_snow_factors(
            {"roof_east": [1.0, 2.0]}, {"roof_east": (0.0, NOW)}, slot_starts=[NOW]
        )


def _patch_matrix_inputs(monkeypatch, by_system, slot_starts):
    from data import profile_manager, pv_forecast

    hours = len(slot_starts)
    monkeypatch.setattr(profile_manager, "_load_consumption_profile", lambda t: [0.4] * hours)
    monkeypatch.setattr(
        profile_manager, "_load_total_consumption_profile", lambda t: [0.5] * hours
    )
    monkeypatch.setattr(
        profile_manager, "_load_flexible_consumer_hourly_profiles", lambda t: {}
    )

    def _matrix(market, cons, pv, forecast_total_consumption=None, target_hours=None):
        return [
            {"hour": i, "expected_p_act": c, "expected_p_pv": p, "expected_flex_kw": {}}
            for i, (c, p) in enumerate(zip(cons, pv))
        ]

    monkeypatch.setattr(profile_manager, "_build_optimization_matrix", _matrix)
    monkeypatch.setattr(
        pv_forecast,
        "get_hourly_pv_forecast_by_system_for_hours",
        lambda t: {k: list(v) for k, v in by_system.items()},
    )
    monkeypatch.setattr("runtime_store.planning_clock.planning_now", lambda tz=None: NOW)
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    return list(slot_starts)


def test_matrix_plans_without_pv_until_first_frost_free_day(state_file, forecast, monkeypatch):
    """Rule 2: Sat (activation day) frost, Sun mild → no PV until Sun 24:00, then raw."""
    forecast["days"] = _days(FROST, MILD, FROST)
    starts = [
        NOW,
        datetime(2026, 11, 29, 23, 45, tzinfo=TZ),
        datetime(2026, 11, 30, 0, 0, tzinfo=TZ),
    ]
    by_system = {"roof_east": [0.5, 1.0, 1.5], "roof_west": [2.0, 3.0, 2.5]}
    hours = _patch_matrix_inputs(monkeypatch, by_system, starts)
    pv_snow_state.save_state(_active(planes=["roof_west"]))

    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)

    assert [r["expected_p_pv_by_system"]["roof_west"] for r in matrix] == [0.0, 0.0, 2.5]
    assert [r["expected_p_pv"] for r in matrix] == [0.5, 1.0, 4.0]
    assert matrix[0]["expected_p_pv_by_system_raw"] == {"roof_east": 0.5, "roof_west": 2.0}

    monkeypatch.setattr(live_consumption.config, "get_flexible_consumers", lambda: [])
    monkeypatch.setattr("config.get_planning_pv_systems", lambda: PV_SYSTEMS)
    monkeypatch.setattr(
        "config.get_planning_inverters", lambda: [{"id": "inv_a", "ac_connection": "grid_tied", "efficiency": 1.0}]
    )
    snapshot = {"baseload_kw": 0.3, "house_kw": 0.3, "flex_kw": {}, "pv_kw": 0.05, "grid_kw": 0.25, "battery_kw": 0.0}
    live = live_consumption.apply_live_snapshot_to_matrix(
        matrix, snapshot, hour_index=0, baseload_kw=snapshot["baseload_kw"]
    )
    assert live[0]["expected_p_pv"] == 0.05
    assert live[0]["expected_p_pv_by_system"] == {"roof_east": 0.05, "roof_west": 0.0}
    assert live[0]["expected_p_pv_by_system_raw"] == {"roof_east": 0.5, "roof_west": 2.0}


def test_matrix_without_frost_free_day_plans_to_safety_limit(state_file, forecast, monkeypatch):
    starts = [NOW, NOW + timedelta(days=13, hours=23)]
    by_system = {"roof_east": [0.5, 1.0], "roof_west": [2.0, 3.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system, starts)
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert [r["expected_p_pv_by_system"]["roof_west"] for r in matrix] == [0.0, 0.0]


def test_matrix_unchanged_without_switch(state_file, forecast, monkeypatch):
    by_system = {"roof_east": [0.5, 1.0], "roof_west": [2.0, 3.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system, [NOW, NOW + QH])
    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert [r["expected_p_pv"] for r in matrix] == [2.5, 4.0]
    assert "expected_p_pv_by_system_raw" not in matrix[0]


def test_matrix_with_broken_state_file_plans_unscaled_and_logs(
    state_file, forecast, monkeypatch, caplog
):
    by_system = {"roof_east": [0.5], "roof_west": [2.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system, [NOW])
    state_file.write_text("{broken", encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="data.live_planning_matrix"):
        matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert matrix[0]["expected_p_pv"] == 2.5
    assert "Zustand nicht lesbar" in caplog.text


# --- planned end (rule 2) --------------------------------------------------


def _entry(since=NOW, frost_day=None):
    entry = _active(planes=["roof_west"], now=since)["planes"]["roof_west"]
    entry["frost_day"] = frost_day
    return entry


def test_planned_end_skips_activation_day():
    end, reason = pv_snow.planned_end(
        _entry(), "roof_west", now=NOW, day_forecasts=_days(MILD, FROST, MILD)
    )
    assert end == datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    assert reason == pv_snow.END_FORECAST_FROST_FREE


def test_planned_end_today_counts_seen_samples():
    since = NOW - timedelta(days=1)
    mild_rest = [-5.0] * NOW.hour + [2.0] * (24 - NOW.hour)  # frost only before now
    no_frost_seen = {"date": NOW.date().isoformat(), "frost": False, "samples": 40}
    end, _ = pv_snow.planned_end(
        _entry(since, no_frost_seen), "roof_west", now=NOW,
        day_forecasts=_days(mild_rest, FROST),
    )
    assert end == datetime(2026, 11, 29, 0, 0, tzinfo=TZ)
    frost_seen = dict(no_frost_seen, frost=True)
    end, _ = pv_snow.planned_end(
        _entry(since, frost_seen), "roof_west", now=NOW,
        day_forecasts=_days(mild_rest, FROST, MILD),
    )
    assert end == datetime(2026, 12, 1, 0, 0, tzinfo=TZ)


def test_planned_end_without_frost_free_day_or_forecast_is_safety_limit(caplog):
    entry = _entry()
    until = NOW + timedelta(days=14)
    assert pv_snow.planned_end(
        entry, "roof_west", now=NOW, day_forecasts=_days(FROST, FROST)
    ) == (until, pv_snow.END_NO_FROST_FREE_DAY)
    assert pv_snow.planned_end(entry, "roof_west", now=NOW, day_forecasts=None) == (
        until, pv_snow.END_NO_FORECAST,
    )


def test_planned_ends_logs_forecast_failure(forecast, caplog):
    forecast["error"] = RuntimeError("Open-Meteo weg")
    with caplog.at_level(logging.WARNING):
        ends = pv_snow.planned_ends(_active(planes=["roof_west"]), now=NOW)
    assert ends == {"roof_west": (NOW + timedelta(days=14), pv_snow.END_NO_FORECAST)}
    assert "Temperaturprognose nicht verfügbar" in caplog.text


# --- frost-free day (rule 1) -----------------------------------------------


def test_quarter_hours_in_day_handles_dst():
    assert pv_snow.quarter_hours_in_day(date(2026, 11, 28), TZ) == 96
    assert pv_snow.quarter_hours_in_day(date(2026, 3, 29), TZ) == 92
    assert pv_snow.quarter_hours_in_day(date(2026, 10, 25), TZ) == 100


def test_one_frost_sample_per_quarter_hour():
    state = _active(planes=["roof_west"])
    for minute in (0, 4, 9):
        state, _ = pv_snow.sample_frost(
            state, now=NOW + timedelta(minutes=minute), temp_c=1.0
        )
    state, _ = pv_snow.sample_frost(state, now=NOW + QH, temp_c=-0.5)
    assert state["planes"]["roof_west"]["frost_day"] == {
        "date": "2026-11-28", "frost": True, "samples": 2,
    }


def _with_day(day, *, frost, samples, since=NOW):
    state = _active(planes=["roof_west"], now=since)
    state["planes"]["roof_west"]["frost_day"] = {
        "date": day.isoformat(), "frost": frost, "samples": samples,
    }
    return state


NEXT_MIDNIGHT = datetime(2026, 11, 30, 0, 5, tzinfo=TZ)


def test_frost_free_day_after_activation_releases():
    state, released = pv_snow.sample_frost(
        _with_day(date(2026, 11, 29), frost=False, samples=80), now=NEXT_MIDNIGHT, temp_c=-1.0
    )
    assert released == [("roof_west", "frost_free_day")]
    assert state["planes"] == {}
    assert state["history"][-1]["reason"] == "frost_free_day"


def test_frost_day_does_not_release_and_starts_new_day():
    state, released = pv_snow.sample_frost(
        _with_day(date(2026, 11, 29), frost=True, samples=96), now=NEXT_MIDNIGHT, temp_c=2.0
    )
    assert not released
    assert state["planes"]["roof_west"]["frost_day"] == {
        "date": "2026-11-30", "frost": False, "samples": 1,
    }


def test_day_with_too_few_samples_does_not_count(caplog):
    with caplog.at_level(logging.WARNING):
        state, released = pv_snow.sample_frost(
            _with_day(date(2026, 11, 29), frost=False, samples=76),
            now=NEXT_MIDNIGHT, temp_c=2.0,
        )
    assert not released
    assert "zählt nicht" in caplog.text and "76 von 96" in caplog.text


def test_activation_day_never_counts():
    state, released = pv_snow.sample_frost(
        _with_day(date(2026, 11, 28), frost=False, samples=96),
        now=datetime(2026, 11, 29, 0, 5, tzinfo=TZ), temp_c=2.0,
    )
    assert not released


def test_no_temperature_adds_no_sample():
    state, _ = pv_snow.sample_frost(_active(planes=["roof_west"]), now=NOW, temp_c=None)
    assert state["planes"]["roof_west"]["frost_day"] is None


HOUSE_WITH_SENSOR = {"plant": {"ehal_bindings": {"sens_temperature_outside": ""}}}


@pytest.fixture
def outdoor(monkeypatch):
    """Real marker resolver; only the house file, the push inbox read and Open-Meteo stubbed."""
    box = {"house": HOUSE_WITH_SENSOR, "pushed": {}, "open_meteo": [1.0], "read": []}

    def _fetch(address):
        box["read"].append(address)
        return box["pushed"].get(address)

    def _om(horizon, start):
        if isinstance(box["open_meteo"], Exception):
            raise box["open_meteo"]
        return list(box["open_meteo"])

    monkeypatch.setattr(
        "house_config.profiles_store.load_default_house_profiles_doc", lambda: box["house"]
    )
    monkeypatch.setattr("integrations.loxone_client.fetch_loxone_generic_value", _fetch)
    monkeypatch.setattr("data.outdoor_forecast.get_hourly_outdoor_forecast_c", _om)
    return box


def test_measured_outdoor_uses_the_house_binding(outdoor):
    """Review 4.1: the binding of the loaded house profile is read (was "" → never)."""
    from ehal.qualified_ids import qualified_plant_id

    address = qualified_plant_id("sens_temperature_outside")
    outdoor["pushed"][address] = -2.0
    assert pv_snow.read_outdoor_now_c(NOW) == (-2.0, pv_snow.SOURCE_MEASURED)
    assert outdoor["read"] == [address]


def test_sensor_frost_wins_over_mild_open_meteo(outdoor):
    """Sensor −2 °C all day, Open-Meteo +1 °C → the day has frost, no release."""
    from ehal.qualified_ids import qualified_plant_id

    outdoor["pushed"][qualified_plant_id("sens_temperature_outside")] = -2.0
    outdoor["open_meteo"] = [1.0]
    state = _active(planes=["roof_west"], now=NOW - timedelta(days=1))
    for i in range(96):
        temp, _ = pv_snow.read_outdoor_now_c(NOW)
        state, _ = pv_snow.sample_frost(
            state, now=datetime(2026, 11, 28, 0, 0, tzinfo=TZ) + i * QH, temp_c=temp
        )
    state, released = pv_snow.sample_frost(
        state, now=datetime(2026, 11, 29, 0, 5, tzinfo=TZ), temp_c=1.0
    )
    assert not released
    assert "roof_west" in state["planes"]


def test_unmapped_sensor_uses_open_meteo(outdoor):
    outdoor["house"] = {"plant": {"ehal_bindings": {}}}
    assert pv_snow.read_outdoor_now_c(NOW) == (1.0, pv_snow.SOURCE_OPEN_METEO)
    assert outdoor["read"] == []


def test_mapped_sensor_without_value_logs_and_uses_open_meteo(outdoor, caplog):
    with caplog.at_level(logging.WARNING):
        assert pv_snow.read_outdoor_now_c(NOW) == (1.0, pv_snow.SOURCE_OPEN_METEO)
    assert "ohne Wert" in caplog.text


def test_measured_read_error_falls_to_open_meteo_and_logs(outdoor, monkeypatch, caplog):
    def _boom(address):
        raise RuntimeError("inbox kaputt")

    monkeypatch.setattr("integrations.loxone_client.fetch_loxone_generic_value", _boom)
    with caplog.at_level(logging.WARNING):
        assert pv_snow.read_outdoor_now_c(NOW) == (1.0, pv_snow.SOURCE_OPEN_METEO)
    assert "nicht lesbar" in caplog.text


def test_no_outdoor_source_at_all_gives_no_sample(outdoor, caplog):
    outdoor["house"] = {"plant": {"ehal_bindings": {}}}
    outdoor["open_meteo"] = RuntimeError("offline")
    with caplog.at_level(logging.WARNING):
        assert pv_snow.read_outdoor_now_c(NOW) == (None, None)
    assert "keine Frost-Probe" in caplog.text


# --- measured-share release ------------------------------------------------


def _cycle(state, *, raw=RAW, scoped, now=NOW, pv_systems=PV_SYSTEMS):
    return pv_snow.evaluate_release(
        state, now=now, pv_systems=pv_systems, raw_slot0_kw=raw, scoped_live_w=scoped
    )


def test_release_on_measured_share_inverter_group():
    state = _active()
    for i in range(pv_snow.RELEASE_QUARTER_HOURS - 1):
        result = _cycle(state, scoped={INV: 2500.0}, now=NOW + i * QH)
        state = result.state
        assert not result.released
    result = _cycle(
        state, scoped={INV: 2500.0}, now=NOW + (pv_snow.RELEASE_QUARTER_HOURS - 1) * QH
    )
    assert sorted(p for p, _ in result.released) == ["roof_east", "roof_west"]
    assert {h["reason"] for h in result.state["history"]} == {"measured_share"}


def test_cycles_in_one_quarter_hour_count_once():
    state = _active()
    for minute in (0, 3, 7, 14):
        state = _cycle(state, scoped={INV: 2500.0}, now=NOW + timedelta(minutes=minute)).state
    assert state["planes"]["roof_west"]["good_cycles"] == 1


def test_low_share_resets_and_dark_quarter_hours_do_not_count():
    state = _cycle(_active(), scoped={INV: 2500.0}).state
    dark = _cycle(
        state, raw={"roof_east": 0.1, "roof_west": 0.1}, scoped={INV: 0.0}, now=NOW + QH
    )
    assert dark.groups[0].judgeable is False
    assert dark.state["planes"]["roof_west"]["good_cycles"] == 1
    low = _cycle(dark.state, scoped={INV: 100.0}, now=NOW + 2 * QH)
    assert low.state["planes"]["roof_west"]["good_cycles"] == 0


def test_unmarked_plane_on_same_inverter_is_subtracted():
    result = _cycle(_active(planes=["roof_west"]), scoped={INV: 1200.0})
    assert result.groups[0].measured_kw == pytest.approx(0.2)


def test_per_plane_measurement_releases_that_plane_only():
    state = _active()
    scoped = {INV: 2000.0, PV_WEST: 2000.0, PV_EAST: 0.0}
    for i in range(pv_snow.RELEASE_QUARTER_HOURS):
        result = _cycle(state, scoped=scoped, now=NOW + i * QH)
        state = result.state
    assert result.released == [("roof_west", "measured_share")]


def test_unmeasurable_groups_are_not_judgeable():
    systems = [{"id": "pv", "label": "PV", "pv_kwp": 5.0},
               {"id": "zero", "label": "Z", "pv_kwp": 0.0, "inverter_id": "inv_b"}] + PV_SYSTEMS
    result = _cycle(
        _active(planes=["pv", "roof_west", "zero"]),
        raw={"roof_east": 1.0, "zero": 0.0},
        scoped={INV: 2500.0, "inv.inv_b.sens_inv_power_pv": 0.0},
        pv_systems=systems,
    )
    by_planes = {tuple(g.planes): g for g in result.groups}
    assert by_planes[("pv",)].source == "kein Wechselrichter"
    assert by_planes[("roof_west",)].source.startswith("Rohprognose fehlt")
    assert by_planes[("zero",)].judgeable is False
    assert not result.released


def test_release_on_safety_limit_and_removed_plane():
    state = _active(planes=["roof_west", "carport"])
    result = _cycle(state, scoped={INV: 0.0}, now=NOW + timedelta(days=14))
    assert sorted(result.released) == [("carport", "plane_removed"), ("roof_west", "time_limit")]


# --- daemon check ----------------------------------------------------------


def test_daemon_check_samples_frost_and_stores_planned_end(daemon_env, forecast):
    forecast["days"] = _days(FROST, FROST, MILD)
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    entry = pv_snow.run_daemon_check(_matrix_row())
    assert entry["planned_end"] == {"roof_west": "2026-12-01T00:00:00+01:00"}
    saved = pv_snow_state.load_state()["planes"]["roof_west"]
    assert saved["frost_day"] == {"date": "2026-11-28", "frost": True, "samples": 1}
    assert saved["planned_end_reason"] == pv_snow.END_FORECAST_FROST_FREE


def test_daemon_check_releases_after_frost_free_day(daemon_env):
    clock, live = daemon_env
    pv_snow_state.save_state(_with_day(date(2026, 11, 29), frost=False, samples=90))
    clock["now"] = NEXT_MIDNIGHT
    assert pv_snow.run_daemon_check(_matrix_row()) is None
    assert pv_snow_state.load_state()["history"][-1]["reason"] == "frost_free_day"


def test_daemon_check_inactive_reads_nothing(state_file, monkeypatch):
    def _no_read(*_a):
        raise AssertionError("no live read while inactive")

    monkeypatch.setattr("integrations.ehal_live.collect_scoped_pv_live_w", _no_read)
    monkeypatch.setattr(pv_snow, "read_outdoor_now_c", _no_read)
    assert pv_snow.run_daemon_check([{}]) is None


@pytest.mark.parametrize("breakage", ["broken_file", "live_read_raises", "temp_raises"])
def test_daemon_check_never_raises(daemon_env, monkeypatch, state_file, caplog, breakage):
    if breakage == "broken_file":
        state_file.write_text("{broken", encoding="utf-8")
    else:
        pv_snow_state.save_state(_active(planes=["roof_west"]))

    def _boom(*_a):
        raise RuntimeError("weg")

    if breakage == "live_read_raises":
        monkeypatch.setattr("integrations.ehal_live.collect_scoped_pv_live_w", _boom)
    if breakage == "temp_raises":
        monkeypatch.setattr(pv_snow, "read_outdoor_now_c", _boom)
    with caplog.at_level(logging.ERROR):
        entry = pv_snow.run_daemon_check(_matrix_row())
    assert "error" in entry
    assert "Prüfung fehlgeschlagen" in caplog.text


def test_daemon_check_keeps_ui_click_during_live_read(daemon_env, monkeypatch):
    pv_snow_state.save_state(_active(planes=["roof_west"]))

    def _ui_clicks_meanwhile():
        state = pv_snow_state.load_state()
        state = pv_snow_state.release(
            state, ["roof_west"], now=NOW, reason=pv_snow_state.REASON_MANUAL
        )
        state = pv_snow_state.activate(state, ["roof_east"], now=NOW, set_by="ui")
        pv_snow_state.save_state(state)
        return {INV: 2500.0}

    monkeypatch.setattr(
        "integrations.ehal_live.collect_scoped_pv_live_w", _ui_clicks_meanwhile
    )
    pv_snow.run_daemon_check(_matrix_row())
    saved = pv_snow_state.load_state()
    assert list(saved["planes"]) == ["roof_east"]
    assert [h["reason"] for h in saved["history"]] == ["manual"]


# --- panel -----------------------------------------------------------------


def test_plane_options_only_markable_and_unique():
    from ui.pv_snow_panel import plane_options

    systems = [
        {"id": "pv", "label": "PV", "pv_kwp": 5.0},
        {"id": "empty", "label": "Leer", "pv_kwp": 0.0, "inverter_id": "inv_a"},
        {"id": "a", "label": "Dach", "pv_kwp": 3.0, "inverter_id": "inv_a"},
        {"id": "b", "label": "Dach", "pv_kwp": 3.0, "inverter_id": "inv_a"},
        {"id": "c", "label": "Garage", "pv_kwp": 2.0, "inverter_id": "inv_a"},
    ]
    assert plane_options(systems) == {"a": "Dach (a)", "b": "Dach (b)", "c": "Garage"}


def test_fmt_moment_shows_midnight_as_24_00_of_the_day_before():
    from ui.pv_snow_panel import fmt_moment

    midnight = datetime(2026, 11, 29, 0, 0, tzinfo=TZ)
    assert fmt_moment(midnight, NOW, is_end=True) == "heute 24:00"
    assert fmt_moment(datetime(2026, 12, 3, 0, 0, tzinfo=TZ), NOW, is_end=True) == (
        "Mi 02.12. 24:00"
    )
    assert fmt_moment(NOW, NOW) == "heute 10:00"
    # Review 4.3: a start at midnight stays 00:00 of its own day.
    assert fmt_moment(midnight, NOW) == "morgen 00:00"


_panel_components: dict = {}


@pytest.fixture
def panel(state_file, forecast, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from ui import pv_snow_panel

    monkeypatch.setattr("config.get_planning_pv_systems", lambda: list(PV_SYSTEMS))
    monkeypatch.setattr(pv_snow_panel, "_now", lambda: NOW)
    components = {"doc": {"pv_systems": [{"id": "roof_east", "ehal_bindings": {PV_EAST: ""}},
                                         {"id": "roof_west"}]}}

    def _load(path):
        if isinstance(components["doc"], Exception):
            raise components["doc"]
        return components["doc"]

    monkeypatch.setattr("runtime_store.persist_paths.resolve_components_json_path", lambda: "c")
    monkeypatch.setattr("house_config.components_store.load_components_document", _load)
    _panel_components.update(components=components)

    def _script():
        from ui.pv_snow_panel import render_pv_snow_panel

        render_pv_snow_panel()

    return lambda: AppTest.from_function(_script)


def test_panel_checkbox_activates_and_ends(panel, forecast):
    forecast["days"] = _days(FROST, FROST, MILD)
    at = panel().run()
    assert not at.exception
    assert [c.label for c in at.checkbox] == ["❄️ Ost verschneit", "❄️ West verschneit"]
    assert not any(c.value for c in at.checkbox)
    at.checkbox(key="pv_snow_cb::roof_west").check().run()
    assert list(pv_snow_state.load_state()["planes"]) == ["roof_west"]
    captions = " ".join(c.value for c in at.caption)
    assert "Planung ohne PV bis Mo 30.11. 24:00" in captions
    assert "erster frostfreier Tag laut Prognose" in captions
    assert "über die Summe des Wechselrichters" in captions  # West has no own signal
    at.checkbox(key="pv_snow_cb::roof_west").uncheck().run()
    assert pv_snow_state.load_state()["planes"] == {}
    assert "von Hand beendet" in " ".join(c.value for c in at.caption)


def test_panel_unticks_after_automatic_release(panel):
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    at = panel().run()
    assert at.checkbox(key="pv_snow_cb::roof_west").value is True
    state = pv_snow_state.release(
        pv_snow_state.load_state(), ["roof_west"], now=NOW,
        reason=pv_snow_state.REASON_FROST_FREE_DAY,
    )
    pv_snow_state.save_state(state)
    at.run()
    assert at.checkbox(key="pv_snow_cb::roof_west").value is False
    assert "frostfreier Tag" in " ".join(c.value for c in at.caption)


def test_panel_with_broken_file_shows_error_and_reset(panel, state_file):
    state_file.write_text("{broken", encoding="utf-8")
    at = panel().run()
    assert not at.exception
    assert "nicht lesbar" in at.error[0].value
    at.button(key="pv_snow_reset_broken").click().run()
    assert pv_snow_state.load_state() == pv_snow_state.empty_state()


def test_panel_hint_skipped_when_components_unreadable(panel):
    """Review 4.4: a load error must not name every plane as unmeasured."""
    _panel_components["components"]["doc"] = OSError("components.json weg")
    pv_snow_state.save_state(_active(planes=["roof_east", "roof_west"]))
    at = panel().run()
    assert not at.exception
    assert "Summe des Wechselrichters" not in " ".join(c.value for c in at.caption)


def test_panel_checkboxes_side_by_side_and_wrap(panel, monkeypatch):
    many = [
        {"id": f"p{i}", "label": f"Feld {i}", "pv_kwp": 2.0, "inverter_id": "inv_a"}
        for i in range(4)
    ]
    monkeypatch.setattr("config.get_planning_pv_systems", lambda: list(many))
    pv_snow_state.save_state(_active(planes=["p1"]))
    at = panel().run()
    assert not at.exception
    # Three per row: row 1 = columns 0..2, row 2 = columns 3..5 (only 3 used).
    assert len(at.columns) == 6
    assert [c.checkbox[0].label for c in at.columns[:4]] == [
        f"❄️ Feld {i} verschneit" for i in range(4)
    ]
    assert not any(len(c.checkbox) for c in at.columns[4:])
    assert "Planung ohne PV bis" in at.columns[1].caption[0].value  # status below its box
    assert not at.columns[0].caption


def test_panel_two_planes_use_two_columns(panel):
    """No empty third column: with two planes each label gets half the width."""
    at = panel().run()
    assert len(at.columns) == 2
    assert [c.checkbox[0].label for c in at.columns] == [
        "❄️ Ost verschneit", "❄️ West verschneit"
    ]


def test_panel_hidden_without_frost_today_or_tomorrow(panel, forecast):
    forecast["days"] = _days(MILD, MILD, FROST)
    at = panel().run()
    assert not at.exception
    assert not at.checkbox
    assert not at.caption


def test_panel_shown_with_frost_tomorrow(panel, forecast):
    forecast["days"] = _days(MILD, [3.0] * 23 + [-0.5], MILD)
    at = panel().run()
    assert [c.label for c in at.checkbox] == ["❄️ Ost verschneit", "❄️ West verschneit"]


def test_panel_shown_with_frost_earlier_today(panel, forecast):
    """A frosty night that has passed still counts: snow may lie since then."""
    forecast["days"] = _days([-1.0] + [3.0] * 23, MILD)
    at = panel().run()
    assert len(at.checkbox) == 2


def test_panel_stays_visible_while_a_plane_is_marked(panel, forecast):
    forecast["days"] = _days(*([MILD] * 15))
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    at = panel().run()
    assert at.checkbox(key="pv_snow_cb::roof_west").value is True
    at.checkbox(key="pv_snow_cb::roof_west").uncheck().run()
    assert pv_snow_state.load_state()["planes"] == {}
    assert not at.checkbox  # ended by hand, no frost → checkboxes gone
    assert "von Hand beendet" in " ".join(c.value for c in at.caption)


def test_panel_hidden_still_names_todays_automatic_end(panel, forecast):
    """Review d146dbc9: a frost-free-day end hid the panel and with it the end line."""
    forecast["days"] = _days(MILD, MILD)
    state = pv_snow_state.release(
        _active(planes=["roof_west"], now=NOW - timedelta(days=2)), ["roof_west"],
        now=NOW - timedelta(hours=1), reason=pv_snow_state.REASON_FROST_FREE_DAY,
    )
    pv_snow_state.save_state(state)
    at = panel().run()
    assert not at.exception
    assert not at.checkbox
    assert [c.value for c in at.caption] == [
        "Schnee-Schalter für West um 09:00 beendet: frostfreier Tag."
    ]


def test_panel_shown_with_hint_when_forecast_fails(panel, forecast):
    forecast["error"] = OSError("Open-Meteo weg")
    at = panel().run()
    assert not at.exception
    assert len(at.checkbox) == 2
    assert "Temperaturprognose nicht verfügbar (Open-Meteo weg)" in at.caption[0].value


def test_frost_today_or_tomorrow_rejects_incomplete_forecast(forecast):
    forecast["days"] = _days(MILD)
    with pytest.raises(ValueError, match="ohne 2026-11-29"):
        pv_snow.frost_today_or_tomorrow(NOW)
    forecast["days"] = _days(MILD, MILD)
    assert pv_snow.frost_today_or_tomorrow(NOW) is False


def test_invalid_frost_day_date_is_a_load_error(state_file):
    """Review 4.2: a broken date failed every daemon cycle; now it is a load error."""
    entry = _active(planes=["roof_west"])["planes"]["roof_west"]
    entry["frost_day"] = {"date": "29.11.2026", "frost": False, "samples": 3}
    _write_raw(state_file, {"roof_west": entry})
    with pytest.raises(ValueError, match="kein ISO-Datum"):
        pv_snow_state.load_state()
