"""Thermal live store: the measured outdoor temperature backs up a failed Open-Meteo fetch."""
from __future__ import annotations

import pytest

from optimizer import thermal_live_store as tls

_HOUSE = {"plant": {"ehal_bindings": {"sens_temperature_outside": "Merker-Aussen"}}}


@pytest.fixture
def open_meteo_down(monkeypatch):
    def _fail(**_kwargs):
        raise RuntimeError("Open-Meteo nicht erreichbar")

    monkeypatch.setattr("data.outdoor_forecast.get_hourly_outdoor_forecast_c", _fail)


def test_failed_forecast_uses_the_mapped_outdoor_sensor(open_meteo_down, monkeypatch):
    """The marker resolver is not stubbed: the house file must provide the binding."""
    reads: list[str] = []

    def _read(address: str):
        reads.append(address)
        return -3.5

    monkeypatch.setattr(
        "house_config.profiles_store.load_default_house_profiles_doc", lambda: _HOUSE
    )
    monkeypatch.setattr("integrations.ehal_live_ops.read_generic_value", _read)

    assert tls._live_ambient_forecast(4) == [-3.5] * 4
    assert reads == ["Merker-Aussen"]


def test_failed_forecast_without_sensor_fails_loud(open_meteo_down, monkeypatch):
    monkeypatch.setattr(
        "house_config.profiles_store.load_default_house_profiles_doc", lambda: None
    )
    with pytest.raises(ValueError, match="Außentemperatur fehlt"):
        tls._live_ambient_forecast(4)
