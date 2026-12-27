"""Synthetic cons_data models every PV system on its own roof surface."""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest

from data.modeled_climate import ModeledClimateContext
from data.open_meteo_climate_series import (
    OpenMeteoClimateBundle,
    TiltedSurface,
    irradiance_wm2_to_pv_kw,
)

SOUTH = TiltedSurface(tilt_deg=20.0, azimuth_deg=10.0)
NORTH = TiltedSurface(tilt_deg=20.0, azimuth_deg=-170.0)
GTI_WM2 = {SOUTH: 600.0, NORTH: 200.0}
AIR_C = 10.0
PROFILE = {
    "id": "two_roofs",
    "annual_kwh": 3500.0,
    "consumers": [],
    "latitude": 48.0,
    "longitude": 14.0,
    "timezone_name": "Europe/Vienna",
    "default_pv_tilt": SOUTH.tilt_deg,
    "default_pv_azimuth": SOUTH.azimuth_deg,
}


def _system(pv_id: str, surface: TiltedSurface, kwp: float, loss: float) -> dict:
    return {
        "id": pv_id,
        "pv_kwp": kwp,
        "pv_tilt": surface.tilt_deg,
        "pv_azimuth": surface.azimuth_deg,
        "dc_loss_fraction": loss,
    }


def _generated_pv_kw(monkeypatch, systems: list[dict]) -> float:
    from scripts import generate_cons_data as gcd

    index = pd.date_range("2025-06-01", "2025-06-03", freq="h")
    bundle = OpenMeteoClimateBundle(
        temperature_c=pd.Series(AIR_C, index=index),
        tilted_wm2={surface: pd.Series(wm2, index=index) for surface, wm2 in GTI_WM2.items()},
    )
    monkeypatch.setattr(
        ModeledClimateContext, "_bundle_for_calendar_year", lambda _self, _year: bundle
    )
    monkeypatch.setattr(gcd, "require_runtime_house_profile", lambda: PROFILE)
    monkeypatch.setattr(gcd.config, "get_planning_pv_systems", lambda: systems)
    df = gcd.build_synthetic(date(2025, 6, 1), date(2025, 6, 1))
    return float(df.loc[datetime(2025, 6, 1, 12), "pv_kw"])


def _expected_kw(surface: TiltedSurface, kwp: float, loss: float) -> float:
    return irradiance_wm2_to_pv_kw(
        GTI_WM2[surface], kwp, air_temperature_c=AIR_C, dc_loss_fraction=loss
    )


def test_each_pv_system_uses_its_own_surface_and_losses(monkeypatch):
    systems = [_system("south", SOUTH, 5.0, 0.1), _system("north", NORTH, 7.0, 0.2)]
    expected = _expected_kw(SOUTH, 5.0, 0.1) + _expected_kw(NORTH, 7.0, 0.2)
    assert _generated_pv_kw(monkeypatch, systems) == pytest.approx(expected, abs=1e-3)


def test_single_system_does_not_take_the_profile_default_surface(monkeypatch):
    systems = [_system("north", NORTH, 7.0, 0.1)]
    expected = _expected_kw(NORTH, 7.0, 0.1)
    assert _generated_pv_kw(monkeypatch, systems) == pytest.approx(expected, abs=1e-3)


def test_no_pv_system_gives_no_pv(monkeypatch):
    """Without a PV system the generated PV power is 0 kW."""
    assert _generated_pv_kw(monkeypatch, []) == 0.0


@pytest.mark.parametrize(
    "field, value", [("pv_azimuth", 100.0), ("pv_tilt", 35.0), ("dc_loss_fraction", 0.2)]
)
def test_changed_pv_system_marks_the_data_as_stale(monkeypatch, field, value):
    """Changing a value of one PV system changes the data fingerprint."""
    from data import cons_data_house_profile as module

    systems = [_system("south", SOUTH, 5.0, 0.1), _system("north", NORTH, 7.0, 0.1)]
    monkeypatch.setattr(module, "resolve_runtime_house_profile", lambda: PROFILE)
    monkeypatch.setattr(module.config, "get_planning_pv_systems", lambda: systems)
    before = module.current_cons_data_synthesis_fingerprint()
    assert module.current_cons_data_synthesis_fingerprint() == before
    systems[1][field] = value
    assert module.current_cons_data_synthesis_fingerprint() != before


def test_changed_horizon_marks_the_data_as_stale():
    from data.cons_data_house_profile import house_profile_cons_data_fingerprint

    shaded = {
        **PROFILE,
        "horizon_source": "manual",
        "horizon": [{"azimuth_deg": 0.0, "elevation_deg": 15.0}],
    }
    assert house_profile_cons_data_fingerprint(shaded) != house_profile_cons_data_fingerprint(PROFILE)


def test_int_and_float_spelling_of_a_pv_system_is_the_same_data():
    """int and float spelling of a PV system give the same fingerprint."""
    from data.cons_data_house_profile import house_profile_cons_data_fingerprint

    as_int = {"pv_kwp": 5, "pv_tilt": 30, "pv_azimuth": 0, "dc_loss_fraction": None}
    as_float = {"pv_kwp": 5.0, "pv_tilt": 30.0, "pv_azimuth": 0.0, "dc_loss_fraction": None}
    assert house_profile_cons_data_fingerprint(
        PROFILE, pv_systems=[as_int]
    ) == house_profile_cons_data_fingerprint(PROFILE, pv_systems=[as_float])
