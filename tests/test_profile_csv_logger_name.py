"""Moving the CSV normalization to profile_csv_normalize must keep the logger name.

Log records of the unit and sign normalization were logged by
``house_config.consumption_csv`` before the module split (wave 2 review).
"""

from __future__ import annotations

import logging

import pandas as pd

from house_config import consumption_csv


def test_normalization_logs_keep_the_consumption_csv_logger(caplog):
    index = pd.date_range("2026-01-01", periods=48, freq="h")
    watts = pd.Series([-1500.0] * 48, index=index)

    with caplog.at_level(logging.INFO):
        consumption_csv.normalize_hourly_power_kw(
            watts, min_hours=24, source="probe.csv", timezone_name="Europe/Vienna"
        )

    names = {r.name for r in caplog.records if "probe.csv" in r.getMessage()}
    assert names == {"house_config.consumption_csv"}
