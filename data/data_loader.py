import logging

import pandas as pd

logger = logging.getLogger(__name__)


def _monday_of_week(ts: pd.Timestamp) -> pd.Timestamp:
    return ts.normalize() - pd.Timedelta(days=int(ts.dayofweek))


_SIMULATION_MONTHS = 12


def last_complete_month_end(data_max: pd.Timestamp) -> pd.Timestamp:
    """Last day of the most recent complete calendar month on or before data_max."""
    data_max = pd.Timestamp(data_max).normalize()
    month_end = data_max + pd.offsets.MonthEnd(0)
    if data_max == month_end.normalize():
        return data_max
    return (data_max.replace(day=1) - pd.Timedelta(days=1)).normalize()


def resolve_simulation_window(
    range_mode: str = "last_12_months",
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """(first day, last day) of the SE span: up to 12 calendar months; ``range_mode`` is ignored."""
    del range_mode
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
