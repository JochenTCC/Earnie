"""Monats- und Perioden-Aggregation für Verbrauchs-Charts."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ui.consumption_display.types import (
    ConsumptionSeriesBundle,
    ScenarioConsumerOverlayBundle,
    ScenarioConsumerSeries,
)
from ui.consumption_validation_charts import iso_weeks_in_series

if TYPE_CHECKING:
    from ui.consumption_display.period import TimeWindow


def parse_timestamp(ts_raw: str) -> datetime:
    return datetime.fromisoformat(ts_raw.replace(" ", "T", 1)[:19])


def months_in_timestamps(
    timestamps: list[str],
    *,
    nav_bounds: tuple[datetime, datetime] | None = None,
) -> list[str]:
    """Kalendermonate (YYYY-MM) in Reihenfolge des ersten Vorkommens."""
    months: list[str] = []
    seen: set[str] = set()
    for ts_raw in timestamps:
        ts = parse_timestamp(ts_raw)
        if nav_bounds is not None:
            if ts < nav_bounds[0] or ts > nav_bounds[1]:
                continue
        key = f"{ts.year}-{ts.month:02d}"
        if key not in seen:
            seen.add(key)
            months.append(key)
    return months


def iso_weeks_in_timestamps(
    timestamps: list[str],
    *,
    nav_bounds: tuple[datetime, datetime] | None = None,
) -> list[tuple[int, int]]:
    """ISO-Kalenderwochen aus Timestamps; optional auf nav_bounds gefiltert."""
    if nav_bounds is None:
        return iso_weeks_in_series([(ts, 0.0) for ts in timestamps])
    filtered = [
        (ts, 0.0)
        for ts in timestamps
        if nav_bounds[0] <= parse_timestamp(ts) <= nav_bounds[1]
    ]
    return iso_weeks_in_series(filtered)


def _month_key(ts_raw: str) -> str:
    """``YYYY-MM`` of one timestamp; ISO strings are sliced, anything else parsed."""
    if len(ts_raw) >= 7 and ts_raw[4] == "-" and ts_raw[:4].isdigit() and ts_raw[5:7].isdigit():
        return ts_raw[:7]
    ts = parse_timestamp(ts_raw)
    return f"{ts.year}-{ts.month:02d}"


def month_keys(timestamps: list[str]) -> list[str]:
    """``YYYY-MM`` per timestamp (computed once per bundle, shared by all series)."""
    return [_month_key(ts_raw) for ts_raw in timestamps]


def _monthly_sum(values: list[float], keys: list[str]) -> dict[str, float]:
    monthly: dict[str, float] = defaultdict(float)
    for key, power_kw in zip(keys, values):
        monthly[key] += float(power_kw)
    return dict(sorted(monthly.items()))


def monthly_kwh_from_series(values: list[float], timestamps: list[str]) -> dict[str, float]:
    return _monthly_sum(values, month_keys(timestamps))


@dataclass(frozen=True)
class MonthlyCoverage:
    """kWh of the covered hours of one month and how many hours were covered."""

    kwh: float
    covered_hours: int
    total_hours: int

    @property
    def is_partial(self) -> bool:
        return 0 < self.covered_hours < self.total_hours


def monthly_kwh_with_coverage(
    values: list[float],
    timestamps: list[str],
) -> dict[str, MonthlyCoverage]:
    """Monthly kWh of an hourly kW series with gaps (NaN = hour not covered).

    Only covered hours are summed; ``covered_hours`` against ``total_hours`` (hours of
    the month in ``timestamps``) tells whether the month is partial. A month with no
    covered hour has ``covered_hours == 0`` and ``kwh == 0`` — callers draw it as a gap.
    """
    kwh: dict[str, float] = defaultdict(float)
    covered: dict[str, int] = defaultdict(int)
    total: dict[str, int] = defaultdict(int)
    for key, power_kw in zip(month_keys(timestamps), values):
        total[key] += 1
        value = float(power_kw)
        if math.isnan(value):
            continue
        kwh[key] += value
        covered[key] += 1
    return {
        key: MonthlyCoverage(kwh=kwh[key], covered_hours=covered[key], total_hours=total[key])
        for key in sorted(total)
    }


def monthly_kwh_by_consumer(
    bundle: ConsumptionSeriesBundle,
) -> dict[str, dict[str, float]]:
    """Monat → Verbraucher-ID → kWh."""
    keys = month_keys(bundle.timestamps)
    result: dict[str, dict[str, float]] = defaultdict(dict)
    for consumer_id, series in bundle.consumer_series.items():
        for month, kwh in _monthly_sum(series, keys).items():
            result[month][consumer_id] = kwh
    for month, kwh in _monthly_sum(bundle.baseload, keys).items():
        result[month]["baseload"] = kwh
    return {month: dict(values) for month, values in sorted(result.items())}


def monthly_pv_kwh(bundle: ConsumptionSeriesBundle) -> dict[str, float]:
    if bundle.pv is None:
        return {}
    return monthly_kwh_from_series(bundle.pv, bundle.timestamps)


def monthly_total_kwh(bundle: ConsumptionSeriesBundle) -> dict[str, float]:
    totals = [0.0] * bundle.hour_count()
    for series in bundle.consumer_series.values():
        totals = [a + b for a, b in zip(totals, series)]
    totals = [a + b for a, b in zip(totals, bundle.baseload)]
    return monthly_kwh_from_series(totals, bundle.timestamps)


def slice_bundle_for_month(
    bundle: ConsumptionSeriesBundle,
    month_key: str,
) -> ConsumptionSeriesBundle:
    year_str, month_str = month_key.split("-", 1)
    year, month = int(year_str), int(month_str)
    indices = [
        index
        for index, ts_raw in enumerate(bundle.timestamps)
        if parse_timestamp(ts_raw).year == year and parse_timestamp(ts_raw).month == month
    ]
    return _slice_bundle(bundle, indices)


def slice_scenario_consumer_overlay_bundle(
    bundle: ScenarioConsumerOverlayBundle,
    indices: list[int],
) -> ScenarioConsumerOverlayBundle:
    """Schneidet Szenario-Verbraucher-Overlays auf dieselben Stunden-Indizes."""
    if not indices:
        return ScenarioConsumerOverlayBundle(
            consumer_ids=list(bundle.consumer_ids),
            consumer_labels=dict(bundle.consumer_labels),
            scenarios=tuple(
                ScenarioConsumerSeries(
                    label=scenario.label,
                    consumer_kw={cid: [] for cid in bundle.consumer_ids},
                )
                for scenario in bundle.scenarios
            ),
        )
    return ScenarioConsumerOverlayBundle(
        consumer_ids=list(bundle.consumer_ids),
        consumer_labels=dict(bundle.consumer_labels),
        scenarios=tuple(
            ScenarioConsumerSeries(
                label=scenario.label,
                consumer_kw={
                    consumer_id: [scenario.consumer_kw[consumer_id][index] for index in indices]
                    for consumer_id in bundle.consumer_ids
                },
            )
            for scenario in bundle.scenarios
        ),
    )


def slice_bundle_for_window(
    bundle: ConsumptionSeriesBundle,
    window: TimeWindow,
) -> ConsumptionSeriesBundle:
    from ui.consumption_display.period import indices_in_window

    return _slice_bundle(bundle, indices_in_window(bundle.timestamps, window))


def slice_bundle_for_iso_week(
    bundle: ConsumptionSeriesBundle,
    *,
    iso_year: int,
    iso_week: int,
) -> ConsumptionSeriesBundle:
    from ui.consumption_display.period import iso_week_time_window

    return slice_bundle_for_window(bundle, iso_week_time_window(iso_year, iso_week))


def _slice_bundle(bundle: ConsumptionSeriesBundle, indices: list[int]) -> ConsumptionSeriesBundle:
    if not indices:
        return ConsumptionSeriesBundle(
            timestamps=[],
            consumer_series={cid: [] for cid in bundle.consumer_series},
            baseload=[],
            pv=None if bundle.pv is None else [],
            actual_total=None if bundle.actual_total is None else [],
            consumer_labels=dict(bundle.consumer_labels),
            pv_by_system={sid: [] for sid in bundle.pv_by_system},
            pv_system_labels=dict(bundle.pv_system_labels),
            pv_by_config={cid: [] for cid in bundle.pv_by_config},
            pv_config_labels=dict(bundle.pv_config_labels),
            pv_imported=None if bundle.pv_imported is None else [],
            temp_series={key: [] for key in bundle.temp_series},
            temp_labels=dict(bundle.temp_labels),
            heat_content_series={key: [] for key in bundle.heat_content_series},
            heat_content_labels=dict(bundle.heat_content_labels),
        )
    return ConsumptionSeriesBundle(
        timestamps=[bundle.timestamps[i] for i in indices],
        consumer_series={
            cid: [series[i] for i in indices]
            for cid, series in bundle.consumer_series.items()
        },
        baseload=[bundle.baseload[i] for i in indices],
        pv=None if bundle.pv is None else [bundle.pv[i] for i in indices],
        actual_total=(
            None
            if bundle.actual_total is None
            else [bundle.actual_total[i] for i in indices]
        ),
        consumer_labels=dict(bundle.consumer_labels),
        pv_by_system={
            sid: [series[i] for i in indices]
            for sid, series in bundle.pv_by_system.items()
        },
        pv_system_labels=dict(bundle.pv_system_labels),
        pv_by_config={
            cid: [series[i] for i in indices]
            for cid, series in bundle.pv_by_config.items()
        },
        pv_config_labels=dict(bundle.pv_config_labels),
        pv_imported=(
            None
            if bundle.pv_imported is None
            else [bundle.pv_imported[i] for i in indices]
        ),
        temp_series={
            key: [series[i] for i in indices]
            for key, series in bundle.temp_series.items()
        },
        temp_labels=dict(bundle.temp_labels),
        heat_content_series={
            key: [series[i] for i in indices]
            for key, series in bundle.heat_content_series.items()
        },
        heat_content_labels=dict(bundle.heat_content_labels),
    )


HOURS_PER_YEAR = 8760
# A full calendar year in local time has 8759 rows (no spring hour, the autumn hour once); a day may be missing.
_FULL_YEAR_MIN_HOURS = HOURS_PER_YEAR - 24


def slice_bundle_trailing_hours(
    bundle: ConsumptionSeriesBundle,
    *,
    hours: int = HOURS_PER_YEAR,
) -> ConsumptionSeriesBundle:
    """Keep the last ``hours`` samples (default: one year of hourly data)."""
    count = bundle.hour_count()
    if count <= hours:
        return bundle
    start = count - hours
    return _slice_bundle(bundle, list(range(start, count)))


def trailing_year_period_label(bundle: ConsumptionSeriesBundle) -> str | None:
    """Human-readable start–end of the trailing-year window used for Jahres metrics."""
    window = slice_bundle_trailing_hours(bundle)
    if not window.timestamps:
        return None
    return f"{window.timestamps[0]} … {window.timestamps[-1]}"


def short_period_label(bundle: ConsumptionSeriesBundle) -> str | None:
    """Covered dates („01.10.–23.12.“) of a series shorter than a year; ``None`` for a full year."""
    if not bundle.timestamps or bundle.hour_count() >= _FULL_YEAR_MIN_HOURS:
        return None
    first, last = (parse_timestamp(bundle.timestamps[i]) for i in (0, -1))
    fmt = "%d.%m." if first.year == last.year else "%d.%m.%Y"
    return f"{first:{fmt}}–{last:{fmt}}"


def annual_kwh_from_bundle(bundle: ConsumptionSeriesBundle) -> float:
    """Sum model energy over the trailing 12 months (8760 h), not the full CSV horizon."""
    window = slice_bundle_trailing_hours(bundle)
    return sum(monthly_total_kwh(window).values())


def annual_kwh_actual(bundle: ConsumptionSeriesBundle) -> float:
    """Sum Ist energy over the trailing 12 months (8760 h), not the full CSV horizon."""
    if bundle.actual_total is None:
        return 0.0
    window = slice_bundle_trailing_hours(bundle)
    if window.actual_total is None:
        return 0.0
    return sum(monthly_kwh_from_series(window.actual_total, window.timestamps).values())