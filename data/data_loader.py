# data_loader.py
import logging

import pandas as pd

logger = logging.getLogger(__name__)


def _monday_of_week(ts: pd.Timestamp) -> pd.Timestamp:
    """Montag der Kalenderwoche, die ts enthält (ISO: Montag = Wochenstart)."""
    return ts.normalize() - pd.Timedelta(days=int(ts.dayofweek))


_SIMULATION_MONTHS = 12


def last_complete_month_end(data_max: pd.Timestamp) -> pd.Timestamp:
    """Last day of the most recent complete calendar month on or before data_max."""
    data_max = pd.Timestamp(data_max).normalize()
    month_end = data_max + pd.offsets.MonthEnd(0)
    if data_max == month_end.normalize():
        return data_max
    # replace(day=1), not ``- MonthBegin(1)``: on the 1st that offset rolls back a
    # whole month (2026-03-01 -> 2026-01-31).
    return (data_max.replace(day=1) - pd.Timedelta(days=1)).normalize()


def resolve_simulation_window(
    range_mode: str = "last_12_months",
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Overall SE/backtesting span from cons_data bounds (month-aligned).

    End = last day of the most recent complete calendar month whose next day is
    complete in cons_data as well.
    Start = first day of the month 11 months earlier (12 inclusive months),
    clipped to cons_data min. Day iteration stays chronological (oldest→newest).

    When ``season_mirror_to_last_month`` is enabled, the window ends at the
    wall-clock last complete month (consumption is remapped separately).

    ``range_mode`` is kept for call-site compatibility; bounds always use cons_data
    (``loxone_logs`` is no longer a separate path-pair mode).
    """
    del range_mode  # API compat; bounds are always month-aligned
    from data.cons_data_season_mirror import (
        is_season_mirror_enabled,
        wall_clock_simulation_window,
    )

    if is_season_mirror_enabled():
        return wall_clock_simulation_window()

    from data.profile_manager import get_cons_data_date_bounds

    data_min, data_max = get_cons_data_date_bounds()
    if data_min is None or data_max is None:
        raise ValueError(
            "Kein Zeitraum für die Simulation: cons_data.csv fehlt oder ist leer."
        )

    # The last simulated day needs its full next day too (the plan looks ahead). The newest
    # day in the file is usually still being recorded, so the day before it is the last
    # one that is surely complete.
    last_complete_day = pd.Timestamp(data_max) - pd.Timedelta(days=1)
    end = last_complete_month_end(last_complete_day - pd.Timedelta(days=1))
    start = (end.to_period("M") - (_SIMULATION_MONTHS - 1)).to_timestamp().normalize()
    start = max(start, pd.Timestamp(data_min).normalize())
    if start > end:
        raise ValueError(
            "Kein gültiger Simulationszeitraum: cons_data deckt keinen "
            "vollständigen Kalendermonat ab."
        )
    return start, end
