"""Climate bundle series on the slot stamp and on a gapless wall-clock year.

Review 2026-11-28, ``data`` 1 rest and ``data`` 4: the archive GTI series handed to the
year model (window gains, collector) was read at stamp h for slot h (the value stamped h is
the mean of the preceding hour), and the local-naive year series (spring hour missing,
autumn hour averaged: 8759 values) were indexed by position, so from the spring clock
change on every hour got the next hour's temperature.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from data.open_meteo_climate_series import OpenMeteoClimateBundle, TiltedSurface

_YEAR = 2025
_SPRING_GAP = pd.Timestamp("2025-03-30 02:00")  # Europe/Vienna: 02:00 does not exist
_SURFACE = TiltedSurface(tilt_deg=90.0, azimuth_deg=0.0)


def _local_naive_year() -> pd.Series:
    """Value = position of the hour in the gapless wall-clock year, spring hour dropped."""
    full = pd.date_range(f"{_YEAR}-01-01", periods=8760, freq="h")
    series = pd.Series(range(8760), index=full, dtype=float)
    return series.drop(_SPRING_GAP)


def _bundle() -> OpenMeteoClimateBundle:
    year = _local_naive_year()
    return OpenMeteoClimateBundle(temperature_c=year, tilted_wm2={_SURFACE: year.copy()})


def _position(stamp: str) -> int:
    return int((pd.Timestamp(stamp) - pd.Timestamp(f"{_YEAR}-01-01")) // pd.Timedelta(hours=1))


def test_gapless_year_has_one_value_per_wall_clock_hour():
    from data.open_meteo_climate_series import gapless_wall_clock_hours

    gapless = gapless_wall_clock_hours(_local_naive_year())

    assert len(gapless) == 8760
    assert gapless.index[0] == pd.Timestamp("2025-01-01 00:00")
    # The skipped hour takes the value of the hour the clock lands on.
    assert gapless[_SPRING_GAP] == float(_position("2025-03-30 03:00"))
    assert gapless.iloc[_position("2025-07-01 12:00")] == float(_position("2025-07-01 12:00"))


def test_gapless_refuses_a_hole_longer_than_one_hour():
    from data.open_meteo_climate_series import gapless_wall_clock_hours

    series = _local_naive_year().drop(pd.Timestamp("2025-03-30 03:00"))

    with pytest.raises(ValueError, match="2025-03-30"):
        gapless_wall_clock_hours(series)


def test_collector_surface_series_is_on_the_slot_stamp():
    bundle = _bundle()

    series = bundle.collector_surface_series(_SURFACE)

    slot = datetime(2025, 7, 1, 12)
    assert series[pd.Timestamp(slot)] == bundle._irradiance_wm2_at(_SURFACE, slot)
    assert series[pd.Timestamp(slot)] == float(_position("2025-07-01 13:00"))
    assert len(series) == 8760


def test_year_model_climate_kwargs_are_gapless_and_on_the_slot_stamp():
    from house_config.house_gains import SOLAR_GAINS_KEY
    from optimizer.house_gains import thermal_climate_kwargs

    thermal = {
        "solar_thermal_area_m2": 5.0,
        SOLAR_GAINS_KEY: {
            "enabled": True,
            "window_area_m2": {"s": 4.0, "e": 0.0, "w": 0.0, "n": 0.0},
            "g_value": 0.5,
            "frame_shading_factor": 0.7,
        },
    }
    bundle = _bundle()

    kwargs = thermal_climate_kwargs(bundle, thermal, _SURFACE)

    temp = kwargs["hourly_temperature_c"]
    assert len(temp) == 8760
    assert temp[pd.Timestamp("2025-07-01 12:00")] == float(_position("2025-07-01 12:00"))
    wm2 = kwargs["hourly_collector_wm2"]
    assert wm2[pd.Timestamp("2025-07-01 12:00")] == float(_position("2025-07-01 13:00"))
    gain = kwargs["hourly_solar_gain_kw"]
    factor = 0.5 * 0.7 / 1000.0 * 4.0
    assert gain[pd.Timestamp("2025-07-01 12:00")] == pytest.approx(
        _position("2025-07-01 13:00") * factor
    )


def test_thermal_rc_profile_reads_the_hour_of_the_slot_after_the_spring_change(monkeypatch):
    from data.modeled_climate import ModeledClimateContext
    from house_config import thermal_rc_profile

    # The profile is the ambient input itself: the value at a slot is the temperature used.
    monkeypatch.setattr(
        thermal_rc_profile,
        "thermal_rc_hourly_kw_from_ambient",
        lambda _consumer, ambient: [float(v) for v in ambient],
    )
    climate = ModeledClimateContext(lat=47.4, lon=9.7, timezone="Europe/Vienna")
    climate.seed_year_bundle(_YEAR, _bundle())
    monkeypatch.setattr(climate, "_thermal_rc_archive_year", lambda year: year)

    kw = climate.thermal_rc_consumer_kw_at({"id": "rc"}, datetime(2025, 7, 1, 12))

    assert kw == float(_position("2025-07-01 12:00"))


# --- review of ea9a68fd / 73cccbf7 (2026-11-30) ---------------------------------------------


def test_collector_series_fills_the_slot_before_the_spring_change():
    """Slot 01:00 on the spring day reads the stamp 03:00 (the mean of 01:00 CET .. 03:00
    CEST); only the last hour of the window has no next stamp."""
    series = _bundle().collector_surface_series(_SURFACE)

    assert series[pd.Timestamp("2025-03-30 01:00")] == float(_position("2025-03-30 03:00"))
    assert series.isna().sum() == 1
    assert pd.isna(series.iloc[-1])


def test_a_slot_with_a_zone_is_refused_by_the_bundle_and_converted_by_the_helper():
    from zoneinfo import ZoneInfo

    from data.open_meteo_climate_series import local_wall_clock_slot

    aware = datetime(2025, 7, 1, 10, tzinfo=ZoneInfo("UTC"))
    with pytest.raises(ValueError, match="Zeitzone"):
        _bundle()._irradiance_wm2_at(_SURFACE, aware)
    assert local_wall_clock_slot(aware, "Europe/Vienna") == datetime(2025, 7, 1, 12)


@pytest.mark.parametrize("which", ["collector", "window"])
def test_live_archive_fallbacks_accept_planning_slots_with_a_zone(monkeypatch, which):
    """Bug (review 2026-11-30): the planning matrix carries aware slots; the archive
    fallback compared them with the naive archive index and raised TypeError."""
    from zoneinfo import ZoneInfo

    import data.open_meteo_solar_archive as archive
    from data.modeled_climate import ModeledClimateContext

    climate = ModeledClimateContext(lat=47.4, lon=9.7, timezone="Europe/Vienna")
    climate.seed_year_bundle(_YEAR, _bundle())
    monkeypatch.setattr(ModeledClimateContext, "for_house_profile", lambda *a, **k: climate)
    monkeypatch.setattr(archive, "last_full_archive_year", lambda *a, **k: _YEAR)
    start = datetime(2026, 7, 1, 12, tzinfo=ZoneInfo("Europe/Vienna"))

    if which == "collector":
        from optimizer.thermal_live_solar import _archive_year_collector_solar_kw

        values = _archive_year_collector_solar_kw({}, _SURFACE, 1.0, start, 2)
        expected = _bundle().thermal_kwh_at(_SURFACE, 1.0, datetime(2025, 7, 1, 12))
    else:
        from optimizer.thermal_live_gains import _archive_window_wm2

        values = _archive_window_wm2({}, _SURFACE, start, 2)
        expected = float(_position("2025-07-01 13:00"))

    assert len(values) == 2
    assert values[0] == pytest.approx(expected)
