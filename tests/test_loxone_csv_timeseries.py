"""Tests for Loxone CSV separator / decimal detection and hourly load."""
from __future__ import annotations

from pathlib import Path

import pytest

from data.loxone_csv_timeseries import (
    _detect_loxone_csv_sep,
    _to_numeric_power,
    load_loxone_value_hourly,
)

# Wall-clock zone of the test CSVs (hourly ZOH drops its spring DST gap).
TZ = "Europe/Vienna"


def test_detect_semicolon_german_decimal(tmp_path: Path) -> None:
    path = tmp_path / "semi.csv"
    path.write_text(
        "Datum;Zeit;Leistung [kW]\n01.07.2024;07:10:00;0,03\n",
        encoding="latin-1",
    )
    assert _detect_loxone_csv_sep(path, encoding="latin-1") == (";", ",")


def test_detect_comma_sep_english_decimal(tmp_path: Path) -> None:
    path = tmp_path / "en.csv"
    path.write_text(
        "Datum,Zeit,Leistung [kW]\n01.07.2024,07:10:00,0.03\n",
        encoding="latin-1",
    )
    assert _detect_loxone_csv_sep(path, encoding="latin-1") == (",", ".")


def test_detect_comma_sep_quoted_german_decimal(tmp_path: Path) -> None:
    path = tmp_path / "de_quoted.csv"
    # Leading integer rows must not hide later quoted decimals.
    lines = ["Datum,Zeit,Leistung Produktion [kW]"]
    lines.extend(f"01.07.2024,{h:02d}:00:00,0" for h in range(6))
    lines.append('01.07.2024,07:10:00,"0,03"')
    lines.append('01.07.2024,07:20:00,"0,011"')
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    assert _detect_loxone_csv_sep(path, encoding="latin-1") == (",", ",")


def test_load_quoted_german_decimal_hourly(tmp_path: Path) -> None:
    from data.loxone_csv_timeseries import load_loxone_raw_value_series

    path = tmp_path / "ppv.csv"
    lines = ["Datum,Zeit,Leistung Produktion [kW]"]
    for minute in range(0, 60, 10):
        lines.append(f"01.07.2024,07:{minute:02d}:00,0")
    for minute, value in (
        (0, "0,100"),
        (10, "0,200"),
        (20, "0,300"),
        (30, "0,400"),
        (40, "0,500"),
        (50, "0,600"),
    ):
        lines.append(f'01.07.2024,08:{minute:02d}:00,"{value}"')
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    raw = load_loxone_raw_value_series(str(path))
    assert raw.loc["2024-07-01 08:10:00"] == pytest.approx(0.2)
    assert raw.loc["2024-07-01 08:50:00"] == pytest.approx(0.6)
    series = load_loxone_value_hourly(str(path), timezone_name=TZ)
    # Must not collapse quoted decimals to NaN / stay at 0 via ZOH. The last sample (08:50)
    # holds to the end of its hour (review 2026-11-28 data 17): (10 x 1.5 + 10 x 0.6) / 60.
    assert series.loc["2024-07-01 08:00:00"] == pytest.approx(0.35, rel=1e-4)


def test_to_numeric_power_recovers_german_decimal_strings() -> None:
    import pandas as pd

    values = pd.Series(["0", "0,03", "1,5", "2.25", "x"])
    parsed = _to_numeric_power(values)
    assert parsed.iloc[0] == pytest.approx(0.0)
    assert parsed.iloc[1] == pytest.approx(0.03)
    assert parsed.iloc[2] == pytest.approx(1.5)
    assert parsed.iloc[3] == pytest.approx(2.25)
    assert parsed.isna().iloc[4]



def test_combined_iso_timestamps_are_not_read_day_first(tmp_path: Path) -> None:
    """Regression (review 2026-11-28 house_config C1): the ``dayfirst`` fallback read
    2024-01-02 as 1 Feb and dropped every day > 12."""
    import pandas as pd

    from data.loxone_csv_timeseries import load_loxone_raw_value_series

    path = tmp_path / "iso.csv"
    path.write_text(
        "timestamp;leistung\n2024-01-02 00:00:00;2\n2024-01-13 05:00:00;3\n", encoding="latin-1"
    )

    series = load_loxone_raw_value_series(str(path))

    assert list(series.index) == [pd.Timestamp("2024-01-02 00:00"), pd.Timestamp("2024-01-13 05:00")]


def test_mixed_iso_and_day_first_timestamps_fail_loud(tmp_path: Path) -> None:
    from data.loxone_csv_timeseries import load_loxone_raw_value_series

    path = tmp_path / "mixed.csv"
    path.write_text(
        "timestamp;leistung\n2024-01-02 00:00:00;2\n13.01.2024 05:00;3\n", encoding="latin-1"
    )
    with pytest.raises(ValueError, match="mischen ISO-Format"):
        load_loxone_raw_value_series(str(path))


# --- data 17: DST on the naive wall clock -------------------------------------------------


def _quarter_hour_log(
    path: Path, day: str, *, skip_hour: int | None = None, repeat_hour: int | None = None
) -> None:
    """Loxone log of one local day at 1 kW every 15 min, as the Miniserver writes it.

    ``skip_hour``: the hour the clock jumps over (spring). ``repeat_hour``: the hour the
    clock runs through twice (autumn), first pass 1 kW, second pass 3 kW.
    """
    import pandas as pd

    start = pd.Timestamp(day)
    lines = ["Datum;Zeit;Leistung [kW]"]
    for quarter in range(24 * 4):
        ts = start + pd.Timedelta(minutes=15 * quarter)
        if ts.hour == skip_hour:
            continue
        lines.append(f"{ts:%d.%m.%Y};{ts:%H:%M:%S};1,0")
        if ts.hour == repeat_hour and ts.minute == 45:
            for minute in (0, 15, 30, 45):
                lines.append(f"{ts:%d.%m.%Y};{repeat_hour:02d}:{minute:02d}:00;3,0")
    end = start + pd.Timedelta(days=1)
    lines.append(f"{end:%d.%m.%Y};{end:%H:%M:%S};1,0")
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")


def test_spring_dst_day_has_23_hours_without_0200(tmp_path: Path) -> None:
    import pandas as pd

    path = tmp_path / "spring.csv"
    _quarter_hour_log(path, "2026-03-29", skip_hour=2)
    series = load_loxone_value_hourly(str(path), timezone_name=TZ)
    day = series[(series.index >= "2026-03-29") & (series.index < "2026-03-30")]
    assert pd.Timestamp("2026-03-29 02:00") not in day.index
    assert len(day) == 23
    # 1 kW over 23 real hours = 23 kWh; the 01:45 value is not held across a missing hour.
    assert float(day.sum()) == pytest.approx(23.0)


def test_autumn_dst_day_has_one_0200_row_and_24_hours(tmp_path: Path) -> None:
    import pandas as pd

    path = tmp_path / "autumn.csv"
    _quarter_hour_log(path, "2026-10-25", repeat_hour=2)
    series = load_loxone_value_hourly(str(path), timezone_name=TZ)
    day = series[(series.index >= "2026-10-25") & (series.index < "2026-10-26")]
    assert len(day) == 24
    assert list(day.index).count(pd.Timestamp("2026-10-25 02:00")) == 1
    # Both passes feed that row: each repeated wall-clock minute keeps one of its two samples
    # (the loader sorts and drops duplicates; which pass wins is not defined).
    assert 1.0 <= float(day.loc["2026-10-25 02:00"]) <= 3.0


def test_spring_gap_depends_on_the_given_zone() -> None:
    import pandas as pd

    from data.loxone_csv_timeseries import resample_to_hourly_zoh

    idx = pd.date_range("2026-03-29 00:00", "2026-03-29 05:00", freq="1h")
    series = pd.Series(1.0, index=idx)
    vienna = resample_to_hourly_zoh(series, timezone_name=TZ)
    utc = resample_to_hourly_zoh(series, timezone_name="UTC")
    assert pd.Timestamp("2026-03-29 02:00") not in vienna.index
    assert pd.Timestamp("2026-03-29 02:00") in utc.index
    assert len(utc) == len(vienna) + 1


@pytest.mark.parametrize("zone", ["", "   ", "Mars/Olympus"])
def test_resample_without_valid_zone_fails_loud(zone: str) -> None:
    import pandas as pd

    from data.loxone_csv_timeseries import resample_to_hourly_zoh

    series = pd.Series([1.0], index=pd.DatetimeIndex(["2026-01-01 00:00"]))
    with pytest.raises(ValueError, match="Zeitzone"):
        resample_to_hourly_zoh(series, timezone_name=zone)


def test_profile_import_drops_spring_gap(tmp_path: Path) -> None:
    import pandas as pd

    from house_config.consumption_csv import load_and_normalize_profile_csv

    path = tmp_path / "spring_canonical.csv"
    start = pd.Timestamp("2026-03-29")
    lines = ["timestamp;power_kw"]
    for quarter in range(24 * 4 + 1):
        ts = start + pd.Timedelta(minutes=15 * quarter)
        if ts.hour != 2 or ts.day != 29:
            lines.append(f"{ts:%Y-%m-%d %H:%M:%S};1.0")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = load_and_normalize_profile_csv(str(path), timezone_name=TZ)
    stamps = [ts for ts, _ in rows if ts.startswith("2026-03-29")]
    assert "2026-03-29 02:00:00" not in stamps
    assert len(stamps) == 23
