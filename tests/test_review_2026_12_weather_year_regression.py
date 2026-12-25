"""Regression (review December 2026): the weather reference year changes on 8 January.

Until then the last days of the old year are provisional values, and the file of a full year is
kept for good.
"""
from __future__ import annotations

from datetime import date, datetime

import pytest

import data.open_meteo_solar_archive as archive
from data import modeled_climate
from house_config import ev_profile
from opendata.open_meteo import ARCHIVE_SETTLE_DAYS
from runtime_store.planning_clock import planning_freeze


def _date_class(today: date):
    class _Date(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)

    return _Date


def _reference_year_at(today: date) -> int:
    with planning_freeze(datetime(today.year, today.month, today.day, 12)):
        return archive.last_full_archive_year()


@pytest.fixture(autouse=True)
def _no_pinned_year(monkeypatch):
    monkeypatch.delenv("EARNIE_CLIMATE_REFERENCE_YEAR", raising=False)
    monkeypatch.delenv("EARNIE_OPEN_METEO_AS_OF", raising=False)


@pytest.mark.parametrize("today,year", [
    (date(2026, 12, 31), 2025),
    (date(2027, 1, 1), 2025),
    (date(2027, 1, 7), 2025),
    (date(2027, 1, 8), 2026),
])
def test_reference_year_changes_on_8_january(monkeypatch, today, year):
    assert _reference_year_at(today) == year
    assert archive.last_full_archive_year(reference=today) == year
    monkeypatch.setattr(ev_profile, "date", _date_class(today))
    assert ev_profile._reference_year_start() == date(year, 1, 1)


@pytest.mark.parametrize("today,year", [(date(2027, 1, 3), 2025), (date(2027, 1, 9), 2026)])
def test_hours_after_the_archive_end_use_the_same_year(today, year):
    with planning_freeze(datetime(today.year, today.month, today.day, 12)):
        assert modeled_climate._last_full_archive_year(date(2026, 12, 31)) == year
        assert modeled_climate._last_full_archive_year(date(2027, 1, 2)) == year


def test_explicitly_pinned_year_that_just_ended_is_kept(monkeypatch):
    monkeypatch.setenv("EARNIE_CLIMATE_REFERENCE_YEAR", "2026")
    assert _reference_year_at(date(2027, 1, 3)) == 2026


def test_provisional_full_year_is_fetched_again(monkeypatch, tmp_path):
    def path(today: date, end: date):
        monkeypatch.setattr(archive, "date", _date_class(today))
        return archive.open_meteo_cache_path(
            47.5, 9.5, "Europe/Vienna", date(2026, 1, 1), end, [], cache_dir=tmp_path
        )

    full = date(2026, 12, 31)
    early, settled = path(date(2027, 1, 3), full), path(date(2027, 1, 8), full)
    assert early != settled
    assert settled == path(date(2027, 6, 1), full)
    assert "provisional" not in settled.name
    assert "provisional" not in path(date(2026, 7, 2), date(2026, 7, 1)).name


def test_settle_days_match_the_weather_client():
    from runtime_store.env_vars import CLIMATE_YEAR_SETTLE_DAYS

    assert CLIMATE_YEAR_SETTLE_DAYS == ARCHIVE_SETTLE_DAYS
