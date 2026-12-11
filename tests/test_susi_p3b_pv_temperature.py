"""SUSI P3b: PV DC power with the SUSI temperature model and ``dc_loss_fraction``.

Before P3b every irradiance path computed GTI / 1000 × kWp (STC, no losses): 1610 kWh/kWp·a
for a 30° south roof at 47.24° N in 2025 versus 1100–1300 in practice (backlog item
"SUSI P3b — PV temperature model").
"""
from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from data import outdoor_forecast as of
from data.open_meteo_climate_series import (
    OpenMeteoClimateBundle,
    TiltedSurface,
    irradiance_wm2_to_pv_kw,
    pv_temperature_factor,
)
from house_config.entity_resolution import normalize_pv_system
from house_config.pv_losses import DEFAULT_PV_DC_LOSS_FRACTION
from runtime_store.migration.registry import STEP_BY_ID

ROOT = Path(__file__).resolve().parents[1]
_STUDY_CACHE = ROOT / "studies" / "viability" / "cache" / "open_meteo"
_NOW = datetime(2026, 11, 21, 10, 0, 0)


def test_temperature_factor_is_susi_model():
    # Cell = air + 30 K; −0.47 %/K above 25 °C cell temperature.
    assert pv_temperature_factor(-5.0) == pytest.approx(1.0)
    assert pv_temperature_factor(15.0) == pytest.approx(1.0 - 0.0047 * 20.0)
    assert pv_temperature_factor(-15.0) == pytest.approx(1.0 + 0.0047 * 10.0)


def test_pv_kw_applies_temperature_and_dc_loss():
    kw = irradiance_wm2_to_pv_kw(800.0, 10.0, air_temperature_c=15.0, dc_loss_fraction=0.1)
    assert kw == pytest.approx(round(8.0 * (1.0 - 0.094) * 0.9, 3))
    # No losses only at −5 °C air and dc_loss 0: the former STC value.
    assert irradiance_wm2_to_pv_kw(
        800.0, 10.0, air_temperature_c=-5.0, dc_loss_fraction=0.0
    ) == pytest.approx(8.0)


def test_pv_kw_without_irradiance_needs_no_temperature():
    assert irradiance_wm2_to_pv_kw(None, 10.0, air_temperature_c=None, dc_loss_fraction=0.1) == 0.0
    assert irradiance_wm2_to_pv_kw(0.0, 10.0, air_temperature_c=None, dc_loss_fraction=0.1) == 0.0


def test_pv_kw_with_irradiance_and_no_temperature_fails_loud():
    with pytest.raises(ValueError, match="Lufttemperatur fehlt"):
        irradiance_wm2_to_pv_kw(500.0, 10.0, air_temperature_c=None, dc_loss_fraction=0.1)


@pytest.mark.parametrize("bad", [-0.01, 1.0, "x", None, True])
def test_pv_kw_rejects_invalid_dc_loss(bad):
    with pytest.raises(ValueError, match="dc_loss_fraction"):
        irradiance_wm2_to_pv_kw(500.0, 10.0, air_temperature_c=10.0, dc_loss_fraction=bad)


def test_bundle_uses_gti_of_next_stamp_and_temperature_of_slot_hour():
    surface = TiltedSurface(30.0, 0.0)
    index = pd.date_range("2025-07-01 12:00", periods=3, freq="h")
    bundle = OpenMeteoClimateBundle(
        temperature_c=pd.Series([20.0, 35.0, 10.0], index=index),
        tilted_wm2={surface: pd.Series([0.0, 900.0, 100.0], index=index)},
    )
    kw = bundle.pv_kw_at(surface, 10.0, datetime(2025, 7, 1, 12), dc_loss_fraction=0.1)
    # GTI stamped 13:00 (mean of 12–13 h), temperature stamped 12:00 (20 °C → cell 50 °C).
    assert kw == pytest.approx(round(9.0 * (1.0 - 0.0047 * 25.0) * 0.9, 3))


def test_year_yield_of_30_degree_south_roof_is_in_practical_range():
    """Done criterion: 30° south at 47.24° N, weather year 2025, default losses."""
    from data.open_meteo_solar_archive import _load_bundle_from_cache

    surface = TiltedSurface(30.0, 0.0)
    bundle = _load_bundle_from_cache(
        47.24, 9.6, "Europe/Vienna", date(2025, 1, 1), date(2025, 12, 31), [surface],
        cache_dir=_STUDY_CACHE,
    )
    assert bundle is not None, "Studien-Cache 2025 fehlt"
    hours = pd.date_range("2025-01-01 00:00", "2025-12-31 22:00", freq="h")
    stc_kwh = float(bundle.tilted_wm2[surface].sum()) / 1000.0
    dc_kwh = sum(
        bundle.pv_kw_at(
            surface, 1.0, hour.to_pydatetime(), dc_loss_fraction=DEFAULT_PV_DC_LOSS_FRACTION
        )
        for hour in hours
    )
    assert 1580.0 < stc_kwh < 1640.0  # the former STC result (≈ 1610 kWh/kWp)
    assert 1250.0 < dc_kwh < 1350.0  # DC side, before η_inv (≈ 1307)
    # After a typical inverter (η_inv 0.96): inside the practical range 1100–1300.
    assert 1100.0 <= dc_kwh * 0.96 <= 1300.0


def test_planning_pv_entry_carries_dc_loss_and_loader_requires_it():
    raw = {"id": "dach", "kwp": 5.0, "pv_tilt": 30, "pv_azimuth": 0, "inverter_id": "wr"}
    with pytest.raises(ValueError, match="dm6.pv_dc_loss"):
        normalize_pv_system(raw, 0)
    spec = normalize_pv_system({**raw, "dc_loss_fraction": 0.05}, 0)
    assert spec["dc_loss_fraction"] == pytest.approx(0.05)
    with pytest.raises(ValueError, match="zwischen 0 und 1"):
        normalize_pv_system({**raw, "dc_loss_fraction": 1.2}, 0)


def test_modeled_systems_take_dc_loss_from_component():
    from data.modeled_climate import ModeledClimateContext

    ctx = ModeledClimateContext.from_scenario(
        {
            "latitude": 47.24,
            "longitude": 9.6,
            "_planning_pv_systems": [
                {"id": "a", "pv_kwp": 4.0, "pv_tilt": 30, "pv_azimuth": 0, "dc_loss_fraction": 0.2},
            ],
        }
    )
    assert ctx.pv_systems[0].dc_loss_fraction == pytest.approx(0.2)
    with pytest.raises(ValueError, match="dc_loss_fraction fehlt"):
        ModeledClimateContext.from_scenario(
            {
                "latitude": 47.24,
                "longitude": 9.6,
                "_planning_pv_systems": [
                    {"id": "a", "pv_kwp": 4.0, "pv_tilt": 30, "pv_azimuth": 0},
                ],
            }
        )


def test_planning_dc_loss_fraction_is_kwp_weighted():
    from data.modeled_climate import planning_dc_loss_fraction

    systems = [
        {"id": "a", "pv_kwp": 6.0, "dc_loss_fraction": 0.1},
        {"id": "b", "pv_kwp": 2.0, "dc_loss_fraction": 0.3},
    ]
    assert planning_dc_loss_fraction(systems) == pytest.approx(0.15)
    assert planning_dc_loss_fraction([]) == pytest.approx(DEFAULT_PV_DC_LOSS_FRACTION)


# --- migration dm6.pv_dc_loss ------------------------------------------------------------


def _components(*pv_systems: dict) -> dict:
    return {"earnie_data_model": 6, "inverters": [], "batteries": [], "pv_systems": list(pv_systems)}


def test_migration_writes_default_only_where_missing():
    step = STEP_BY_ID["dm6.pv_dc_loss"]
    docs = {
        "components.json": _components(
            {"id": "a", "kwp": 5.0, "inverter_id": "wr"},
            {"id": "b", "kwp": 3.0, "inverter_id": "wr", "dc_loss_fraction": 0.04},
        )
    }
    before = copy.deepcopy(docs)
    assert step.detect(docs)
    result = step.apply(docs, {})
    assert docs == before  # pure
    assert result.changed_files == ("components.json",)
    systems = {s["id"]: s for s in result.docs["components.json"]["pv_systems"]}
    assert systems["a"]["dc_loss_fraction"] == pytest.approx(0.1)
    assert systems["b"]["dc_loss_fraction"] == pytest.approx(0.04)
    assert not step.detect(result.docs)
    todos = step.manual_todos(docs, result.docs)
    assert len(todos) == 1 and "`a`" in todos[0].text_de and "`b`" not in todos[0].text_de


def test_migration_not_pending_without_pv_or_when_complete():
    step = STEP_BY_ID["dm6.pv_dc_loss"]
    assert not step.detect({"components.json": _components()})
    assert not step.detect(
        {"components.json": _components({"id": "a", "kwp": 5.0, "dc_loss_fraction": 0.1})}
    )
    assert not step.detect({})


def test_shipped_packs_carry_dc_loss():
    for rel in (
        "share/config/components.example.json",
        "tests/fixtures/backtesting/components.json",
        "studies/poc_cloud/pack/config/components.json",
    ):
        doc = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        for pv in doc.get("pv_systems") or []:
            assert "dc_loss_fraction" in pv, rel


# --- Live forecast: temperature of the same request, recorded for the replay -------------


@pytest.fixture
def _clear_forecast_caches():
    of._CACHE.clear()
    of._TILTED_CACHE.clear()
    yield
    of._CACHE.clear()
    of._TILTED_CACHE.clear()


def _fake_fetch(calls: list):
    def _fetch(lat, lon, *, forecast_days, hourly_vars, extra_params=None, payload_transform=None):
        calls.append(hourly_vars)
        day0 = _NOW.replace(hour=0)
        series = {
            of.HOURLY_TILTED_VAR: [(day0 + timedelta(hours=h), 500.0) for h in range(72)],
            of.HOURLY_TEMP_VAR: [(day0 + timedelta(hours=h), float(h % 24)) for h in range(72)],
        }
        return {var: series[var] for var in hourly_vars}

    return _fetch


def test_pv_forecast_inputs_return_temperature_of_same_request(monkeypatch, _clear_forecast_caches):
    calls: list = []
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fake_fetch(calls))
    wm2, temps = of.get_hourly_tilted_pv_forecast_inputs(
        horizon=3, tilt_deg=30.0, azimuth_deg=0.0, latitude=47.24, longitude=9.6, start=_NOW
    )
    assert wm2 == [500.0, 500.0, 500.0]
    assert temps == [10.0, 11.0, 12.0]
    assert len(calls) == 1


def test_open_meteo_pv_vector_uses_temperature_model(monkeypatch, _clear_forecast_caches):
    from data import pv_forecast

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fake_fetch([]))
    monkeypatch.setattr(of, "planning_now", lambda: _NOW)
    vector = pv_forecast._open_meteo_pv_vector(
        lat=47.24, lon=9.6, tilt=30.0, azimuth=0.0, kwp=10.0, dc_loss_fraction=0.1,
        target_hours=[_NOW, _NOW + timedelta(hours=1)], shading=None,
    )
    # Slot 10:00 takes GTI stamped 11:00 and the temperature stamped 10:00.
    assert vector[0] == pytest.approx(round(5.0 * pv_temperature_factor(10.0) * 0.9, 3))
    assert vector[1] == pytest.approx(round(5.0 * pv_temperature_factor(11.0) * 0.9, 3))


def test_replay_serves_recorded_temperature(monkeypatch, _clear_forecast_caches):
    recorded = {
        "30|0|": {
            "hours": {"2026-11-21T10:00": 400.0, "2026-11-21T11:00": 500.0},
            "temperature_c": {"2026-11-21T10:00": 3.0, "2026-11-21T11:00": 4.0},
            "reads": [{"start": "2026-11-21T10:00", "horizon": 2, "ok": True}],
        }
    }
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", lambda *a, **k: pytest.fail("fetch"))
    with of.replay_tilted_irradiance(recorded):
        wm2, temps = of.get_hourly_tilted_pv_forecast_inputs(
            horizon=2, tilt_deg=30.0, azimuth_deg=0.0, latitude=47.24, longitude=9.6, start=_NOW
        )
    assert wm2 == [400.0, 500.0]
    assert temps == [3.0, 4.0]


def test_replay_of_recording_without_temperature_fails_loud(monkeypatch, _clear_forecast_caches):
    recorded = {
        "30|0|": {
            "hours": {"2026-11-21T10:00": 400.0},
            "reads": [{"start": "2026-11-21T10:00", "horizon": 1, "ok": True}],
        }
    }
    with of.replay_tilted_irradiance(recorded):
        with pytest.raises(of.RecordedIrradianceMissing, match="Lufttemperatur"):
            of.get_hourly_tilted_pv_forecast_inputs(
                horizon=1, tilt_deg=30.0, azimuth_deg=0.0, latitude=47.24, longitude=9.6,
                start=_NOW,
            )


def test_capture_records_temperature_with_pv_read(monkeypatch, _clear_forecast_caches):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fake_fetch([]))
    bucket = of.open_forecast_capture()
    try:
        of.get_hourly_tilted_pv_forecast_inputs(
            horizon=2, tilt_deg=30.0, azimuth_deg=0.0, latitude=47.24, longitude=9.6, start=_NOW
        )
    finally:
        captured = of.close_forecast_capture()
    surface = (captured or bucket)[of.CAPTURE_TILTED_KEY]["30|0|"]
    assert surface["temperature_c"] == {"2026-11-21T10:00": 10.0, "2026-11-21T11:00": 11.0}
