"""Tests for cons_data season-mirror onto wall-clock months."""
from __future__ import annotations

import pandas as pd
import pytest

from data.cons_data_season_mirror import (
    season_mirror_cons_dataframe,
    wall_clock_simulation_window,
)


def _hourly_month(year: int, month: int, value: float) -> pd.DataFrame:
    start = pd.Timestamp(year, month, 1)
    end = start + pd.offsets.MonthEnd(0)
    idx = pd.date_range(start, end + pd.Timedelta(hours=23), freq="h")
    return pd.DataFrame(
        {"total_kw": value, "baseload_kw": value, "pv_kw": 0.0},
        index=idx,
    )


def test_wall_clock_simulation_window_last_complete_month():
    start, end = wall_clock_simulation_window(now=pd.Timestamp("2026-07-24"))
    assert end == pd.Timestamp("2026-06-30")
    assert start == pd.Timestamp("2025-07-01")


def test_season_mirror_maps_calendar_month_to_target_year():
    source = pd.concat(
        [
            _hourly_month(2024, 6, 1.0),
            _hourly_month(2024, 7, 2.0),
        ]
    )
    mirrored = season_mirror_cons_dataframe(
        source,
        target_start=pd.Timestamp("2026-06-01"),
        target_end=pd.Timestamp("2026-06-30"),
    )
    assert mirrored.index.min() == pd.Timestamp("2026-06-01")
    assert mirrored.index.max() == pd.Timestamp("2026-06-30 23:00:00")
    assert float(mirrored["total_kw"].iloc[0]) == 1.0
    assert len(mirrored) == 30 * 24


def test_season_mirror_prefers_most_recent_source_year():
    source = pd.concat(
        [
            _hourly_month(2023, 6, 3.0),
            _hourly_month(2024, 6, 4.0),
        ]
    )
    mirrored = season_mirror_cons_dataframe(
        source,
        target_start=pd.Timestamp("2026-06-01"),
        target_end=pd.Timestamp("2026-06-01"),
    )
    assert float(mirrored["total_kw"].iloc[0]) == 4.0


def test_season_mirror_skips_incomplete_newer_source_year():
    """Partial newest July must not win over a complete older July."""
    partial_2026 = _hourly_month(2026, 7, 9.0).loc[: pd.Timestamp("2026-07-23 23:00:00")]
    source = pd.concat(
        [
            _hourly_month(2025, 7, 5.0),
            partial_2026,
        ]
    )
    mirrored = season_mirror_cons_dataframe(
        source,
        target_start=pd.Timestamp("2025-07-01"),
        target_end=pd.Timestamp("2025-07-31"),
    )
    assert float(mirrored["total_kw"].iloc[0]) == 5.0
    assert float(mirrored.loc[pd.Timestamp("2025-07-31 12:00:00"), "total_kw"]) == 5.0
    assert len(mirrored) == 31 * 24


def test_season_mirror_missing_month_raises():
    source = _hourly_month(2024, 1, 1.0)
    with pytest.raises(ValueError, match="Kalendermonat 06"):
        season_mirror_cons_dataframe(
            source,
            target_start=pd.Timestamp("2026-06-01"),
            target_end=pd.Timestamp("2026-06-30"),
        )


def test_season_mirror_accepts_the_spring_dst_gap_of_the_source_year():
    """Source March without 02:00 on its DST day (2025-03-30) is complete, not an older year."""
    march_2025 = _hourly_month(2025, 3, 5.0).drop(pd.Timestamp("2025-03-30 02:00:00"))
    march_2025.loc[pd.Timestamp("2025-03-30 01:00:00"), "total_kw"] = 7.0
    source = pd.concat([_hourly_month(2024, 3, 1.0), march_2025])
    mirrored = season_mirror_cons_dataframe(
        source,
        target_start=pd.Timestamp("2026-03-01"),
        target_end=pd.Timestamp("2026-03-31"),
        timezone="Europe/Vienna",
    )
    assert len(mirrored) == 31 * 24
    assert float(mirrored.loc[pd.Timestamp("2026-03-15 12:00:00"), "total_kw"]) == 5.0
    # The target hour that maps onto the source gap takes the hour before it.
    assert float(mirrored.loc[pd.Timestamp("2026-03-30 02:00:00"), "total_kw"]) == 7.0


def test_season_mirror_still_rejects_a_missing_hour_outside_the_dst_gap():
    march_2025 = _hourly_month(2025, 3, 5.0).drop(pd.Timestamp("2025-03-29 02:00:00"))
    with pytest.raises(ValueError, match="kein Quelljahr deckt Kalendermonat 03"):
        season_mirror_cons_dataframe(
            march_2025,
            target_start=pd.Timestamp("2026-03-01"),
            target_end=pd.Timestamp("2026-03-31"),
            timezone="Europe/Vienna",
        )
