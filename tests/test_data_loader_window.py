"""Coverage for data.data_loader simulation-window helpers."""
from __future__ import annotations

import pandas as pd
import pytest

from data import data_loader as dl


def test_last_complete_month_end_on_month_end():
    assert dl.last_complete_month_end(pd.Timestamp("2024-06-30")) == pd.Timestamp(
        "2024-06-30"
    )


def test_last_complete_month_end_mid_month():
    assert dl.last_complete_month_end(pd.Timestamp("2024-06-15")) == pd.Timestamp(
        "2024-05-31"
    )


@pytest.mark.parametrize(
    ("data_max", "expected"),
    [
        ("2026-03-01", "2026-02-28"),
        ("2026-03-01 13:45", "2026-02-28"),
        ("2024-03-01", "2024-02-29"),
        ("2026-01-01", "2025-12-31"),
    ],
)
def test_last_complete_month_end_on_first_of_month(data_max, expected):
    """Regression (review 2026-11-28 data 2): ``- MonthBegin(1)`` on the 1st rolled
    back a whole month (2026-03-01 -> 2026-01-31)."""
    assert dl.last_complete_month_end(pd.Timestamp(data_max)) == pd.Timestamp(expected)


def test_wall_clock_window_on_first_of_month_ends_last_month():
    from data.cons_data_season_mirror import wall_clock_simulation_window

    start, end = wall_clock_simulation_window(now=pd.Timestamp("2026-03-01 08:00"))
    assert (start, end) == (pd.Timestamp("2025-03-01"), pd.Timestamp("2026-02-28"))


def test_resolve_simulation_window_invalid_when_start_after_end(monkeypatch):
    monkeypatch.setattr(
        "data.cons_data_season_mirror.is_season_mirror_enabled",
        lambda: False,
    )
    monkeypatch.setattr(
        "data.profile_manager.get_cons_data_date_bounds",
        lambda: (pd.Timestamp("2024-06-15").date(), pd.Timestamp("2024-06-20").date()),
    )
    with pytest.raises(ValueError, match="keinen vollständigen Kalendermonat"):
        dl.resolve_simulation_window()
