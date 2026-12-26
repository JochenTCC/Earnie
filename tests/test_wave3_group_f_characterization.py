"""Characterization tests for the wave-3 complexity splits of group F (``data/``).

They pin today's behaviour of branches the module tests leave uncovered
(internal doc complexity-gate-15 § 3.4): written and run green before the splits.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pytest
import requests

from data import cons_data_house_profile as chp
from data import consumer_targets as ct
from data import consumption_profiles as cp
from data import modeled_climate as mc
from data import pv_forecast as pf
from data.cons_data_season_mirror import season_mirror_cons_dataframe
from data.feed_in_prices import validate_fixed_monthly_feed_in_rates
from data.modeled_climate import TiltedSurface
from data.tared_slot_prices import pricing_reference
from house_config import tared_tariffs as eb

# ---------------------------------------------------------------------------
# cons_data_season_mirror.season_mirror_cons_dataframe
# ---------------------------------------------------------------------------


def _hourly(start: str, end: str, value: float = 1.0) -> pd.DataFrame:
    idx = pd.date_range(start, end, freq="h")
    return pd.DataFrame({"total_kw": [value] * len(idx)}, index=idx)


def test_season_mirror_empty_frame_raises():
    with pytest.raises(ValueError, match="cons_data ist leer"):
        season_mirror_cons_dataframe(
            pd.DataFrame(),
            target_start=pd.Timestamp("2026-01-01"),
            target_end=pd.Timestamp("2026-01-01"),
            timezone="Europe/Vienna",
        )


def test_season_mirror_start_after_end_raises():
    with pytest.raises(ValueError, match="target_start liegt nach target_end"):
        season_mirror_cons_dataframe(
            _hourly("2025-01-01", "2025-01-31 23:00"),
            target_start=pd.Timestamp("2026-01-02"),
            target_end=pd.Timestamp("2026-01-01"),
            timezone="Europe/Vienna",
        )


def test_season_mirror_needs_datetime_index():
    df = pd.DataFrame({"total_kw": [1.0, 2.0]})
    with pytest.raises(ValueError, match="DatetimeIndex"):
        season_mirror_cons_dataframe(
            df,
            target_start=pd.Timestamp("2026-01-01"),
            target_end=pd.Timestamp("2026-01-01"),
            timezone="Europe/Vienna",
        )


def test_season_mirror_duplicate_rows_keep_last_and_name_index():
    df = _hourly("2025-01-01", "2025-01-31 23:00")
    dup = pd.DataFrame({"total_kw": [9.0]}, index=[pd.Timestamp("2025-01-01 05:00")])
    df = pd.concat([df, dup])
    df.index.name = "ts"
    out = season_mirror_cons_dataframe(
        df,
        target_start=pd.Timestamp("2026-01-01"),
        target_end=pd.Timestamp("2026-01-01"),
        timezone="Europe/Vienna",
    )
    assert out.index.name == "ts"
    assert len(out) == 24
    assert out.loc[pd.Timestamp("2026-01-01 05:00"), "total_kw"] == 9.0
    assert out.loc[pd.Timestamp("2026-01-01 06:00"), "total_kw"] == 1.0


def test_season_mirror_leap_day_into_non_leap_source_raises():
    # Source 2023 lacks Feb 29, so no source year covers the target day: month error.
    df = _hourly("2023-02-01", "2023-02-28 23:00")
    with pytest.raises(ValueError, match="Kalendermonat 02"):
        season_mirror_cons_dataframe(
            df,
            target_start=pd.Timestamp("2028-02-28"),
            target_end=pd.Timestamp("2028-02-29"),
            timezone="Europe/Vienna",
        )


def test_season_mirror_leap_day_target_from_leap_source_maps():
    df = _hourly("2024-02-01", "2024-02-29 23:00", value=2.0)
    out = season_mirror_cons_dataframe(
        df,
        target_start=pd.Timestamp("2028-02-29"),
        target_end=pd.Timestamp("2028-02-29"),
        timezone="Europe/Vienna",
    )
    assert list(out.index) == list(pd.date_range("2028-02-29", periods=24, freq="h"))
    assert out.index.name == "timestamp"
    assert (out["total_kw"] == 2.0).all()


def test_season_mirror_leap_day_replace_failure_collects_missing(monkeypatch):
    # The source-year choice is forced to a non-leap year: Feb 29 cannot map.
    import data.cons_data_season_mirror as sm

    monkeypatch.setattr(sm, "_source_year_for_month", lambda *a, **k: 2023)
    df = _hourly("2023-02-01", "2023-02-28 23:00")
    with pytest.raises(ValueError) as err:
        season_mirror_cons_dataframe(
            df,
            target_start=pd.Timestamp("2028-02-29"),
            target_end=pd.Timestamp("2028-02-29"),
            timezone="Europe/Vienna",
        )
    assert str(err.value) == (
        "Season-Mirror: Quellstunden fehlen in cons_data (24 Lücken, z. B. "
        "2028-02-29 00:00, 2028-02-29 01:00, 2028-02-29 02:00, 2028-02-29 03:00, "
        "2028-02-29 04:00 (+19 weitere))."
    )


def test_season_mirror_few_missing_hours_message_without_more(monkeypatch):
    import data.cons_data_season_mirror as sm

    monkeypatch.setattr(sm, "_source_year_for_month", lambda *a, **k: 2025)
    df = _hourly("2025-01-01", "2025-01-01 20:00")
    with pytest.raises(ValueError) as err:
        season_mirror_cons_dataframe(
            df,
            target_start=pd.Timestamp("2026-01-01"),
            target_end=pd.Timestamp("2026-01-01"),
            timezone="Europe/Vienna",
        )
    assert str(err.value) == (
        "Season-Mirror: Quellstunden fehlen in cons_data (3 Lücken, z. B. "
        "2026-01-01 21:00, 2026-01-01 22:00, 2026-01-01 23:00)."
    )


# ---------------------------------------------------------------------------
# feed_in_prices.validate_fixed_monthly_feed_in_rates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (None, "monthly_rates muss ein nicht-leeres Array sein."),
        ([], "monthly_rates muss ein nicht-leeres Array sein."),
        ({"year": 1}, "monthly_rates muss ein nicht-leeres Array sein."),
        ([1], "monthly_rates[0] muss ein Objekt sein."),
        ([{"month": 1, "tariff_cent_kwh": 5}], "monthly_rates[0]: 'year' fehlt."),
        ([{"year": 2026, "tariff_cent_kwh": 5}], "monthly_rates[0]: 'month' fehlt."),
        ([{"year": 2026, "month": 1}], "monthly_rates[0]: 'tariff_cent_kwh' fehlt."),
        ([{"year": 2026, "month": 0, "tariff_cent_kwh": 5}], "monthly_rates[0]: month muss 1–12 sein."),
        ([{"year": 2026, "month": 13, "tariff_cent_kwh": 5}], "monthly_rates[0]: month muss 1–12 sein."),
        (
            [{"year": 2026, "month": 1, "tariff_cent_kwh": 5}, {"year": 2026, "month": 2, "tariff_cent_kwh": 0}],
            "monthly_rates[1]: tariff_cent_kwh muss > 0 sein.",
        ),
        (
            [{"year": 2026, "month": 3, "tariff_cent_kwh": 5}, {"year": "2026", "month": "3", "tariff_cent_kwh": 6}],
            "monthly_rates: doppelter Eintrag für 2026-03.",
        ),
    ],
)
def test_validate_monthly_rates_errors(raw, message):
    with pytest.raises(ValueError) as err:
        validate_fixed_monthly_feed_in_rates(raw)
    assert str(err.value) == message


def test_validate_monthly_rates_month_checked_before_tariff():
    with pytest.raises(ValueError, match="month muss"):
        validate_fixed_monthly_feed_in_rates([{"year": 2026, "month": 0, "tariff_cent_kwh": -1}])


def test_validate_monthly_rates_ok_converts_and_keeps_order():
    out = validate_fixed_monthly_feed_in_rates(
        [
            {"year": "2026", "month": "2", "tariff_cent_kwh": "7.5"},
            {"year": 2025, "month": 12, "tariff_cent_kwh": 8},
        ]
    )
    assert out == ((2026, 2, 7.5), (2025, 12, 8.0))
    assert isinstance(out[1][2], float)


# ---------------------------------------------------------------------------
# tared_slot_prices.pricing_reference
# ---------------------------------------------------------------------------


def test_pricing_reference_full_shape_and_user_fixed():
    ref = pricing_reference(
        tariffs_path="t.json",
        grid_fees_path="",
        import_tariff_id=f" {eb.USER_FIXED_ID} ",
        export_tariff_id=" exp ",
        timezone_name="Europe/Vienna",
        profile={"land": " AT ", "region": "", "netznutzung": {"a": 1}},
        user_fixed={eb.IMPORT: {"cent": "30", "vat_percent": 20}},
    )
    assert list(ref) == [
        "tariffs_path",
        "grid_fees_path",
        "import_tariff_id",
        "export_tariff_id",
        "timezone_name",
        "land",
        "region",
        "netznutzung",
        "user_fixed",
    ]
    assert ref["grid_fees_path"] is None
    assert ref["import_tariff_id"] == eb.USER_FIXED_ID
    assert ref["export_tariff_id"] == "exp"
    assert ref["land"] == "AT"
    assert ref["region"] is None
    assert ref["netznutzung"] == {"a": 1}
    assert ref["user_fixed"] == {eb.IMPORT: {"cent": 30.0, "vat_percent": 20.0}}


@pytest.mark.parametrize(
    "user_fixed",
    [None, {}, {eb.EXPORT: {}}, {eb.EXPORT: {"cent": 5}}, {eb.EXPORT: {"vat_percent": 5}}],
)
def test_pricing_reference_user_fixed_without_values_raises(user_fixed):
    with pytest.raises(ValueError) as err:
        pricing_reference(
            tariffs_path="t.json",
            grid_fees_path=None,
            import_tariff_id=None,
            export_tariff_id=eb.USER_FIXED_ID,
            timezone_name="UTC",
            profile=None,
            user_fixed=user_fixed,
        )
    assert str(err.value) == (
        f"Earnie-TarEd-Preisreferenz: Eigener Festpreis ({eb.EXPORT}) ohne cent/vat_percent."
    )


def test_pricing_reference_non_dict_profile():
    ref = pricing_reference(
        tariffs_path="t",
        grid_fees_path="g",
        import_tariff_id="imp",
        export_tariff_id=None,
        timezone_name="UTC",
        profile="x",  # type: ignore[arg-type]
    )
    assert ref["grid_fees_path"] == "g"
    assert ref["export_tariff_id"] is None
    assert ref["land"] is None and ref["region"] is None and ref["netznutzung"] is None
    assert ref["user_fixed"] == {}


# ---------------------------------------------------------------------------
# consumer_targets.resolve_consumer_daily_targets
# ---------------------------------------------------------------------------


@pytest.fixture
def target_stubs(monkeypatch):
    calls: list = []
    consumers = [{"id": "a"}, {"id": "b"}]
    monkeypatch.setattr(ct.config, "get_flexible_consumers", lambda optimizer_only=True: consumers)

    def single(c, day, matrix, cache):
        calls.append((c["id"], day, matrix is None))
        cache.setdefault("n", 0)
        cache["n"] += 1
        return f"{c['id']}@{day}"

    monkeypatch.setattr(ct, "_resolve_single_consumer_daily_target_kwh", single)
    monkeypatch.setattr(ct, "resolve_historical_consumer_daily_targets", lambda d: {"hist": d})
    monkeypatch.setattr(ct, "planning_now", lambda: datetime(2026, 3, 4, 8, 0))
    return calls


D1 = date(2026, 1, 2)
D2 = date(2026, 1, 3)


def test_targets_logged_totals_from_target_date(target_stubs):
    assert ct.resolve_consumer_daily_targets([{"date": D2}], D1, True) == {"hist": D1}


def test_targets_logged_totals_from_single_matrix_date(target_stubs):
    matrix = [{"date": D1}, {"date": D1}, {"x": 1}, {"date": None}]
    assert ct.resolve_consumer_daily_targets(matrix, None, True) == {"hist": D1}


def test_targets_logged_totals_two_dates_raise(target_stubs):
    with pytest.raises(ValueError, match="gültiges Datum"):
        ct.resolve_consumer_daily_targets([{"date": D1}, {"date": D2}], None, True)


def test_targets_logged_totals_no_matrix_no_date_raise(target_stubs):
    with pytest.raises(ValueError, match="gültiges Datum"):
        ct.resolve_consumer_daily_targets(None, None, True)


def test_targets_multi_day_matrix(target_stubs):
    out = ct.resolve_consumer_daily_targets([{"date": D2}, {"date": D1}], D1)
    assert out == {D1: {"a": f"a@{D1}", "b": f"b@{D1}"}, D2: {"a": f"a@{D2}", "b": f"b@{D2}"}}
    assert list(out) == [D1, D2]
    assert target_stubs == [("a", D1, False), ("b", D1, False), ("a", D2, False), ("b", D2, False)]


def test_targets_single_day_matrix(target_stubs):
    assert ct.resolve_consumer_daily_targets([{"date": D2}], D1) == {"a": f"a@{D2}", "b": f"b@{D2}"}


def test_targets_matrix_without_dates_uses_target_date_then_now(target_stubs):
    assert ct.resolve_consumer_daily_targets([{"x": 1}], D1) == {"a": f"a@{D1}", "b": f"b@{D1}"}
    today = date(2026, 3, 4)
    assert ct.resolve_consumer_daily_targets([{"x": 1}], None) == {"a": f"a@{today}", "b": f"b@{today}"}
    assert target_stubs[-1] == ("b", today, False)


def test_targets_no_matrix(target_stubs):
    today = date(2026, 3, 4)
    assert ct.resolve_consumer_daily_targets(None, None) == {"a": f"a@{today}", "b": f"b@{today}"}
    assert ct.resolve_consumer_daily_targets([], D1) == {"a": f"a@{D1}", "b": f"b@{D1}"}
    assert target_stubs[-1] == ("b", D1, True)


# ---------------------------------------------------------------------------
# consumption_profiles.modeled_consumer_kw_at_datetime (dispatch)
# ---------------------------------------------------------------------------


class _FakeClimate:
    def thermal_consumer_kw_at(self, consumer, slot_dt):
        return ("annual", consumer["id"], slot_dt)

    def thermal_rc_consumer_kw_at(self, consumer, slot_dt):
        return ("rc", consumer["id"], slot_dt)


@pytest.fixture
def dispatch_stubs(monkeypatch):
    monkeypatch.setattr(cp, "consumer_uses_profile_csv", lambda c: bool(c.get("csv")))
    monkeypatch.setattr(cp, "csv_kw_at_datetime", lambda path, dt: ("csv", path, dt))
    monkeypatch.setattr(
        cp, "ev_hourly_kw_for_day", lambda c, d: [float(d.day * 100 + h) for h in range(24)]
    )
    monkeypatch.setattr(
        cp, "_modeled_consumer_hourly_kw", lambda c, hours: [float(i) for i in range(c.get("n", hours))]
    )
    monkeypatch.setattr(cp, "_modeled_hour_index", lambda dt: dt.hour + 1000)
    monkeypatch.setattr(cp, "consumer_annual_kwh", lambda c: 8760.0 * 2)
    import house_config.generic_schedule as gs

    monkeypatch.setattr(
        gs, "generic_hourly_kw_for_day", lambda c, d: [float(d.month * 1000 + h) for h in range(24)]
    )


SLOT = datetime(2026, 5, 6, 7, 0)


def test_dispatch_csv_wins(dispatch_stubs):
    c = {"id": "x", "csv": True, "profile_csv": "p.csv", "type": "ev"}
    assert cp.modeled_consumer_kw_at_datetime(c, SLOT, climate=_FakeClimate()) == ("csv", "p.csv", SLOT)


def test_dispatch_climate_thermal(dispatch_stubs):
    clim = _FakeClimate()
    assert cp.modeled_consumer_kw_at_datetime({"id": "t", "type": "thermal_annual"}, SLOT, climate=clim) == (
        "annual",
        "t",
        SLOT,
    )
    assert cp.modeled_consumer_kw_at_datetime({"id": "r", "type": "thermal_rc"}, SLOT, climate=clim) == (
        "rc",
        "r",
        SLOT,
    )


def test_dispatch_ev_with_and_without_tz(dispatch_stubs):
    from datetime import timezone

    assert cp.modeled_consumer_kw_at_datetime({"type": "ev"}, SLOT) == 607.0
    aware = datetime(2026, 5, 6, 23, 0, tzinfo=timezone.utc)
    assert cp.modeled_consumer_kw_at_datetime({"type": "ev"}, aware, climate=_FakeClimate()) == 623.0


def test_dispatch_thermal_without_climate(dispatch_stubs):
    n = 2000
    assert cp.modeled_consumer_kw_at_datetime({"type": "thermal_annual", "n": n}, SLOT) == 1007.0
    assert cp.modeled_consumer_kw_at_datetime({"type": "thermal_rc", "n": n}, SLOT) == 1007.0
    assert cp.modeled_consumer_kw_at_datetime({"type": "thermal_rc", "n": 1005}, SLOT) == 0.0


def test_dispatch_generic(dispatch_stubs):
    from datetime import timezone

    assert cp.modeled_consumer_kw_at_datetime({"type": "generic", "schedule": [1]}, SLOT) == 5007.0
    aware = datetime(2026, 5, 6, 9, 0, tzinfo=timezone.utc)
    assert cp.modeled_consumer_kw_at_datetime({"type": "generic", "schedule": [1]}, aware) == 5009.0
    assert cp.modeled_consumer_kw_at_datetime({"type": "generic", "schedule": []}, SLOT) == 2.0


def test_dispatch_flat_fallback(dispatch_stubs):
    assert cp.modeled_consumer_kw_at_datetime({"type": "other"}, SLOT) == 2.0
    assert cp.modeled_consumer_kw_at_datetime({}, SLOT, climate=_FakeClimate()) == 2.0


# ---------------------------------------------------------------------------
# modeled_climate._surfaces_for_profile / _planning_systems_from_scenario
# ---------------------------------------------------------------------------


def test_surfaces_without_profile_copies_pv_surfaces():
    pv = [TiltedSurface(tilt_deg=30.0, azimuth_deg=0.0)]
    for profile in (None, {}):
        out = mc._surfaces_for_profile(profile, pv)
        assert out == pv and out is not pv


def test_surfaces_collectors_and_windows_dedup(monkeypatch):
    import optimizer.house_gains as hg

    def collector(thermal, profile):
        return TiltedSurface(tilt_deg=float(thermal["tilt"]), azimuth_deg=0.0)

    def windows(thermal):
        return [
            TiltedSurface(tilt_deg=90.0, azimuth_deg=0.0),
            TiltedSurface(tilt_deg=45.0, azimuth_deg=0.0004),
            TiltedSurface(tilt_deg=90.0, azimuth_deg=180.0),
        ]

    monkeypatch.setattr(mc, "collector_surface_from_thermal", collector)
    monkeypatch.setattr(hg, "window_surfaces_for_thermal", windows)
    pv = [TiltedSurface(tilt_deg=30.0, azimuth_deg=0.0)]
    profile = {
        "consumers": [
            {"type": "ev"},
            {"type": "thermal_annual", "thermal": {"solar_thermal_area_m2": 0, "tilt": 10}},
            {"type": "thermal_annual", "solar_thermal_area_m2": None, "tilt": 11},
            {"type": "thermal_annual", "thermal": {"solar_thermal_area_m2": 4, "tilt": 30.0004}},
            {"type": "thermal_annual", "thermal": {"solar_thermal_area_m2": 4, "tilt": 45}},
            {"type": "thermal_annual", "solar_thermal_area_m2": "2", "tilt": 60},
        ]
    }
    out = mc._surfaces_for_profile(profile, pv)
    assert [(s.tilt_deg, s.azimuth_deg) for s in out] == [
        (30.0, 0.0),
        (45.0, 0.0),
        (60.0, 0.0),
        (90.0, 0.0),
        (90.0, 180.0),
    ]


def test_planning_systems_from_list(monkeypatch):
    params = {
        "_planning_pv_systems": [
            {"id": " ", "label": "", "pv_tilt": "20", "pv_azimuth": 10, "pv_kwp": 5, "dc_loss_fraction": 0.1},
            {"pv_tilt": 30, "pv_azimuth": -90, "pv_kwp": "3.5", "dc_loss_fraction": "0.05"},
            {"id": "west", "label": " West ", "pv_tilt": 30, "pv_azimuth": 90, "pv_kwp": 2, "dc_loss_fraction": 0},
        ]
    }
    out = mc._planning_systems_from_scenario(params)
    assert [
        (s.id, s.label, s.surface.tilt_deg, s.surface.azimuth_deg, s.kwp, s.dc_loss_fraction)
        for s in out
    ] == [
        ("pv_0", "pv_0", 20.0, 10.0, 5.0, 0.1),
        ("pv_1", "pv_1", 30.0, -90.0, 3.5, 0.05),
        ("west", "West", 30.0, 90.0, 2.0, 0.0),
    ]


def test_planning_systems_non_dict_item_raises():
    with pytest.raises(ValueError) as err:
        mc._planning_systems_from_scenario({"_planning_pv_systems": [{"pv_tilt": 1, "pv_azimuth": 1, "pv_kwp": 1, "dc_loss_fraction": 0.1}, "x"]})
    assert str(err.value) == "PV-Anlage Nr. 2 in _planning_pv_systems ist kein Objekt ('x')."


def test_planning_systems_missing_field_raises():
    with pytest.raises(ValueError, match="Feld 'pv_kwp' fehlt"):
        mc._planning_systems_from_scenario({"_planning_pv_systems": [{"id": "a", "pv_tilt": 1, "pv_azimuth": 1}]})


def test_planning_systems_legacy_fallback(monkeypatch):
    seen: list = []

    def surface(profile, *, pv_tilt, pv_azimuth):
        seen.append((profile, pv_tilt, pv_azimuth))
        return TiltedSurface(tilt_deg=1.0, azimuth_deg=2.0)

    monkeypatch.setattr(mc, "pv_surface_from_profile", surface)
    out = mc._planning_systems_from_scenario(
        {"_planning_pv_systems": [], "_house_profile": "nope", "pv_kwp": "4", "dc_loss_fraction": 0.1, "pv_tilt": "25"}
    )
    assert [(s.id, s.label, s.kwp, s.surface.tilt_deg) for s in out] == [("pv", "PV", 4.0, 1.0)]
    prof = {"a": 1}
    out = mc._planning_systems_from_scenario(
        {"_planning_pv_systems": "x", "_house_profile": prof, "pv_kwp": None, "dc_loss_fraction": 0.1, "pv_azimuth": 7}
    )
    assert out == []
    assert seen == [(None, 25.0, None), (prof, None, 7.0)]


# ---------------------------------------------------------------------------
# cons_data_house_profile.build_synthetic_dataframe_from_house_profile
# ---------------------------------------------------------------------------


def _synth_profile() -> dict:
    return {"consumers": [{"id": "ev1", "type": "ev"}, {"type": "generic"}]}


@pytest.fixture
def synth_stubs(monkeypatch):
    monkeypatch.setattr(chp, "profile_baseload_kwh", lambda p: 8760.0 * 0.4)
    monkeypatch.setattr(
        chp,
        "modeled_consumer_kw_at_datetime",
        lambda c, dt, climate=None: 0.12345 * (dt.hour + 1) + (1.0 if c.get("type") == "ev" else 0.0),
    )


def test_synth_creates_climate_when_missing(monkeypatch, synth_stubs):
    from data.modeled_climate import ModeledClimateContext

    class Clim:
        def pv_kw_at(self, dt):
            return dt.hour * 0.5

    created: list = []

    def factory(profile, *, kwp):
        created.append(kwp)
        return Clim()

    monkeypatch.setattr(ModeledClimateContext, "for_house_profile", staticmethod(factory))
    monkeypatch.setattr(chp, "_cooling_column_id", lambda p: None)
    df = chp.build_synthetic_dataframe_from_house_profile(
        _synth_profile(), start=date(2026, 1, 1), end=date(2026, 1, 1), kwp=7.0, source="s"
    )
    assert created == [7.0]
    cols = list(df.columns)
    assert cols[:5] == ["total_kw", "baseload_kw", "pv_kw", "source", "ev1_kw"]
    assert len(cols) == 6
    assert df["pv_kw"].iloc[3] == 1.5
    assert len(df) == 24


def test_synth_invalid_period_raises(monkeypatch, synth_stubs):
    with pytest.raises(ValueError, match="Ungültiger Zeitraum"):
        chp.build_synthetic_dataframe_from_house_profile(
            _synth_profile(),
            start=date(2026, 1, 2),
            end=date(2025, 12, 30),
            kwp=1.0,
            source="s",
            pv_kw_at_datetime=lambda dt: 0.0,
        )


def test_synth_with_cooling_and_progress(monkeypatch, synth_stubs):
    import optimizer.house_cooling as hc

    monkeypatch.setattr(chp, "_cooling_column_id", lambda p: "heat_cooling")
    captured: dict = {}

    def cooling(profile, slots, climate=None):
        captured["n"] = len(slots)
        captured["climate"] = climate
        return [0.01 * i for i in range(len(slots))]

    monkeypatch.setattr(hc, "cooling_kw_for_slots", cooling)
    progress: list = []
    df = chp.build_synthetic_dataframe_from_house_profile(
        _synth_profile(),
        start=date(2026, 1, 1),
        end=date(2026, 1, 2),
        kwp=1.0,
        source="src",
        pv_kw_at_datetime=lambda dt: dt.hour * 0.25,
        progress=lambda frac, dt: progress.append((frac, dt)),
    )
    assert captured == {"n": 48, "climate": None}
    cols = list(df.columns)
    assert cols[:4] == ["total_kw", "baseload_kw", "pv_kw", "source"]
    assert cols[-1] == "heat_cooling_kw"
    assert df.index.name == "timestamp"
    assert df["heat_cooling_kw"].iloc[10] == round(0.01 * 10, 3)
    row = df.iloc[5]
    flex = [row[c] for c in cols[4:]]
    assert row["baseload_kw"] == 0.4
    assert row["pv_kw"] == 1.25
    assert row["source"] == "src"
    assert len(flex) == 3
    # total uses unrounded parts
    exp_total = round(0.4 + (0.12345 * 6 + 1.0) + 0.12345 * 6 + 0.05, 3)
    assert row["total_kw"] == exp_total
    assert progress[0] == (0.0, datetime(2026, 1, 1, 0))
    assert progress[-1] == (1.0, datetime(2026, 1, 2, 23))
    # 48 hours: a call whenever the whole percent changes, plus the final call
    assert len(progress) == len({h * 100 // 48 for h in range(48)}) + 1


# ---------------------------------------------------------------------------
# pv_forecast._check_and_fetch_api_data (shadow branches, generic error)
# ---------------------------------------------------------------------------


@pytest.fixture
def pv_state(tmp_path, monkeypatch):
    pf._LAST_API_CALL_BY_URL = {}
    pf._CACHED_HOURLY_WATTS_BY_URL = {}
    pf._DISK_CACHE_CHECKED_URLS = set()
    pf._RATE_LIMIT_RETRY_AT = None
    pf._LAST_FETCH_SOURCE = "api"
    monkeypatch.setattr(pf, "_disk_cache_path", lambda: str(tmp_path / pf.DISK_CACHE_FILENAME))
    monkeypatch.setattr(pf.config, "get_global_timeout", lambda: 10)
    yield


URL = "https://api.forecast.solar/estimate/51/10/35/0/6"


def _shadow(monkeypatch, payload):
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    monkeypatch.setattr("runtime_store.shadow.transport.is_shadow_mode", lambda: True)
    monkeypatch.setattr(
        "runtime_store.shadow.replay.replay_ext_payload", lambda key, *, max_age_s=None: payload
    )


@pytest.mark.parametrize("payload", [None, "x", {"result": {}}, {"result": {"watts": {}}}])
def test_shadow_miss_without_cache(monkeypatch, pv_state, payload):
    _shadow(monkeypatch, payload)
    monkeypatch.setattr(pf.requests, "get", lambda *a, **k: pytest.fail("no live call in shadow"))
    assert pf._check_and_fetch_api_data(URL, 6.0) is None
    assert pf._LAST_FETCH_SOURCE == "shadow_missing"
    assert URL not in pf._DISK_CACHE_CHECKED_URLS


def test_shadow_miss_with_memory_cache(monkeypatch, pv_state):
    _shadow(monkeypatch, None)
    cached = {"2026-07-15 10:00:00": 5}
    pf._CACHED_HOURLY_WATTS_BY_URL[URL] = cached
    pf._LAST_API_CALL_BY_URL[URL] = datetime.now()
    assert pf._check_and_fetch_api_data(URL, 6.0) == cached
    assert pf._LAST_FETCH_SOURCE == "cache"


def test_shadow_hit_stores_memory_cache(monkeypatch, pv_state):
    _shadow(monkeypatch, {"result": {"watts": {"k": 1}}})
    assert pf._check_and_fetch_api_data(URL, 6.0) == {"k": 1}
    assert pf._CACHED_HOURLY_WATTS_BY_URL[URL] == {"k": 1}
    assert pf._LAST_FETCH_SOURCE == "shadow_feed"


def test_prod_generic_exception_without_cache(monkeypatch, pv_state, capsys):
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    monkeypatch.setattr("runtime_store.shadow.transport.is_shadow_mode", lambda: False)
    records: list = []
    monkeypatch.setattr(pf, "_shadow_ext_record", lambda key, **kw: records.append((key, kw)))

    def boom(*a, **k):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(pf.requests, "get", boom)
    assert pf._check_and_fetch_api_data(URL, 6.0) is None
    assert "[FEHLER] Unerwarteter Fehler beim PV-Forecast: kaputt." in capsys.readouterr().out
    assert records[0][1] == {"ok": False, "error": "kaputt"}
    assert URL in pf._DISK_CACHE_CHECKED_URLS


def test_prod_timeout_message(monkeypatch, pv_state, capsys):
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    monkeypatch.setattr("runtime_store.shadow.transport.is_shadow_mode", lambda: False)
    monkeypatch.setattr(pf, "_shadow_ext_record", lambda key, **kw: None)

    def timeout(*a, **k):
        raise requests.exceptions.Timeout()

    monkeypatch.setattr(pf.requests, "get", timeout)
    assert pf._check_and_fetch_api_data(URL, 6.0) is None
    assert "[FEHLER] Timeout beim PV-Forecast (10s überschritten)." in capsys.readouterr().out
