"""Site forecasts for tests that replace ``outdoor_forecast._fetch_site_weather``."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import config
from data import outdoor_forecast as of


class FixedSurfaceWeather(of.SiteWeather):
    """Every surface gets the site's GHI series: for tests that are not about the transposition."""

    def tilted_wm2(self, tilt, azimuth, shading):
        return self.series[of.HOURLY_GHI_VAR]


def fixed_surface_weather(
    first_local: datetime,
    hours: int,
    *,
    irradiance: Callable[[int], float],
    temperature: Callable[[int], float],
) -> FixedSurfaceWeather:
    """``hours`` values from ``first_local`` (naive wall clock of the planning timezone)."""
    first_utc = (
        first_local.replace(tzinfo=ZoneInfo(config.get_planning_timezone()))
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )
    wm2 = [float(irradiance(h)) for h in range(hours)]
    return FixedSurfaceWeather(
        latitude=0.0,
        longitude=0.0,
        stamps_utc=[first_utc + timedelta(hours=h) for h in range(hours)],
        series={
            of.HOURLY_TEMP_VAR: [float(temperature(h)) for h in range(hours)],
            of.HOURLY_GHI_VAR: wm2,
            of.HOURLY_DNI_VAR: [0.0] * hours,
            of.HOURLY_DIFFUSE_VAR: list(wm2),
        },
    )
