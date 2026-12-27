"""Regression: a day at full heat pump power must not fail on the 3-decimal rounding of its kWh."""
from __future__ import annotations

import pytest

from data.heating_need_pwm import thermal_daily_pwm_hourly_profile

NOMINAL_KW = 1.188571  # [kW]
DAY_KWH = 28.526  # [kWh]


def test_full_power_day_rounded_up_to_three_decimals_runs_all_day() -> None:
    profile = thermal_daily_pwm_hourly_profile([DAY_KWH], nominal_power_kw=NOMINAL_KW, hours_per_year=24)

    assert profile == [pytest.approx(NOMINAL_KW)] * 24
    assert sum(profile) == pytest.approx(DAY_KWH, abs=0.0005)


def test_day_beyond_the_rounding_step_still_fails() -> None:
    with pytest.raises(ValueError, match="24 h"):
        thermal_daily_pwm_hourly_profile([DAY_KWH + 0.001], nominal_power_kw=NOMINAL_KW, hours_per_year=24)
