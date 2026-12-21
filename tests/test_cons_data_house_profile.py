# tests/test_cons_data_house_profile.py
"""Tests für Hausprofil-basierte cons_data-Synthese."""
from __future__ import annotations

from datetime import date, datetime

from data.cons_data_house_profile import (
    build_synthetic_dataframe_from_house_profile,
    consumer_labels_for_ids,
    hourly_kw_by_consumer_for_timestamps,
    hourly_total_kw_for_timestamps,
    total_kw_at_datetime,
)
import pytest


def _sample_profile() -> dict:
    return {
        "id": "test_home",
        "annual_kwh": 5000.0,
        "baseload_kwh": 3000.0,
        "consumers": [
            {
                "id": "swimspa",
                "label": "Swimspa",
                "type": "generic",
                "nominal_power_kw": 2.0,
                "annual_kwh": 500.0,
                "schedule": {
                    "runs_per_week": 5,
                    "duration_h": 2.0,
                    "start_hour": 12,
                    "start_shift_h": 0.0,
                },
            },
        ],
    }


def test_hourly_kw_by_consumer_for_timestamps_includes_baseload_and_consumer():
    profile = _sample_profile()
    timestamps = ["2025-03-01 12:00:00"]
    by_consumer = hourly_kw_by_consumer_for_timestamps(profile, timestamps)
    assert "swimspa" in by_consumer
    assert "baseload" in by_consumer
    assert by_consumer["swimspa"][0] > 0.0
    assert by_consumer["baseload"][0] > 0.0


def test_total_kw_at_datetime_sums_baseload_and_consumer():
    profile = _sample_profile()
    value = total_kw_at_datetime(profile, datetime(2025, 3, 1, 12, 0, 0))
    assert value > float(profile["baseload_kwh"]) / 8760.0


def test_hourly_total_kw_for_timestamps_aligns_with_synthetic_df():
    profile = _sample_profile()
    timestamps = ["2025-03-01 00:00:00", "2025-03-01 12:00:00"]
    values = hourly_total_kw_for_timestamps(profile, timestamps)
    df = build_synthetic_dataframe_from_house_profile(
        profile,
        start=date(2025, 3, 1),
        end=date(2025, 3, 1),
        kwp=5.0,
        source="synthetic",
        pv_kw_at_datetime=lambda _slot: 0.0,
    )
    assert values[0] == pytest.approx(float(df.iloc[0]["total_kw"]), abs=0.01)
    assert values[1] == pytest.approx(float(df.iloc[12]["total_kw"]), abs=0.01)


def test_build_synthetic_dataframe_from_house_profile_has_consumer_columns():
    df = build_synthetic_dataframe_from_house_profile(
        _sample_profile(),
        start=date(2025, 3, 1),
        end=date(2025, 3, 2),
        kwp=5.0,
        source="synthetic",
        pv_kw_at_datetime=lambda _slot: 0.0,
    )
    assert "swimspa_kw" in df.columns
    assert float(df["swimspa_kw"].sum()) > 0.0
    assert float(df["baseload_kw"].sum()) > 0.0


def test_consumer_labels_for_ids_uses_profile_labels(monkeypatch):
    monkeypatch.setattr(
        "data.cons_data_house_profile.resolve_runtime_house_profile",
        lambda: _sample_profile(),
    )
    monkeypatch.setattr(
        "data.cons_data_house_profile.config.get_flexible_consumers",
        lambda: [],
    )
    labels = consumer_labels_for_ids(["swimspa"])
    assert labels["swimspa"] == "Swimspa"


def test_build_synthetic_without_consumers_scales_to_annual_kwh(monkeypatch):
    from scripts import generate_cons_data as gcd

    class _Climate:
        pv_systems = ()

        def pv_kw_at(self, _moment):
            return 0.0

    profile = {"id": "no_consumers", "annual_kwh": 3500.0, "consumers": []}
    monkeypatch.setattr(gcd, "require_runtime_house_profile", lambda: profile)
    monkeypatch.setattr(
        gcd.ModeledClimateContext, "from_scenario", lambda *_a, **_k: _Climate()
    )
    df = gcd.build_synthetic(date(2025, 1, 1), date(2025, 12, 31))
    assert df["total_kw"].sum() == pytest.approx(3500.0, rel=0.01)


def test_synthesis_reports_progress_in_whole_percent_steps():
    """The UI shows a progress bar: about one report per percent, ascending, ending at 1."""
    calls: list[tuple[float, datetime]] = []
    build_synthetic_dataframe_from_house_profile(
        _sample_profile(),
        start=date(2025, 1, 1),
        end=date(2025, 12, 31),
        kwp=5.0,
        source="synthetic",
        pv_kw_at_datetime=lambda _slot: 0.0,
        progress=lambda fraction, slot: calls.append((fraction, slot)),
    )
    fractions = [fraction for fraction, _slot in calls]
    assert fractions[0] == 0.0
    assert fractions[-1] == 1.0
    assert fractions == sorted(fractions)
    assert 100 <= len(calls) <= 102
    assert calls[0][1] == datetime(2025, 1, 1, 0, 0)
    assert {slot.month for _fraction, slot in calls} == set(range(1, 13))


def test_build_synthetic_without_live_house_profile_fails_loud(monkeypatch):
    """No house profile on the live scenario: a clear German error, no legacy config path.

    Regression: the demo crashed with ``float() argument must be ... not 'NoneType'`` because
    the legacy path read PV_TILT, which only a house profile provides.
    """
    from scripts import generate_cons_data as gcd

    monkeypatch.setattr("house_config.live_profile.get_live_scenario_refs", lambda: {})
    with pytest.raises(ValueError, match="Szenarienkonfigurator ein Hausprofil"):
        gcd.build_synthetic(date(2025, 1, 1), date(2025, 1, 2))


def test_build_synthetic_with_unknown_live_house_profile_fails_loud(monkeypatch):
    from scripts import generate_cons_data as gcd

    monkeypatch.setattr(
        "house_config.live_profile.get_live_scenario_refs",
        lambda: {"house_profile_id": "deleted_profile"},
    )
    monkeypatch.setattr(
        "house_config.live_profile.load_house_profiles", lambda: {"profiles": {}}
    )
    with pytest.raises(ValueError, match="'deleted_profile'.*nicht gefunden"):
        gcd.build_synthetic(date(2025, 1, 1), date(2025, 1, 2))
