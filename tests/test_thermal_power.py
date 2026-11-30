"""Tests für indicator-basierte Heizleistung (SwimSpa Fall B)."""
from __future__ import annotations

import pandas as pd
import pytest

from data.thermal_power import derive_heating_power_kw, resolve_live_heating_power_kw


def _series(values: list[float]) -> pd.Series:
    index = pd.date_range("2025-06-01", periods=len(values), freq="h")
    return pd.Series(values, index=index)


def test_derive_heating_uses_indicator_and_subtracts_filter():
    total = _series([0.2, 2.5, 3.0])
    heating = _series([0.0, 1.0, 1.0])
    filt = _series([0.0, 1.0, 0.0])
    derived, method = derive_heating_power_kw(
        total,
        heating_active=heating,
        filter_active=filt,
        filter_nominal_kw=0.18,
        heating_threshold_kw=2.0,
    )
    assert method == "indicator"
    assert derived.iloc[0] == 0.0
    assert derived.iloc[1] == pytest.approx(2.32)
    assert derived.iloc[2] == pytest.approx(3.0)


def test_derive_heating_threshold_fallback_without_indicator():
    total = _series([0.5, 2.8, 1.0])
    derived, method = derive_heating_power_kw(
        total,
        heating_active=None,
        filter_active=None,
        filter_nominal_kw=0.18,
        heating_threshold_kw=2.0,
    )
    assert method == "threshold"
    assert derived.tolist() == [0.0, 2.8, 0.0]


def test_resolve_live_heating_power_kw():
    assert resolve_live_heating_power_kw(total_kw=2.98, filter_kw=0.18, heating_active=False) == 0.0
    assert resolve_live_heating_power_kw(total_kw=2.98, filter_kw=0.18, heating_active=True) == 2.8
    assert resolve_live_heating_power_kw(total_kw=2.98, filter_kw=0.18, heating_active=None) is None


def test_short_heating_run_counts_and_filter_counts_by_its_on_share():
    """Review 2026-11-28 data 13 (decision 2026-11-30): an hour whose heating indicator was on
    for a quarter (hourly mean 0.25) dropped all its heating energy, which biased the
    calibration; the filter counted fully or not at all at 0.5."""
    import pandas as pd

    from data.thermal_power import derive_heating_power_kw

    index = pd.date_range("2026-01-01 00:00", periods=3, freq="h")
    total = pd.Series([1.0, 1.0, 0.18], index=index)
    heating_on = pd.Series([0.25, 1.0, 0.0], index=index)
    filter_on = pd.Series([0.5, 0.25, 1.0], index=index)

    heating, method = derive_heating_power_kw(
        total,
        heating_active=heating_on,
        filter_active=filter_on,
        filter_nominal_kw=0.18,
        heating_threshold_kw=2.0,
    )

    assert method == "indicator"
    assert list(heating.round(4)) == [round(1.0 - 0.09, 4), round(1.0 - 0.045, 4), 0.0]
