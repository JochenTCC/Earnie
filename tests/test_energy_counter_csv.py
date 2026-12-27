"""Tests for cumulative energy-counter CSV → power conversion."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from house_config.consumption_csv import (
    MIN_HOURS_FULL_YEAR,
    detect_and_load_grid_raw_series,
    load_and_normalize_profile_csv,
)
from house_config.energy_counter_csv import (
    counter_kwh_to_power_kw,
    load_energy_counter_as_power_kw,
    looks_like_energy_counter,
)

# wall-clock zone of the test CSVs
TZ = "Europe/Vienna"


def _write_loxone_counter(path: Path, series: pd.Series, *, header: str) -> None:
    lines = [header]
    for ts, value in series.items():
        stamp = pd.Timestamp(ts)
        value_txt = f"{float(value):.6f}".replace(".", ",")
        lines.append(
            f"{stamp.strftime('%d.%m.%Y')};{stamp.strftime('%H:%M:%S')};{value_txt}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")


def _write_loxone_dual(
    path: Path,
    *,
    header: str,
    times: list[datetime],
    col_a: list[float],
    col_b: list[float],
) -> None:
    lines = [header]
    for ts, a, b in zip(times, col_a, col_b, strict=True):
        stamp = pd.Timestamp(ts)
        a_txt = f"{float(a):.6f}".replace(".", ",")
        b_txt = f"{float(b):.6f}".replace(".", ",")
        lines.append(
            f"{stamp.strftime('%d.%m.%Y')};{stamp.strftime('%H:%M:%S')};{a_txt};{b_txt}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")


def _integrate_power_to_energy(power: pd.Series, *, e0: float) -> pd.Series:
    times = list(power.index)
    energies = [e0]
    energy_times = [times[0]]
    for i in range(len(power)):
        t0 = times[i]
        if i + 1 < len(power):
            t1 = times[i + 1]
        else:
            if i > 0:
                prev_dt = times[i] - times[i - 1]
            else:
                prev_dt = pd.Timedelta(hours=1)
            t1 = t0 + prev_dt
        dt_h = (t1 - t0).total_seconds() / 3600.0
        energies.append(energies[-1] + float(power.iloc[i]) * dt_h)
        energy_times.append(t1)
    return pd.Series(energies, index=pd.DatetimeIndex(energy_times), dtype=float)


def test_counter_to_power_and_back_roundtrip() -> None:
    """Converting power to a counter and back gives the same power for irregular intervals."""
    start = datetime(2025, 3, 1, 0, 0, 0)
    deltas = [
        timedelta(hours=1),
        timedelta(minutes=30),
        timedelta(hours=2),
        timedelta(minutes=15),
    ]
    powers = [2.0, 4.0, 1.5, 0.0]
    times = [start]
    for delta in deltas[:-1]:
        times.append(times[-1] + delta)
    power = pd.Series(powers, index=pd.DatetimeIndex(times), dtype=float)

    energy = _integrate_power_to_energy(power, e0=1000.0)
    recovered = counter_kwh_to_power_kw(energy, source="roundtrip", timezone_name=TZ)
    assert len(recovered) == len(power)
    for ts, expected in power.items():
        assert recovered.loc[ts] == pytest.approx(float(expected), rel=1e-9, abs=1e-9)

    re_energy = _integrate_power_to_energy(recovered, e0=float(energy.iloc[0]))
    assert float(re_energy.iloc[-1]) == pytest.approx(
        float(energy.iloc[-1]), rel=1e-9, abs=1e-9
    )
    assert float(re_energy.iloc[-1] - re_energy.iloc[0]) == pytest.approx(
        float(energy.iloc[-1] - energy.iloc[0]), rel=1e-9, abs=1e-9
    )


def test_csv_roundtrip_irregular_power(tmp_path: Path) -> None:
    start = datetime(2025, 6, 1, 8, 0, 0)
    times = [
        start,
        start + timedelta(minutes=20),
        start + timedelta(hours=1),
        start + timedelta(hours=1, minutes=30),
    ]
    power = pd.Series([3.0, 0.0, 6.0], index=pd.DatetimeIndex(times[:-1]), dtype=float)
    energy_times = times
    energies = [5000.0]
    for i in range(len(power)):
        dt_h = (energy_times[i + 1] - energy_times[i]).total_seconds() / 3600.0
        energies.append(energies[-1] + float(power.iloc[i]) * dt_h)
    energy = pd.Series(energies, index=pd.DatetimeIndex(energy_times), dtype=float)

    path = tmp_path / "counter.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Counter [kWh]")
    loaded = load_energy_counter_as_power_kw(str(path), timezone_name=TZ)
    assert list(loaded.values) == pytest.approx(list(power.values), rel=1e-6, abs=1e-6)


def test_counter_drop_warns_and_zeros(caplog: pytest.LogCaptureFixture) -> None:
    idx = pd.to_datetime(
        ["2025-01-01 00:00:00", "2025-01-01 01:00:00", "2025-01-01 02:00:00"]
    )
    energy = pd.Series([100.0, 90.0, 95.0], index=idx)
    with caplog.at_level(logging.WARNING):
        power = counter_kwh_to_power_kw(energy, source="drop-test", timezone_name=TZ)
    assert power.iloc[0] == pytest.approx(0.0)
    assert power.iloc[1] == pytest.approx(5.0)
    assert any("counter drop" in rec.message for rec in caplog.records)


def test_detect_zaehlerstand_kwh(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    energy = pd.Series(
        [100.0 + i for i in range(5)],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(5)]),
    )
    path = tmp_path / "zaehler.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")
    assert looks_like_energy_counter(path) is True


def test_detect_leistung_kw_is_power(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    power = pd.Series(
        [1.2, 0.0, 3.4, 2.1, 0.5],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(5)]),
    )
    path = tmp_path / "leistung.csv"
    _write_loxone_counter(path, power, header="Datum;Zeit;Leistung Produktion [kW]")
    assert looks_like_energy_counter(path) is False


def test_detect_ertrag_heuristic_without_kwh(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    energy = pd.Series(
        [5652.226 + i * 0.1 for i in range(10)],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(10)]),
    )
    path = tmp_path / "ertrag.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Ertrag gesamt")
    assert looks_like_energy_counter(path) is True


def test_detect_monotonic_large_values_heuristic(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    energy = pd.Series(
        [2000.0 + i for i in range(20)],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(20)]),
    )
    path = tmp_path / "plain.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Wert")
    assert looks_like_energy_counter(path) is True


def test_normalize_full_year_counter_conserves_energy(tmp_path: Path) -> None:
    start = datetime(2024, 1, 1)
    hours = MIN_HOURS_FULL_YEAR + 1
    e0 = 1000.0
    energies = [e0 + 2.0 * i for i in range(hours)]
    times = [start + timedelta(hours=i) for i in range(hours)]
    energy = pd.Series(energies, index=pd.DatetimeIndex(times), dtype=float)
    path = tmp_path / "year_counter.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")

    rows = load_and_normalize_profile_csv(str(path), timezone_name="UTC")
    assert len(rows) >= MIN_HOURS_FULL_YEAR
    total_kwh = sum(p for _, p in rows)
    expected_delta = energies[-1] - energies[0]
    assert total_kwh == pytest.approx(expected_delta, rel=1e-6, abs=0.01)


def test_grid_kw_path_keeps_bipolar_sign(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    power = pd.Series(
        [2.0, -1.5, 0.0, 3.0],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(4)]),
    )
    path = tmp_path / "netz_kw.csv"
    _write_loxone_counter(path, power, header="Datum;Zeit;Netz [kW]")
    series = detect_and_load_grid_raw_series(str(path), timezone_name=TZ)
    assert list(series.values) == pytest.approx([2.0, -1.5, 0.0, 3.0], abs=1e-9)


def test_grid_single_kwh_rejected(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    energy = pd.Series(
        [100.0 + i for i in range(5)],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(5)]),
    )
    path = tmp_path / "netz_single_kwh.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Bezug [kWh]")
    with pytest.raises(ValueError, match="zwei Spalten"):
        detect_and_load_grid_raw_series(str(path), timezone_name=TZ)


def test_grid_dual_kwh_combines_import_minus_export(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1, 0, 0, 0)
    times = [start + timedelta(hours=i) for i in range(3)]
    bezug = [1000.0, 1002.0, 1004.0]
    einspeisung = [200.0, 200.5, 201.0]
    path = tmp_path / "netz_dual_kwh.csv"
    _write_loxone_dual(
        path,
        header="Datum;Zeit;Bezug [kWh];Einspeisung [kWh]",
        times=times,
        col_a=bezug,
        col_b=einspeisung,
    )
    series = detect_and_load_grid_raw_series(str(path), timezone_name=TZ)
    assert len(series) == 2
    assert float(series.iloc[0]) == pytest.approx(1.5, abs=1e-9)
    assert float(series.iloc[1]) == pytest.approx(1.5, abs=1e-9)


def test_non_grid_single_kwh_still_works(tmp_path: Path) -> None:
    start = datetime(2025, 1, 1)
    energy = pd.Series(
        [100.0 + 2.0 * i for i in range(5)],
        index=pd.DatetimeIndex([start + timedelta(hours=i) for i in range(5)]),
    )
    path = tmp_path / "last_kwh.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")
    loaded = load_energy_counter_as_power_kw(str(path), timezone_name=TZ)
    assert list(loaded.values) == pytest.approx([2.0, 2.0, 2.0, 2.0], abs=1e-9)


def _vienna_counter(stamps: list[str], kw: float) -> pd.Series:
    idx = pd.DatetimeIndex(pd.to_datetime(stamps))
    real = idx.tz_localize(TZ, ambiguous=False)
    hours = [(t - real[0]).total_seconds() / 3600.0 for t in real]
    return pd.Series([1000.0 + kw * h for h in hours], index=idx, dtype=float)


def test_spring_dst_counter_hour_keeps_its_energy(tmp_path: Path) -> None:
    """The counter hour over the spring DST switch keeps its energy."""
    stamps = ["2026-03-29 00:00", "2026-03-29 01:00", "2026-03-29 03:00", "2026-03-29 04:00"]
    energy = _vienna_counter(stamps, 2.0)

    power = counter_kwh_to_power_kw(energy, source="spring", timezone_name=TZ)
    assert list(power.values) == pytest.approx([2.0, 2.0, 2.0], abs=1e-9)

    path = tmp_path / "spring_counter.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")
    rows = load_and_normalize_profile_csv(str(path), timezone_name=TZ)
    assert sum(p for _, p in rows) == pytest.approx(float(energy.iloc[-1] - energy.iloc[0]))


def test_autumn_dst_counter_keeps_the_power() -> None:
    """A counter step over the repeated autumn hour gives the true power."""
    stamps = ["2026-10-25 01:00", "2026-10-25 02:00", "2026-10-25 03:00"]
    energy = _vienna_counter(stamps, 2.0)
    power = counter_kwh_to_power_kw(energy, source="autumn", timezone_name=TZ)
    assert list(power.values) == pytest.approx([2.0, 2.0], abs=1e-9)


def test_counter_stamp_in_the_spring_gap_raises() -> None:
    idx = pd.to_datetime(["2026-03-29 01:30", "2026-03-29 02:30", "2026-03-29 03:30"])
    energy = pd.Series([1.0, 2.0, 3.0], index=idx)
    with pytest.raises(ValueError, match="existiert in der Zeitzone"):
        counter_kwh_to_power_kw(energy, source="gap", timezone_name=TZ)


def test_autumn_counter_log_with_both_passes_keeps_the_power(tmp_path: Path) -> None:
    """A quarter-hour counter log with both autumn passes keeps the power."""
    real = pd.date_range("2026-10-23 22:00", "2026-10-25 22:00", freq="15min", tz="UTC")
    wall = real.tz_convert(TZ).tz_localize(None)
    hours = [(t - real[0]).total_seconds() / 3600.0 for t in real]
    energy = pd.Series([1000.0 + 2.0 * h for h in hours], index=wall, dtype=float)
    assert energy.index.duplicated().sum() == 4

    path = tmp_path / "autumn_counter.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")
    power = load_energy_counter_as_power_kw(str(path), timezone_name=TZ)
    assert list(power.values) == pytest.approx([2.0] * len(power), abs=1e-9)

    rows = load_and_normalize_profile_csv(str(path), timezone_name=TZ)
    assert [p for _, p in rows] == pytest.approx([2.0] * len(rows), abs=1e-9)


def test_counter_with_offset_stamps_names_the_offset() -> None:
    idx = pd.DatetimeIndex(pd.to_datetime(["2026-06-01 00:00", "2026-06-01 01:00"]), tz="UTC")
    energy = pd.Series([1.0, 3.0], index=idx)
    with pytest.raises(ValueError, match="Zeitzonen-Angabe"):
        counter_kwh_to_power_kw(energy, source="aware", timezone_name=TZ)


def test_autumn_counter_log_with_offset_second_pass_keeps_the_power(tmp_path: Path) -> None:
    """An autumn counter log with an offset second pass keeps the power."""
    first = pd.date_range("2026-10-24 22:00", "2026-10-25 00:45", freq="15min", tz="UTC")
    second = pd.date_range("2026-10-25 01:01", "2026-10-25 04:01", freq="15min", tz="UTC")
    real = first.append(second)
    wall = real.tz_convert(TZ).tz_localize(None)
    hours = [(t - real[0]).total_seconds() / 3600.0 for t in real]
    energy = pd.Series([500.0 + 2.0 * h for h in hours], index=wall, dtype=float)
    assert not energy.index.duplicated().any()
    assert not energy.index.is_monotonic_increasing

    path = tmp_path / "autumn_offset.csv"
    _write_loxone_counter(path, energy, header="Datum;Zeit;Zählerstand [kWh]")
    power = load_energy_counter_as_power_kw(str(path), timezone_name=TZ)
    assert list(power.values) == pytest.approx([2.0] * len(power), abs=1e-4)

    rows = load_and_normalize_profile_csv(str(path), timezone_name=TZ)
    assert [p for _, p in rows] == pytest.approx([2.0] * len(rows), abs=1e-4)


def test_counter_spring_gap_message_does_not_depend_on_the_exception_type() -> None:
    idx = pd.to_datetime(["2026-03-29 01:30", "2026-03-29 02:30", "2026-03-29 03:30"])
    energy = pd.Series([1.0, 2.0, 3.0], index=idx)
    with pytest.raises(ValueError, match="02:30:00 existiert in der Zeitzone"):
        counter_kwh_to_power_kw(energy, source="gap", timezone_name=TZ)


def test_grid_dual_counter_over_the_autumn_night(tmp_path: Path) -> None:
    """An import/export counter CSV over the autumn night loads with both 02:00 stamps."""
    real = pd.date_range("2026-10-24 22:00", "2026-10-25 04:00", freq="h", tz="UTC")
    wall = real.tz_convert(TZ).tz_localize(None)
    hours = [(t - real[0]).total_seconds() / 3600.0 for t in real]
    path = tmp_path / "netz_dual_autumn.csv"
    _write_loxone_dual(
        path,
        header="Datum;Zeit;Bezug [kWh];Einspeisung [kWh]",
        times=list(wall),
        col_a=[100.0 + 3.0 * h for h in hours],
        col_b=[50.0 + 1.0 * h for h in hours],
    )
    series = detect_and_load_grid_raw_series(str(path), timezone_name=TZ)
    assert list(series.values) == pytest.approx([2.0] * (len(real) - 1), abs=1e-9)
    assert list(series.index).count(pd.Timestamp("2026-10-25 02:00")) == 2


def test_autumn_run_without_a_step_back_warns(caplog: pytest.LogCaptureFixture) -> None:
    idx = pd.to_datetime(["2026-10-25 01:00", "2026-10-25 02:00", "2026-10-25 03:00"])
    energy = pd.Series([0.0, 2.0, 4.0], index=idx)
    with caplog.at_level(logging.WARNING):
        counter_kwh_to_power_kw(energy, source="one-pass", timezone_name=TZ)
    assert "nicht zu trennen" in caplog.text
