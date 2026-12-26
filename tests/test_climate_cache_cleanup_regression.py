"""Regression (backlog 2026-12-25): climate files of the running year were never deleted.

The last archive day is part of the file name, so every day added a file of about 0.4 MB.
"""
from __future__ import annotations

from datetime import date

import pytest

from data import open_meteo_solar_archive as archive
from data.open_meteo_solar_archive import TiltedSurface
from data.solar_horizon import HorizonProfile

_TZ = "Europe/Vienna"
_ROOF = [TiltedSurface(18.0, 0.0)]
_WALL = [TiltedSurface(90.0, 0.0)]


@pytest.fixture
def fetch_year(monkeypatch, tmp_path):
    """Request the whole year 2026 as on the day after ``latest``."""
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    install_open_meteo_climate_mock(monkeypatch)

    def _fetch(latest: date, *, lat=47.5, surfaces=_ROOF, start=None, end=None, horizon=None):
        monkeypatch.setattr(archive, "archive_latest_complete_date", lambda: latest)
        archive.build_open_meteo_climate_bundle(
            start or date(2026, 1, 1),
            end or date(2026, 12, 31),
            lat=lat,
            lon=9.5,
            timezone=_TZ,
            surfaces=surfaces,
            cache_dir=tmp_path,
            horizon=horizon,
        )

    return _fetch, tmp_path


def _names(folder) -> set[str]:
    return {path.name for path in folder.iterdir()}


def test_only_the_newest_file_of_the_running_year_stays(fetch_year):
    fetch, folder = fetch_year
    for day in (1, 2, 3):
        fetch(date(2026, 3, day))
    assert _names(folder) == {"47.5000_9.5000_2026-01-01_2026-03-03_Europe-Vienna_18.0_0.0.json"}


def test_other_sites_surfaces_years_and_ranges_stay(fetch_year):
    fetch, folder = fetch_year
    fetch(date(2026, 3, 1), lat=48.5)
    fetch(date(2026, 3, 1), surfaces=_WALL)
    fetch(date(2026, 3, 1), start=date(2025, 1, 1), end=date(2025, 12, 31))
    fetch(date(2026, 3, 1), start=date(2026, 2, 1), end=date(2026, 2, 10))
    others = _names(folder)
    fetch(date(2026, 3, 1))
    fetch(date(2026, 3, 2))
    assert len(others) == 4
    assert _names(folder) == others | {
        "47.5000_9.5000_2026-01-01_2026-03-02_Europe-Vienna_18.0_0.0.json"
    }


def test_a_range_request_deletes_nothing(fetch_year):
    fetch, folder = fetch_year
    fetch(date(2026, 3, 1))
    fetch(date(2026, 3, 5), end=date(2026, 3, 4))
    assert len(_names(folder)) == 2


def test_files_with_a_horizon_are_cleaned_up_too(fetch_year, monkeypatch):
    fetch, folder = fetch_year
    monkeypatch.setattr(archive, "_fetch_raw_payloads", lambda *_a, **_k: {})
    monkeypatch.setattr(archive, "_bundle_from_raw", lambda *_a, **_k: object())
    horizon = HorizonProfile.__new__(HorizonProfile)
    monkeypatch.setattr(HorizonProfile, "token", lambda _self: "hz")
    fetch(date(2026, 3, 1), horizon=horizon)
    fetch(date(2026, 3, 2), horizon=horizon)
    assert _names(folder) == {
        "47.5000_9.5000_2026-01-01_2026-03-02_Europe-Vienna_18.0_0.0_hzraw.json"
    }


@pytest.mark.parametrize("cached_before", [False, True])
def test_the_file_of_a_pinned_run_stays(fetch_year, monkeypatch, cached_before):
    """EARNIE_OPEN_METEO_AS_OF promises a stable file, also when a normal run shares the cache."""
    fetch, folder = fetch_year
    if cached_before:
        fetch(date(2026, 3, 1))
    monkeypatch.setenv("EARNIE_OPEN_METEO_AS_OF", "2026-03-01")
    fetch(date(2026, 3, 1))
    monkeypatch.delenv("EARNIE_OPEN_METEO_AS_OF")
    for day in (2, 3):
        fetch(date(2026, 3, day))
    stem = "47.5000_9.5000_2026-01-01_2026-03-{}_Europe-Vienna_18.0_0.0.json"
    assert {n for n in _names(folder) if n.endswith(".json")} == {stem.format("01"), stem.format("03")}


def test_settled_year_replaces_its_provisional_file(tmp_path):
    stem = "47.5000_9.5000_2026-01-01_2026-12-31_Europe-Vienna_18.0_0.0"
    for name in (f"{stem}_provisional.json", f"{stem.replace('12-31', '12-30')}.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    final = tmp_path / f"{stem}.json"
    final.write_text("{}", encoding="utf-8")
    archive._remove_superseded_year_files(final)
    assert _names(tmp_path) == {final.name}


@pytest.mark.parametrize("with_horizon", [False, True])
def test_recording_a_regression_fixture_deletes_no_committed_file(
    monkeypatch, tmp_path, with_horizon
):
    """The fixture recorder wraps the save functions and keeps files of older days."""
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock
    from tests.regression.climate_fixture import RECORD_ENV, frozen_climate_fixture

    install_open_meteo_climate_mock(monkeypatch)
    monkeypatch.setenv(RECORD_ENV, "1")
    horizon = None
    if with_horizon:
        monkeypatch.setattr(archive, "_fetch_raw_payloads", lambda *_a, **_k: {})
        monkeypatch.setattr(archive, "_bundle_from_raw", lambda *_a, **_k: object())
        horizon = HorizonProfile.__new__(HorizonProfile)
        monkeypatch.setattr(HorizonProfile, "token", lambda _self: "hz")
    suffix = "_hzraw" if with_horizon else ""
    committed = f"47.5000_9.5000_2026-01-01_2026-10-01_Europe-Vienna_18.0_0.0{suffix}.json"
    (tmp_path / committed).write_text("{}", encoding="utf-8")
    with frozen_climate_fixture(tmp_path) as used:
        archive.build_open_meteo_climate_bundle(
            date(2026, 1, 1),
            date(2026, 12, 31),
            lat=47.5,
            lon=9.5,
            timezone=_TZ,
            surfaces=_ROOF,
            horizon=horizon,
        )
    assert len(used) == 1
    assert _names(tmp_path) == {committed, *(path.name for path in used)}
