"""Replay serves the recorded tilted irradiance and never fetches it live.

Found 2026-11-29 in REG-O-reserve-floor-peak: the recorder stored only the outdoor
temperature, so a replay called Open-Meteo for the collector / window irradiance and the
result depended on the run date (or the network).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import pytest

import config
from data import outdoor_forecast as of
from data.open_meteo_solar_archive import irradiance_wm2_to_thermal_kwh
from optimizer import thermal_live_gains as tlg
from optimizer import thermal_live_store as tls
from runtime_store import cycle_recorder
from tests.config_fixtures import minimal_config_payload, write_minimal_config_tree

_NOW = datetime(2026, 11, 21, 10, 0, 0)
_PROFILE = {"latitude": 47.4, "longitude": 9.7}
_THERMAL = {
    "solar_thermal_area_m2": 10.3,
    "solar_thermal_tilt_deg": 18.0,
    "solar_thermal_azimuth_deg": 28.0,
}


@pytest.fixture(autouse=True)
def _clear_caches():
    of._CACHE.clear()
    of._TILTED_CACHE.clear()
    yield
    of._CACHE.clear()
    of._TILTED_CACHE.clear()


def _fetch_forbidden(*_a, **_k):
    raise AssertionError("replay must not fetch Open-Meteo")


def _surface(hours: dict, *reads: tuple[str, int, bool]) -> dict:
    """One recorded surface: its hours and the reads (start, horizon, ok) in call order."""
    return {
        "hours": dict(hours),
        "reads": [{"start": s, "horizon": h, "ok": ok} for s, h, ok in reads],
    }


def _fake_fetch(calls: list):
    def _fetch(lat, lon, *, forecast_days, hourly_vars, extra_params=None, payload_transform=None):
        calls.append(extra_params)
        day0 = _NOW.replace(hour=0)
        return {
            var: [(day0 + timedelta(hours=h), float(100 * (h % 24))) for h in range(72)]
            for var in hourly_vars
        }

    return _fetch


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_OFFLINE", "1")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    config_path, scenarios_path = write_minimal_config_tree(
        tmp_path, config_payload=minimal_config_payload()
    )
    local_path = tmp_path / "local_settings.json"
    local_path.write_text(
        json.dumps({"silent_mode": False, "recorder_retention_days": 36500}), encoding="utf-8"
    )
    monkeypatch.setenv("EARNIE_CONFIG_PATH", config_path)
    monkeypatch.setenv("EARNIE_BACKTESTING_SCENARIOS_PATH", scenarios_path)
    monkeypatch.setenv("EARNIE_LOCAL_SETTINGS_PATH", str(local_path))
    config.reinit_config()
    cycle_recorder.reset_for_tests()


def _matrix() -> list[dict]:
    return [
        {
            "slot_datetime": _NOW + timedelta(minutes=15 * i),
            "hour": _NOW.hour,
            "expected_p_pv": 1.0,
            "expected_p_act": 0.5,
            "k_act": 12.0,
            "price_buy": 10.0,
        }
        for i in range(4)
    ]


def _window() -> dict:
    return {
        "start": _NOW.isoformat(),
        "end": (_NOW + timedelta(hours=24)).isoformat(),
        "sunset_1": _NOW.replace(hour=16).isoformat(),
        "sunset_2": (_NOW + timedelta(days=1)).replace(hour=16).isoformat(),
        "sunrise_anchor": (_NOW + timedelta(days=1)).replace(hour=7).isoformat(),
        "slot_datetimes": [],
        "timezone_name": "Europe/Vienna",
        "latitude": 47.4,
        "longitude": 9.7,
        "horizon_hours": 24,
    }


def _record_cycle(tmp_path, monkeypatch, read) -> dict:
    _cfg(tmp_path, monkeypatch)
    stamp = datetime.now().replace(microsecond=0)
    token = cycle_recorder.begin_cycle(
        optimization_matrix=_matrix(), planning_window=_window(), soc_percent=50.0,
        timestamp=stamp,
    )
    read()
    cycle_recorder.finish_cycle(token, mode=2, target_power_kw=0.0, battery_plan_kw=0.0)
    return cycle_recorder.read_segment_cycles(
        cycle_recorder.segment_path_for_day(stamp.date())
    )[0]["start_state"]


def test_cycle_records_tilted_irradiance_per_surface(tmp_path, monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fake_fetch([]))

    def _read():
        of.get_hourly_tilted_irradiance_forecast_wm2(
            horizon=3, tilt_deg=18.0, azimuth_deg=28.0, latitude=47.4, longitude=9.7,
            start=_NOW,
        )

    start_state = _record_cycle(tmp_path, monkeypatch, _read)

    assert start_state["tilted_irradiance"] == {
        "18|28|": _surface(
            {
                "2026-11-21T10:00": 1000.0,
                "2026-11-21T11:00": 1100.0,
                "2026-11-21T12:00": 1200.0,
            },
            ("2026-11-21T10:00", 3, True),
        )
    }


def test_cycle_without_irradiance_read_records_empty_map(tmp_path, monkeypatch):
    start_state = _record_cycle(tmp_path, monkeypatch, lambda: None)

    assert start_state["tilted_irradiance"] == {}


def test_replay_serves_recorded_irradiance_without_fetch(monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    recorded = {
        "18|28|": _surface(
            {"2026-11-21T10:00": 0.0, "2026-11-21T11:00": 400.0, "2026-11-21T12:00": 800.0},
            ("2026-11-21T10:00", 3, True),
        )
    }

    with of.replay_tilted_irradiance(recorded):
        solar, source = tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW)

    assert source == tls.SOLAR_SOURCE_FORECAST
    assert solar == [
        round(irradiance_wm2_to_thermal_kwh(v, 10.3), 6) for v in (0.0, 400.0, 800.0)
    ]


def test_replay_of_recording_without_this_surface_fails_loud(monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    monkeypatch.setattr(tls, "_archive_year_collector_solar_kw", _fetch_forbidden)

    with of.replay_tilted_irradiance({}):
        with pytest.raises(of.RecordedIrradianceMissing, match="18\\|28\\|"):
            tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW)


def test_replay_of_short_recording_names_the_missing_hour(monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    recorded = {"18|28|": _surface({"2026-11-21T10:00": 0.0}, ("2026-11-21T10:00", 2, True))}

    with of.replay_tilted_irradiance(recorded):
        with pytest.raises(of.RecordedIrradianceMissing, match="2026-11-21T11:00"):
            of.get_hourly_tilted_irradiance_forecast_wm2(
                horizon=2, tilt_deg=18.0, azimuth_deg=28.0, latitude=47.4, longitude=9.7,
                start=_NOW,
            )


def test_replay_of_old_recording_takes_archive_without_fetch_or_warning(monkeypatch, caplog):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    monkeypatch.setattr(
        tls, "_archive_year_collector_solar_kw", lambda *_a, **_k: [0.1, 0.2, 0.3]
    )

    with caplog.at_level(logging.INFO, logger=tls.logger.name):
        with of.replay_tilted_irradiance(None):
            solar, source = tls.resolve_live_collector_solar_kw(
                _THERMAL, _PROFILE, 3, start=_NOW
            )

    assert (solar, source) == ([0.1, 0.2, 0.3], tls.SOLAR_SOURCE_ARCHIVE_FALLBACK)
    assert "fehlgeschlagen" not in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_window_gains_of_old_recording_take_archive_without_fetch(monkeypatch, caplog):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    monkeypatch.setattr(tlg, "_archive_window_wm2", lambda *_a, **_k: [5.0, 6.0])

    with caplog.at_level(logging.INFO):
        with of.replay_tilted_irradiance(None):
            values, source = tlg._window_wm2_forecast(_PROFILE, "s", _NOW, 2)

    assert (values, source) == ([5.0, 6.0], tlg.SOLAR_SOURCE_ARCHIVE_FALLBACK)
    assert "fehlgeschlagen" not in caplog.text


def test_window_gains_of_recording_without_surface_fail_loud(monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    monkeypatch.setattr(tlg, "_archive_window_wm2", _fetch_forbidden)

    with of.replay_tilted_irradiance({}):
        with pytest.raises(of.RecordedIrradianceMissing):
            tlg._window_wm2_forecast(_PROFILE, "s", _NOW, 2)


def test_mapping_error_names_the_irradiance_series(monkeypatch):
    def _one_hour(lat, lon, *, forecast_days, hourly_vars, extra_params=None, payload_transform=None):
        return {var: [(_NOW, 100.0)] for var in hourly_vars}

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _one_hour)

    with pytest.raises(ValueError, match="keine Einstrahlung .*global_tilted_irradiance"):
        of.get_hourly_tilted_irradiance_forecast_wm2(
            horizon=2, tilt_deg=18.0, azimuth_deg=28.0, latitude=47.4, longitude=9.7,
            start=_NOW,
        )


def test_cycle_whose_live_read_failed_replays_the_archive_path(tmp_path, monkeypatch):
    """Bug (review 2026-11-30): Open-Meteo was down in the cycle, the collector took the
    archive and the recorder stored nothing for the surface; the replay then failed loud
    instead of taking the archive path like the cycle."""

    def _down(*_a, **_k):
        raise OSError("Open-Meteo nicht erreichbar")

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _down)
    monkeypatch.setattr(
        tls, "_archive_year_collector_solar_kw", lambda *_a, **_k: [0.1, 0.2, 0.3]
    )
    live: dict = {}

    def _read():
        live["result"] = tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW)

    start_state = _record_cycle(tmp_path, monkeypatch, _read)
    assert live["result"] == ([0.1, 0.2, 0.3], tls.SOLAR_SOURCE_ARCHIVE_FALLBACK)

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    with of.replay_tilted_irradiance(start_state["tilted_irradiance"]):
        replayed = tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW)

    assert replayed == live["result"]


def test_replay_of_a_read_the_cycle_did_not_make_fails_loud(monkeypatch):
    """The recording holds the hours, but no read over this start / horizon: the replay
    diverged from the cycle and must not serve hours another read left behind."""
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    recorded = {
        "18|28|": _surface(
            {"2026-11-21T10:00": 0.0, "2026-11-21T11:00": 400.0, "2026-11-21T12:00": 800.0},
            ("2026-11-21T10:00", 3, True),
        )
    }

    with of.replay_tilted_irradiance(recorded):
        with pytest.raises(of.RecordedIrradianceMissing, match="kein Abruf über 2 h"):
            of.get_hourly_tilted_irradiance_forecast_wm2(
                horizon=2, tilt_deg=18.0, azimuth_deg=28.0, latitude=47.4, longitude=9.7,
                start=_NOW,
            )


def test_failed_then_successful_read_of_one_surface_replay_in_call_order(
    tmp_path, monkeypatch
):
    """Backlog (review 2026-11-30): the capture was per surface. Read A failed (archive
    path), read B of the same surface succeeded and stored its hours; the replay of A then
    served B's forecast values where the cycle had used the archive."""
    calls = {"n": 0}
    fetch_ok = _fake_fetch([])

    def _down_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("Open-Meteo nicht erreichbar")
        return fetch_ok(*args, **kwargs)

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _down_once)
    monkeypatch.setattr(
        tls, "_archive_year_collector_solar_kw", lambda *_a, **_k: [0.1, 0.2, 0.3]
    )
    live: list = []

    def _read():
        live.append(tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW))
        live.append(tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW))

    start_state = _record_cycle(tmp_path, monkeypatch, _read)
    assert live[0][1] == tls.SOLAR_SOURCE_ARCHIVE_FALLBACK
    assert live[1][1] == tls.SOLAR_SOURCE_FORECAST

    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    with of.replay_tilted_irradiance(start_state["tilted_irradiance"]):
        replayed = [
            tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW),
            tls.resolve_live_collector_solar_kw(_THERMAL, _PROFILE, 3, start=_NOW),
        ]

    assert replayed == live


def test_replay_reading_more_often_reuses_only_a_uniform_outcome(monkeypatch):
    monkeypatch.setattr(of, "_fetch_open_meteo_hourly_vars", _fetch_forbidden)
    hours = {"2026-11-21T10:00": 0.0, "2026-11-21T11:00": 400.0}
    uniform = {"18|28|": _surface(hours, ("2026-11-21T10:00", 2, True))}
    mixed = {
        "18|28|": _surface(hours, ("2026-11-21T10:00", 2, False), ("2026-11-21T10:00", 2, True))
    }

    def _read():
        return of.get_hourly_tilted_irradiance_forecast_wm2(
            horizon=2, tilt_deg=18.0, azimuth_deg=28.0, latitude=47.4, longitude=9.7,
            start=_NOW,
        )

    with of.replay_tilted_irradiance(uniform):
        assert _read() == _read() == [0.0, 400.0]
    with of.replay_tilted_irradiance(mixed):
        with pytest.raises(of.IrradianceFetchFailedWhenRecorded):
            _read()
        assert _read() == [0.0, 400.0]
        with pytest.raises(of.RecordedIrradianceMissing, match="öfter als der Zyklus"):
            _read()
