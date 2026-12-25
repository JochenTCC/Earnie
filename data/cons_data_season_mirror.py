"""Season-mirror cons_data onto a wall-clock calendar window for current tariffs."""
from __future__ import annotations

import pandas as pd

from data.data_loader import last_complete_month_end

_SIMULATION_MONTHS = 12


def is_season_mirror_enabled() -> bool:
    import config

    return bool(
        config.get_scenario_explorer_conf().get("season_mirror_to_last_month", False)
    )


def wall_clock_simulation_window(
    *,
    now: pd.Timestamp | None = None,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """12 inclusive calendar months ending at last complete month before *now*."""
    today = pd.Timestamp(now or pd.Timestamp.now()).normalize()
    end = last_complete_month_end(today - pd.Timedelta(days=1))
    start = (end.to_period("M") - (_SIMULATION_MONTHS - 1)).to_timestamp().normalize()
    return start, end


def _planning_timezone() -> str:
    import config

    return str(config.get_planning_timezone())


def is_dst_gap_hour(ts: pd.Timestamp, timezone: str) -> bool:
    """True for the wall-clock hour that does not exist on the spring DST day (02:00 CET)."""
    from datetime import timezone as dt_timezone
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(timezone)
    wall = pd.Timestamp(ts).to_pydatetime().replace(tzinfo=zone)
    back = wall.astimezone(dt_timezone.utc).astimezone(zone)
    return back.replace(tzinfo=None) != wall.replace(tzinfo=None)


def _year_covers_month_days(
    index: pd.DatetimeIndex,
    *,
    year: int,
    month: int,
    required_days: set[int],
    timezone: str,
) -> bool:
    for day in required_days:
        for hour in range(24):
            try:
                src_ts = pd.Timestamp(year=year, month=month, day=day, hour=hour)
            except ValueError:
                return False
            if src_ts not in index and not is_dst_gap_hour(src_ts, timezone):
                return False
    return True


def _source_year_for_month(
    df: pd.DataFrame,
    month: int,
    *,
    required_days: set[int],
    timezone: str,
) -> int:
    """Most recent year whose calendar month fully covers *required_days* (24h each).

    The spring DST gap hour of *timezone* does not exist in the source and is not required.
    """
    years = sorted(
        {int(ts.year) for ts in df.index if int(ts.month) == month},
        reverse=True,
    )
    if not years:
        raise ValueError(
            f"Season-Mirror: in cons_data fehlt Kalendermonat {month:02d} "
            "(kein Quelljahr verfügbar)."
        )
    for year in years:
        if _year_covers_month_days(
            df.index,
            year=year,
            month=month,
            required_days=required_days,
            timezone=timezone,
        ):
            return year
    raise ValueError(
        f"Season-Mirror: kein Quelljahr deckt Kalendermonat {month:02d} "
        f"vollständig ab (benötigte Tage: {sorted(required_days)[:8]}"
        f"{'…' if len(required_days) > 8 else ''})."
    )


def _mirrored_source_ts(
    source: pd.DataFrame,
    ts: pd.Timestamp,
    src_year: int,
    tz_name: str,
) -> pd.Timestamp | None:
    """Source hour for target hour *ts*; ``None`` when the source has no row for it."""
    try:
        src_ts = ts.replace(year=src_year)
    except ValueError:
        # e.g. Feb 29 → non-leap source year
        return None
    if src_ts not in source.index and is_dst_gap_hour(src_ts, tz_name):
        src_ts = src_ts - pd.Timedelta(hours=1)
    if src_ts not in source.index:
        return None
    return src_ts


def _mirrored_row(source: pd.DataFrame, src_ts: pd.Timestamp, ts: pd.Timestamp) -> pd.Series:
    row = source.loc[src_ts]
    if isinstance(row, pd.DataFrame):
        row = row.iloc[-1]
    row = row.copy()
    row.name = ts
    return row


def _raise_missing_source_hours(missing: list[str]) -> None:
    sample = ", ".join(missing[:5])
    more = f" (+{len(missing) - 5} weitere)" if len(missing) > 5 else ""
    raise ValueError(
        "Season-Mirror: Quellstunden fehlen in cons_data "
        f"({len(missing)} Lücken, z. B. {sample}{more})."
    )


def season_mirror_cons_dataframe(
    df: pd.DataFrame,
    *,
    target_start: pd.Timestamp,
    target_end: pd.Timestamp,
    timezone: str | None = None,
) -> pd.DataFrame:
    """
    Map hourly rows by calendar month onto [target_start, target_end] (inclusive days).

    For each target month, use the most recent same calendar month in *df* that
    fully covers the required target days. Hours that do not exist in the target
    month are dropped. Missing source days raise a clear error.

    The source's spring DST gap hour (02:00 on that day in *timezone*, default the
    planning timezone) has no row by nature: a target hour that maps onto it takes the
    value of the source hour before it (01:00).
    """
    tz_name = timezone or _planning_timezone()
    if df.empty:
        raise ValueError("Season-Mirror: cons_data ist leer.")

    start = pd.Timestamp(target_start).normalize()
    end = pd.Timestamp(target_end).normalize()
    if start > end:
        raise ValueError("Season-Mirror: target_start liegt nach target_end.")

    source = df.copy()
    if not isinstance(source.index, pd.DatetimeIndex):
        raise ValueError("Season-Mirror: cons_data braucht einen DatetimeIndex.")
    source = source[~source.index.duplicated(keep="last")].sort_index()

    target_index = pd.date_range(
        start=start,
        end=end + pd.Timedelta(hours=23),
        freq="h",
    )
    rows: list[pd.Series] = []
    missing: list[str] = []

    required_days_by_month: dict[int, set[int]] = {}
    for ts in target_index:
        required_days_by_month.setdefault(int(ts.month), set()).add(int(ts.day))

    source_year_by_month = {
        month: _source_year_for_month(
            source,
            month,
            required_days=days,
            timezone=tz_name,
        )
        for month, days in required_days_by_month.items()
    }

    for ts in target_index:
        src_ts = _mirrored_source_ts(source, ts, source_year_by_month[int(ts.month)], tz_name)
        if src_ts is None:
            missing.append(ts.strftime("%Y-%m-%d %H:%M"))
            continue
        rows.append(_mirrored_row(source, src_ts, ts))

    if missing:
        _raise_missing_source_hours(missing)

    mirrored = pd.DataFrame(rows)
    mirrored.index.name = source.index.name or "timestamp"
    return mirrored
