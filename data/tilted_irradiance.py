"""Irradiance on a tilted surface from GHI, DNI and diffuse irradiance (pure, no network).

One Open-Meteo request per site carries the three components; every PV system, collector and
window surface is computed from them. Same model as Open-Meteo's ``global_tilted_irradiance``:

    GTI = DNI × Σ(visible_i × max(0, cos AOI_i)) / n_up
          + DHI × (1 + cos tilt) / 2                (isotropic sky)
          + GHI × albedo × (1 − cos tilt) / 2       (ground reflection)

Every hourly value is the mean of the hour **before** its stamp, so the sun position is sampled
``SUB_SAMPLES`` times inside that hour. ``n_up`` counts the samples with the sun above 0°: the
hourly DNI only exists while the sun is up. ``visible_i`` is 0 while the sun is behind the
site's horizon line (SUSI P3a); diffuse and ground-reflected irradiance stay.

Azimuth as in Open-Meteo: 0° = south, -90° = east, 90° = west.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Sequence

from data.solar_horizon import HorizonProfile, cos_incidence, sun_position

GROUND_ALBEDO = 0.2
SUB_SAMPLES = 6


@lru_cache(maxsize=20000)
def _sun_up_samples(
    lat: float, lon: float, stamp_utc: datetime
) -> tuple[tuple[float, float], ...]:
    """(elevation, azimuth) at the sample moments with the sun up, hour ending at the stamp."""
    step = 60.0 / SUB_SAMPLES
    positions = (
        sun_position(lat, lon, stamp_utc - timedelta(minutes=step * (index + 0.5)))
        for index in range(SUB_SAMPLES)
    )
    return tuple((elevation, azimuth) for elevation, azimuth in positions if elevation > 0.0)


def beam_factor(
    stamp_utc: datetime,
    *,
    lat: float,
    lon: float,
    tilt_deg: float,
    azimuth_deg: float,
    horizon: HorizonProfile | None,
) -> float:
    """Share of the hour's DNI that reaches the surface (0 at night)."""
    if stamp_utc.tzinfo is not None:
        stamp_utc = stamp_utc.astimezone(timezone.utc).replace(tzinfo=None)
    samples = _sun_up_samples(round(float(lat), 4), round(float(lon), 4), stamp_utc)
    if not samples:
        return 0.0
    total = 0.0
    for elevation, azimuth in samples:
        if horizon is not None and elevation < horizon.elevation_at(azimuth):
            continue
        total += max(
            0.0, cos_incidence(elevation, azimuth, tilt_deg=tilt_deg, azimuth_deg=azimuth_deg)
        )
    return total / len(samples)


def tilted_irradiance_wm2(
    stamps_utc: Sequence[datetime],
    *,
    ghi_wm2: Sequence[float | None],
    dni_wm2: Sequence[float | None],
    diffuse_wm2: Sequence[float | None],
    lat: float,
    lon: float,
    tilt_deg: float,
    azimuth_deg: float,
    horizon: HorizonProfile | None,
) -> list[float | None]:
    """Hourly irradiance (W/m²) on one surface; an hour with a missing component is None."""
    lengths = (len(stamps_utc), len(ghi_wm2), len(dni_wm2), len(diffuse_wm2))
    if len(set(lengths)) != 1:
        raise ValueError(
            "Einstrahlung auf die Fläche: Zeitstempel, Global-, Direkt- und Diffusstrahlung sind "
            f"unterschiedlich lang {lengths}."
        )
    cos_tilt = math.cos(math.radians(tilt_deg))
    sky_view = (1.0 + cos_tilt) / 2.0
    ground_view = (1.0 - cos_tilt) / 2.0
    out: list[float | None] = []
    for stamp, ghi, dni, diffuse in zip(stamps_utc, ghi_wm2, dni_wm2, diffuse_wm2):
        if ghi is None or dni is None or diffuse is None:
            out.append(None)
            continue
        beam = dni * beam_factor(
            stamp, lat=lat, lon=lon, tilt_deg=tilt_deg, azimuth_deg=azimuth_deg, horizon=horizon
        )
        out.append(beam + diffuse * sky_view + ghi * GROUND_ALBEDO * ground_view)
    return out
