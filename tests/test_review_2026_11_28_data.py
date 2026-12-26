"""Regression tests for the data/ code review of 2026-11-28 (internal doc code-review-2026-11-28/data).

Each test names its finding; every one failed on the code before the fix.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

# Wall-clock zone of the test CSVs (hourly ZOH drops its spring DST gap).
TZ = "Europe/Vienna"

VIENNA = ZoneInfo("Europe/Vienna")


# --- 5: PWM day profile above ~20 h runtime ------------------------------------------------


def test_review_data_5_pwm_long_runtime_keeps_day_energy():
    from data.heating_need_pwm import thermal_daily_pwm_hourly_profile

    for day_kwh in (21.0, 23.5, 24.0):
        profile = thermal_daily_pwm_hourly_profile([day_kwh], nominal_power_kw=1.0, hours_per_year=24)
        assert sum(profile) == pytest.approx(day_kwh)
        assert all(0.0 <= kw <= 1.0 + 1e-9 for kw in profile)


def test_review_data_5_pwm_day_above_nominal_capacity_raises():
    from data.heating_need_pwm import thermal_daily_pwm_hourly_profile

    with pytest.raises(ValueError, match="24 h"):
        thermal_daily_pwm_hourly_profile([25.0], nominal_power_kw=1.0, hours_per_year=24)


# --- 6: forecast.solar curve on the autumn DST night ---------------------------------------


def test_review_data_6_curve_mapping_autumn_dst_hourly_slots():
    from data.pv_forecast_curve import _map_hourly_data_to_vector

    watts = {f"2026-10-25 {h:02d}:00:00": 1000.0 for h in range(0, 7)}
    start = datetime(2026, 10, 24, 22, 0, tzinfo=ZoneInfo("UTC"))  # 00:00 CEST
    slots = [(start + timedelta(hours=i)).astimezone(VIENNA) for i in range(6)]
    assert [s.hour for s in slots] == [0, 1, 2, 2, 3, 4]
    vector, ok = _map_hourly_data_to_vector(watts, slots)
    assert ok
    assert vector == pytest.approx([1.0] * 6)


# --- 7: PV integral without a Δt cap -------------------------------------------------------


def test_review_data_7_pv_integral_long_gap_returns_none(caplog):
    from data import pv_tuner

    prev = datetime(2026, 7, 1, 12, 0)
    state = {"last_ts": prev.isoformat(timespec="seconds"), "last_power_w": 5000.0}
    with caplog.at_level(logging.WARNING, logger="data.pv_tuner"):
        assert pv_tuner._delta_kwh_from_state(5000.0, prev + timedelta(hours=24), state) is None
    assert any("Lücke" in r.getMessage() for r in caplog.records)
    # A regular cycle still integrates.
    assert pv_tuner._delta_kwh_from_state(
        5000.0, prev + timedelta(minutes=15), state
    ) == pytest.approx(1.25)


def test_review_data_7_one_missed_cycle_starting_a_little_late_still_integrates():
    """Review 2026-11-30: one missed cycle with the next one 7 s late (0.5 h + 7 s) fell
    over the exact 2-cycle bound and wrote 0 kWh PV."""
    from data import pv_tuner

    prev = datetime(2026, 7, 1, 12, 0)
    state = {"last_ts": prev.isoformat(timespec="seconds"), "last_power_w": 4000.0}

    delta = pv_tuner._delta_kwh_from_state(4000.0, prev + timedelta(minutes=30, seconds=7), state)

    assert delta == pytest.approx(4.0 * (30 * 60 + 7) / 3600.0)


# --- 8: EU power reference day after the spring clock change --------------------------------


def _power_frame_for_day(day: date) -> pd.DataFrame:
    start = datetime(day.year, day.month, day.day, tzinfo=VIENNA).astimezone(ZoneInfo("UTC"))
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), VIENNA).astimezone(
        ZoneInfo("UTC")
    )
    hours = []
    t = start
    while t < end:
        hours.append(t.astimezone(VIENNA))
        t += timedelta(hours=1)
    return pd.DataFrame(
        {"eu_wind_mw": [float(h.hour) for h in hours]},
        index=pd.DatetimeIndex(hours, name="slot_datetime"),
    )


def test_review_data_8_reference_day_skips_the_23_hour_day(caplog):
    from data import price_forecast_live as pfl

    slots = [datetime(2026, 3, 30, h, tzinfo=VIENNA) for h in range(24)]
    weather = pd.DataFrame(
        {"eu_wind_speed_kmh": 5.0, "eu_shortwave_radiation_wm2": 6.0},
        index=pd.DatetimeIndex(slots),
    )
    seen: list[date] = []

    def _power_day(day):
        seen.append(day)
        return _power_frame_for_day(day), ()

    with patch.object(pfl, "_archive_latest_complete_day", return_value=date(2026, 3, 29)), patch(
        "config.get_planning_timezone", return_value="Europe/Vienna"
    ), patch.object(pfl, "_cached_feature_input", return_value=weather), patch.object(
        pfl, "_cached_eu_power_day", side_effect=_power_day
    ), caplog.at_level(logging.INFO, logger="data.price_forecast_live"):
        frame = pfl._build_forecast_feature_frame(slots)
    assert seen == [date(2026, 3, 28)]
    assert frame is not None and len(frame) == 24
    assert any("2026-03-28" in r.getMessage() for r in caplog.records if r.levelno == logging.INFO)


# --- 9: stuck-hour marking covers the whole flat run ---------------------------------------


@pytest.mark.parametrize("module_name", ["data.thermal_calibration", "data.thermal_backtest"])
def test_review_data_9_stuck_hours_mark_whole_run(module_name):
    import importlib

    module = importlib.import_module(module_name)
    values = [30.0, 30.5] + [31.0] * 15 + [31.5, 32.0] + [33.0] * 5
    ist = pd.Series(values, index=pd.date_range("2026-01-01", periods=len(values), freq="h"))
    stuck = module._mark_stuck_hours(ist, 12)
    assert stuck.tolist() == [False, False] + [True] * 15 + [False, False] + [False] * 5


# --- 10: historical target from a QH matrix ------------------------------------------------


def test_review_data_10_historical_target_from_qh_matrix_is_kwh():
    from data import consumer_targets

    day = date(2026, 7, 1)
    consumer = {"id": "ev", "daily_target_source": "historical", "daily_target_kwh": 7.0}
    matrix = [{"date": day, "expected_flex_kw": {"ev": 1.0}} for _ in range(96)]
    result = consumer_targets._resolve_single_consumer_daily_target_kwh(consumer, day, matrix, {})
    assert result == pytest.approx(24.0)


# --- 11: Loxone target today when the read fails -------------------------------------------


def test_review_data_11_loxone_read_failure_today_uses_configured_target(caplog):
    from data import consumer_targets

    today = date(2026, 7, 1)
    consumer = {
        "id": "ev",
        "daily_target_source": "loxone",
        "daily_target_kwh": 7.0,
        "loxone_target_kwh_name": "EV_Ziel",
    }
    cache = {today: {"ev": 3.0}}  # partial day, future hours still 0
    with patch.object(
        consumer_targets, "planning_now", return_value=datetime(2026, 7, 1, 9, 0)
    ), patch.object(consumer_targets.ehal_live, "read_generic_value", return_value=None), caplog.at_level(
        logging.WARNING, logger="data.consumer_targets"
    ):
        result = consumer_targets._resolve_single_consumer_daily_target_kwh(consumer, today, None, cache)
    assert result == pytest.approx(7.0)
    assert any("ev" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)


def test_review_data_11_loxone_past_day_stays_historical():
    from data import consumer_targets

    yesterday = date(2026, 6, 30)
    consumer = {
        "id": "ev",
        "daily_target_source": "loxone",
        "daily_target_kwh": 7.0,
        "loxone_target_kwh_name": "EV_Ziel",
    }
    with patch.object(consumer_targets, "planning_now", return_value=datetime(2026, 7, 1, 9, 0)):
        result = consumer_targets._resolve_single_consumer_daily_target_kwh(
            consumer, yesterday, None, {yesterday: {"ev": 11.0}}
        )
    assert result == pytest.approx(11.0)


# --- 12 / 14: climate slots beyond the archive end, NaN, leap year ---------------------------


def _climate_ctx():
    from data.modeled_climate import ModeledClimateContext, ModeledPvSystem
    from data.open_meteo_solar_archive import TiltedSurface

    surface = TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    ctx = ModeledClimateContext(
        lat=47.0,
        lon=15.0,
        timezone="Europe/Vienna",
        pv_systems=[
            ModeledPvSystem(id="pv", label="PV", surface=surface, kwp=10.0, dc_loss_fraction=0.0)
        ],
    )
    return ctx, surface


def _bundle(surface, gti: dict[datetime, float]):
    from data.open_meteo_solar_archive import OpenMeteoClimateBundle

    stamps = sorted(gti)
    return OpenMeteoClimateBundle(
        temperature_c=pd.Series([5.0] * len(stamps), index=pd.DatetimeIndex(stamps)),
        tilted_wm2={surface: pd.Series([gti[s] for s in stamps], index=pd.DatetimeIndex(stamps))},
    )


def test_review_data_12_pv_beyond_archive_end_uses_reference_year(caplog):
    ctx, surface = _climate_ctx()
    ref = datetime(2025, 11, 28, 12)
    ctx.seed_year_bundle(2025, _bundle(surface, {ref: 0.0, ref + timedelta(hours=1): 800.0}))
    in_archive = datetime(2026, 11, 27, 12)
    ctx.seed_year_bundle(
        2026, _bundle(surface, {in_archive: 0.0, in_archive + timedelta(hours=1): 400.0})
    )
    with patch(
        "data.open_meteo_solar_archive.archive_latest_complete_date", return_value=date(2026, 11, 27)
    ), caplog.at_level(logging.INFO, logger="data.modeled_climate"):
        beyond = ctx.pv_kw_at(datetime(2026, 11, 28, 12))
        inside = ctx.pv_kw_at(in_archive)
    assert beyond == pytest.approx(ctx.pv_kw_at(ref))
    assert beyond > 0.0
    assert inside == pytest.approx(ctx.pv_kw_at(ref) / 2.0)
    assert any("2025" in r.getMessage() for r in caplog.records)


def test_review_data_12_nan_inside_archive_raises():
    ctx, surface = _climate_ctx()
    slot = datetime(2025, 6, 1, 12)
    ctx.seed_year_bundle(
        2025, _bundle(surface, {slot: 0.0, slot + timedelta(hours=1): float("nan"), slot + timedelta(hours=2): 1.0})
    )
    with patch(
        "data.open_meteo_solar_archive.archive_latest_complete_date", return_value=date(2026, 11, 27)
    ), pytest.raises(ValueError, match="fehlt"):
        ctx.pv_kw_at(slot)


def test_review_data_12_heating_beyond_archive_end_uses_reference_year():
    ctx, _surface = _climate_ctx()
    profiles = {2025: [1.5] * 8760, 2026: [0.2] * (331 * 24)}  # 2026 archive ends 27 Nov
    with patch(
        "data.open_meteo_solar_archive.archive_latest_complete_date", return_value=date(2026, 11, 27)
    ), patch.object(
        type(ctx), "_thermal_hourly_profile_for_year", lambda self, consumer, year: profiles[year]
    ):
        assert ctx.thermal_consumer_kw_at({"id": "hp"}, datetime(2026, 12, 20, 3)) == pytest.approx(1.5)
        assert ctx.thermal_consumer_kw_at({"id": "hp"}, datetime(2026, 11, 20, 3)) == pytest.approx(0.2)


def test_review_data_12_cooling_beyond_archive_end_uses_reference_year():
    ctx, surface = _climate_ctx()
    marker_2025 = _bundle(surface, {datetime(2025, 1, 1): 0.0})
    marker_2026 = _bundle(surface, {datetime(2026, 1, 1): 0.0})
    ctx.seed_year_bundle(2025, marker_2025)
    ctx.seed_year_bundle(2026, marker_2026)

    def _cooling_year(consumer, profile, *, bundle, collector, house_heat_loss_kw_per_k):
        return [2.0] * 8760 if bundle is marker_2025 else [0.5] * (331 * 24)

    consumer = {"id": "hp", "thermal": {}, "cooling": {"enabled": True}}
    with patch(
        "data.open_meteo_solar_archive.archive_latest_complete_date", return_value=date(2026, 11, 27)
    ), patch("optimizer.house_cooling.cooling_year_hourly_kw", side_effect=_cooling_year), patch.object(
        type(ctx), "_reference_house_heat_loss", lambda self, consumer, thermal: None
    ):
        assert ctx.cooling_kw_at(consumer, {}, datetime(2026, 12, 20, 15)) == pytest.approx(2.0)


def test_review_data_14_leap_year_31_december_has_its_own_hours():
    ctx, _surface = _climate_ctx()
    profile_2024 = [float(i) for i in range(8784)]
    with patch(
        "data.open_meteo_solar_archive.archive_latest_complete_date", return_value=date(2026, 11, 27)
    ), patch.object(type(ctx), "_thermal_hourly_profile_for_year", lambda self, c, year: profile_2024):
        assert ctx.thermal_consumer_kw_at({"id": "hp"}, datetime(2024, 12, 31, 12)) == 8772.0


def test_review_data_14_leap_year_thermal_profile_covers_366_days():
    ctx, surface = _climate_ctx()
    ctx.seed_year_bundle(2024, _bundle(surface, {datetime(2024, 1, 1): 0.0}))
    consumer = {"id": "hp", "nominal_power_kw": 2.0, "thermal": {}}
    with patch("data.modeled_climate.heating_params_from_thermal", return_value={"hp_electric_kw": 2.0}), patch(
        "optimizer.house_gains.thermal_climate_kwargs", return_value={}
    ), patch("data.modeled_climate.daily_electric_kwh", return_value=[4.0] * 366), patch.object(
        type(ctx), "_reference_house_heat_loss", lambda self, consumer, thermal: None
    ):
        profile = ctx._thermal_hourly_profile_for_year(consumer, 2024)
    assert len(profile) == 8784
    assert sum(profile[-24:]) == pytest.approx(4.0)


# --- 15: temperature chart climate bundle with the horizon ---------------------------------


def test_review_data_15_temperature_chart_bundle_uses_horizon():
    from data import modeled_temperatures

    captured: dict = {}

    class _Stop(Exception):
        pass

    def _capture(year, **kwargs):
        captured.update(kwargs)
        raise _Stop

    profile = {
        "horizon_source": "manual",
        "horizon": [{"azimuth_deg": 0.0, "elevation_deg": 20.0}],
    }
    with patch("data.open_meteo_solar_archive.build_open_meteo_climate_bundle_for_year", side_effect=_capture), patch(
        "data.open_meteo_solar_archive.last_full_archive_year", return_value=2025
    ), pytest.raises(_Stop):
        modeled_temperatures._climate_for_temperature_chart(
            profile, None, 47.0, 15.0, "Europe/Vienna", hours=8760
        )
    assert captured.get("horizon") is not None


# --- 16: scenario PV systems with missing fields --------------------------------------------


@pytest.mark.parametrize("missing", ["pv_kwp", "pv_tilt", "pv_azimuth"])
def test_review_data_16_planning_pv_system_missing_field_raises(missing):
    from data.modeled_climate import _planning_systems_from_scenario

    item = {"id": "roof", "pv_kwp": 8.0, "dc_loss_fraction": 0.1, "pv_tilt": 20.0, "pv_azimuth": 0.0}
    item.pop(missing)
    with pytest.raises(ValueError, match=missing):
        _planning_systems_from_scenario({"_planning_pv_systems": [item]})


def test_review_data_16_planning_pv_system_non_dict_raises():
    from data.modeled_climate import _planning_systems_from_scenario

    good = {"id": "roof", "pv_kwp": 8.0, "dc_loss_fraction": 0.1, "pv_tilt": 20.0, "pv_azimuth": 0.0}
    with pytest.raises(ValueError, match="PV-Anlage"):
        _planning_systems_from_scenario({"_planning_pv_systems": [good, "east"]})


# --- 17: ZOH resampling labels partial edge hours as full hours -----------------------------


def test_review_data_17_zoh_edge_hours_are_whole_hours():
    """First hour known only from 12:50 → dropped; the last value 0 kW holds to 15:00."""
    from data.loxone_csv_timeseries import resample_to_hourly_zoh

    idx = pd.to_datetime(["2023-06-01 12:50:00", "2023-06-01 13:00:00", "2023-06-01 14:10:00"])
    hourly = resample_to_hourly_zoh(pd.Series([2.0, 2.0, 0.0], index=idx), timezone_name=TZ)
    assert list(hourly.index) == [pd.Timestamp("2023-06-01 13:00:00"), pd.Timestamp("2023-06-01 14:00:00")]
    assert float(hourly.iloc[0]) == pytest.approx(2.0)
    assert float(hourly.iloc[1]) == pytest.approx(2.0 * 10 / 60)


# --- 18: per-consumer overlay without the air conditioning ---------------------------------


def test_review_data_18_by_consumer_includes_cooling_column():
    from data import cons_data_house_profile as chp

    profile = {"id": "p", "baseload_kwh": 876.0, "consumers": []}
    timestamps = ["2025-07-01 14:00:00", "2025-07-01 15:00:00"]
    with patch.object(chp, "_cooling_column_id", return_value="hp_cooling"), patch(
        "optimizer.house_cooling.cooling_kw_for_slots", return_value=[0.7, 0.9]
    ):
        by_consumer = chp.hourly_kw_by_consumer_for_timestamps(profile, timestamps)
    assert by_consumer["hp_cooling"] == pytest.approx([0.7, 0.9])


# --- 19: weekly sums drop 31 December, padding invents a day, uniform HDD factors ----------


def test_review_data_19_weekly_kwh_keeps_the_whole_year():
    from data import heating_need

    with patch.object(heating_need, "daily_electric_kwh", return_value=[1.0] * 365):
        weekly = heating_need.weekly_electric_kwh(
            living_area_m2=100.0,
            building_class=3,
            heat_efficiency=3.5,
            persons=2,
            latitude=47.0,
            longitude=15.0,
            target_temp_c=21.5,
            heating_limit_c=15.0,
        )
    assert len(weekly) == 52
    assert sum(weekly) == pytest.approx(365.0)


def test_review_data_19_weekly_hourly_profile_invents_no_energy():
    from data.heating_need_pwm import hourly_profile_for_year

    weekly = [168.0] * 51 + [192.0]
    profile = hourly_profile_for_year(weekly, hours_per_year=8760)
    assert len(profile) == 8760
    assert sum(profile) == pytest.approx(sum(weekly))
    assert profile[-1] == pytest.approx(1.0)


def test_review_data_19_hdd_factors_need_a_full_year():
    from data.heating_need import daily_heating_factors

    with pytest.raises(ValueError, match="Tagestemperaturen"):
        daily_heating_factors([5.0] * 200, 21.5, 15.0)


# --- 20: training dataset index in UTC -----------------------------------------------------


def test_review_data_20_training_dataset_index_in_planning_timezone(tmp_path):
    from data.price_forecast_eval import mirror_baseline_prices
    from data.price_forecast_model import TARGET_COLUMN, load_training_dataset

    stamps = pd.date_range("2026-03-27 00:00", "2026-04-01 23:00", freq="h", tz="Europe/Vienna")
    frame = pd.DataFrame(
        {
            TARGET_COLUMN: [float(ts.hour) for ts in stamps],
            "eu_wind_mw": 1.0,
            "eu_solar_mw": 1.0,
            "eu_wind_speed_kmh": 1.0,
            "eu_shortwave_radiation_wm2": 1.0,
            "eu_load_mw": 1.0,
            "eu_residual_load_mw": 1.0,
            "hour": [ts.hour for ts in stamps],
        },
        index=pd.Index([ts.isoformat() for ts in stamps], name="slot_datetime"),
    )
    path = tmp_path / "price_training_test.csv"
    frame.to_csv(path)
    with patch("config.get_planning_timezone", return_value="Europe/Vienna"):
        loaded = load_training_dataset(path, feature_variant="base")
    assert str(loaded.index.tz) == "Europe/Vienna"
    assert (loaded.index.hour == loaded["hour"]).all()
    after_change = loaded.loc[loaded.index >= pd.Timestamp("2026-03-31", tz="Europe/Vienna")]
    mirrored = mirror_baseline_prices(after_change, price_lookup=loaded[TARGET_COLUMN])
    # Same wall-clock hour on the previous day: the mirror of hour h is h.
    assert (mirrored.to_numpy() == after_change.index.hour.to_numpy()).all()


# --- 21: dev page evaluates a model trained on the holdout --------------------------------


def test_review_data_21_cached_model_trained_on_holdout_is_refitted(tmp_path):
    from data import price_forecast_viz as viz
    from data.price_forecast_model import save_price_model

    index = pd.date_range("2025-01-01", periods=200, freq="h", tz="Europe/Vienna")
    full = pd.DataFrame(
        {
            "price_epex_cent_kwh": [float(i % 24) for i in range(200)],
            "eu_wind_mw": [float(i % 7) for i in range(200)],
            "eu_solar_mw": [float(i % 5) for i in range(200)],
            "eu_wind_speed_kmh": [float(i % 3) for i in range(200)],
            "eu_shortwave_radiation_wm2": [float(i % 11) for i in range(200)],
        },
        index=index,
    )
    full_model = viz.fit_price_model(full, feature_variant=viz.feature_variant_for_frame(full))
    path = tmp_path / "model.json"
    save_price_model(full_model, path)
    train, _test = viz.split_train_test(full, train_ratio=0.8)
    model = viz.load_model_or_fit(train, path)
    assert pd.Timestamp(model.trained_range_end) <= train.index[-1]


# --- ui 17: sunrise hour, one cycle back ---------------------------------------------------


def test_review_ui_17_sunrise_hour_cycle_back_reaches_yesterday():
    from data.planning_window import compute_sunrise_anchors, official_sun_times

    lat, lon, tz = 47.404, 15.258, "Europe/Vienna"
    sunrise, _ = official_sun_times(date(2026, 6, 15), lat, lon, tz)
    now = sunrise + timedelta(minutes=1)
    shifted = compute_sunrise_anchors(now, lat, lon, tz, cycle_offset=1)
    assert shifted.sa0.date() == date(2026, 6, 14)
    assert shifted.sa1 == now
