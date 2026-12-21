"""Irradiance per surface computed from one site request, against Open-Meteo's own values.

``tests/fixtures/tilted_irradiance/munich.json``: Open-Meteo Historical Forecast API, 14 days in
winter and in summer at a neutral point, ``global_tilted_irradiance`` of four surfaces.
Data: https://open-meteo.com/, CC BY 4.0.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from data.solar_horizon import HorizonProfile, shade_tilted_wm2
from data.tilted_irradiance import beam_factor, tilted_irradiance_wm2

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "tilted_irradiance" / "munich.json").read_text("utf-8")
)
LAT, LON = _FIXTURE["latitude"], _FIXTURE["longitude"]
PERIODS = ("winter", "summer")
SURFACES = ("30|0", "30|180", "90|-90", "90|0")
_HILLS = HorizonProfile(
    points=((-120.0, 8.0), (-60.0, 20.0), (0.0, 12.0), (60.0, 18.0), (120.0, 5.0))
)
_WALL = HorizonProfile(points=((-180.0, 80.0), (0.0, 80.0)))
_NOON = datetime(2026, 6, 21, 12)


def _surface(key: str) -> dict:
    tilt, azimuth = key.split("|")
    return {"tilt_deg": float(tilt), "azimuth_deg": float(azimuth)}


def _recorded(period: str) -> tuple[list[datetime], dict]:
    data = _FIXTURE["periods"][period]
    return [datetime.fromisoformat(raw) for raw in data["time"]], data


def _computed(period: str, key: str, horizon) -> list[float]:
    stamps, data = _recorded(period)
    return tilted_irradiance_wm2(
        stamps,
        ghi_wm2=data["shortwave_radiation"],
        dni_wm2=data["direct_normal_irradiance"],
        diffuse_wm2=data["diffuse_radiation"],
        lat=LAT,
        lon=LON,
        horizon=horizon,
        **_surface(key),
    )


def _deviation(values, reference) -> float:
    """Sum of the absolute hourly errors as a share of the reference total."""
    return sum(abs(a - b) for a, b in zip(values, reference, strict=True)) / sum(reference)


@pytest.mark.parametrize("period", PERIODS)
@pytest.mark.parametrize("key", SURFACES)
def test_matches_open_meteo_tilted_irradiance(period, key):
    reference = _recorded(period)[1]["global_tilted_irradiance"][key]
    values = _computed(period, key, None)
    assert _deviation(values, reference) <= 0.01
    assert max(abs(a - b) for a, b in zip(values, reference)) <= 10.0


@pytest.mark.parametrize("period", PERIODS)
@pytest.mark.parametrize("key", SURFACES)
def test_shading_matches_the_mask_on_open_meteo_values(period, key):
    """Same total as subtracting the blocked beam (archive path). Single hours differ more:
    where the sun crosses the horizon line, six samples per hour resolve it instead of four."""
    stamps, data = _recorded(period)
    masked = shade_tilted_wm2(
        stamps,
        data["global_tilted_irradiance"][key],
        data["direct_normal_irradiance"],
        lat=LAT,
        lon=LON,
        horizon=_HILLS,
        **_surface(key),
    )
    assert sum(_computed(period, key, _HILLS)) == pytest.approx(sum(masked), rel=0.01)


def _one_hour(stamp=_NOON, *, ghi=800.0, dni=700.0, diffuse=100.0, tilt=0.0, azimuth=0.0, horizon=None):
    return tilted_irradiance_wm2(
        [stamp], ghi_wm2=[ghi], dni_wm2=[dni], diffuse_wm2=[diffuse], lat=LAT, lon=LON,
        tilt_deg=tilt, azimuth_deg=azimuth, horizon=horizon,
    )[0]


def test_sun_behind_the_horizon_leaves_sky_and_ground_only():
    assert _one_hour(horizon=_WALL) == pytest.approx(100.0)
    # Vertical: half of the sky, half of the ground at albedo 0.2.
    assert _one_hour(tilt=90.0, horizon=_WALL) == pytest.approx(100.0 / 2 + 800.0 * 0.2 / 2)
    assert _one_hour(tilt=90.0) > _one_hour(tilt=90.0, horizon=_WALL)


def test_low_horizon_changes_nothing_at_noon():
    low = HorizonProfile(points=((-180.0, 5.0), (0.0, 5.0)))
    assert _one_hour(tilt=30.0, horizon=low) == _one_hour(tilt=30.0)


def test_beam_factor_is_a_mean_over_the_time_with_sun():
    where = dict(lat=LAT, lon=LON, tilt_deg=0.0, azimuth_deg=0.0, horizon=None)
    assert beam_factor(datetime(2026, 6, 21, 0), **where) == 0.0
    # Sunrise at about 03:13 UTC: only the samples with the sun up count, none is averaged as 0.
    sunrise_hour = beam_factor(datetime(2026, 6, 21, 4), **where)
    assert math.sin(math.radians(1.0)) < sunrise_hour < math.sin(math.radians(7.0))


def test_aware_stamps_are_read_as_utc():
    aware = _NOON.replace(tzinfo=timezone.utc).astimezone(timezone(timedelta(hours=2)))
    assert _one_hour(aware, tilt=30.0) == _one_hour(tilt=30.0)


@pytest.mark.parametrize("missing", ["ghi", "dni", "diffuse"])
def test_missing_component_makes_the_hour_missing(missing):
    assert _one_hour(**{missing: None}) is None


def test_series_of_different_length_fail_loud():
    with pytest.raises(ValueError, match="unterschiedlich lang"):
        tilted_irradiance_wm2(
            [_NOON], ghi_wm2=[1.0, 2.0], dni_wm2=[1.0], diffuse_wm2=[1.0], lat=LAT, lon=LON,
            tilt_deg=0.0, azimuth_deg=0.0, horizon=None,
        )
