"""Kalender-Index und UI für Backtesting-Abweichungen."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime

import streamlit as st

from simulation.backtesting_labels import BACKTESTING_YEAR
from simulation.backtesting_log import KIND_CRITICALITY_ORDER
from simulation.backtesting_snapshots import normalize_window_anchor_key
from simulation.engine import (
    CONSUMPTION_TOLERANCE_KWH,
    CONSUMPTION_TOLERANCE_REL,
    window_anchor_for_date,
)
from ui.backtesting_results_helpers import (
    is_single_month_test_run,
    nav_bounds_from_period,
)

SEVERITY_NONE = "none"
SEVERITY_YELLOW = "yellow"
SEVERITY_ORANGE = "orange"
SEVERITY_RED = "red"
SEVERITY_DISABLED = "disabled"

_SEVERITY_RANK: dict[str, int] = {
    SEVERITY_RED: 0,
    SEVERITY_ORANGE: 1,
    SEVERITY_YELLOW: 2,
    SEVERITY_NONE: 3,
    SEVERITY_DISABLED: 4,
}

_RED_KINDS = frozenset({"milp_no_optimal", "strict_slow", "strict_fallback"})
_GERMAN_MONTHS_SHORT = (
    "Jan",
    "Feb",
    "Mär",
    "Apr",
    "Mai",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Okt",
    "Nov",
    "Dez",
)
_WEEKDAY_HEADERS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_SESSION_DATE_KEY = "backtesting_calendar_date"
_SESSION_MONTH_KEY = "backtesting_calendar_month"
_DAY_MARKER = {
    SEVERITY_NONE: "🟢",
    SEVERITY_YELLOW: "⚪",
    SEVERITY_ORANGE: "🟡",
    SEVERITY_RED: "🔴",
}


def deviation_marker_for_case(case: dict | None) -> str:
    """Emoji-Marker für Szenario-Checkbox wenn Abweichung vorliegt."""
    if case is None:
        return ""
    return _DAY_MARKER.get(case_severity(case), "")


@dataclass
class CalendarCellState:
    date: date
    in_run: bool
    severity: str
    anchor_iso: str | None = None
    cases_by_scenario: dict[str, dict] = field(default_factory=dict)


def anchor_for_calendar_date(cell_date: date) -> datetime:
    """Kalendertag → Fenster-Anker (wie simulation.engine.window_anchor_for_date)."""
    return window_anchor_for_date(cell_date)


def stored_window_anchors(meta: dict) -> dict[date, str] | None:
    """Calendar date → anchor key as the run saved it; ``None`` for older logs.

    The current charging plan can differ from the run's (``ready_by_hour``), so the run's
    own mapping decides which window a calendar day opens.
    """
    raw = (meta.get("period") or {}).get("window_anchors")
    if not isinstance(raw, dict):
        return None
    return {
        date.fromisoformat(str(day)): normalize_window_anchor_key(str(anchor))
        for day, anchor in raw.items()
    }


def case_severity(case: dict) -> str:
    kind = str(case.get("kind", ""))
    if kind in _RED_KINDS:
        if case.get("window_consumption_ok") is True:
            return SEVERITY_YELLOW
        return SEVERITY_RED
    if kind == "consumption_tolerance":
        diff = abs(float(case.get("diff_kwh") or 0.0))
        hist = case.get("historical_kwh")
        if hist is not None and float(hist) > 0:
            if (diff / float(hist)) <= CONSUMPTION_TOLERANCE_REL:
                return SEVERITY_YELLOW
            return SEVERITY_ORANGE
        if diff <= CONSUMPTION_TOLERANCE_KWH:
            return SEVERITY_YELLOW
        return SEVERITY_ORANGE
    return SEVERITY_NONE


def worst_severity(cases: list[dict]) -> str:
    if not cases:
        return SEVERITY_NONE
    best_rank = min(_SEVERITY_RANK.get(case_severity(case), 99) for case in cases)
    for severity, rank in _SEVERITY_RANK.items():
        if rank == best_rank:
            return severity
    return SEVERITY_NONE


def _worst_case_for_scenario(cases: list[dict]) -> dict | None:
    if not cases:
        return None
    return min(
        cases,
        key=lambda case: (
            KIND_CRITICALITY_ORDER.get(str(case.get("kind", "")), 99),
            -abs(float(case.get("diff_kwh") or 0.0)),
        ),
    )


def _period_date_bounds(period: dict) -> tuple[date, date] | None:
    bounds = nav_bounds_from_period(period)
    if bounds is None:
        return None
    start, end = bounds
    return start.date(), end.date()


def _month_years_in_period(period: dict) -> dict[int, int]:
    """Map calendar month 1–12 → year that overlaps the SE period.

    Rolling last-12-month windows span two calendar years (e.g. Okt 2025–Sep 2026).
    Each month number appears once; pick the year whose month interval overlaps
    ``period.start``…``period.end``. Months with no overlap fall back to
    ``backtesting_year`` (those buttons stay disabled).
    """
    fallback = int(period.get("backtesting_year") or BACKTESTING_YEAR)
    bounds = _period_date_bounds(period)
    if bounds is None:
        return dict.fromkeys(range(1, 13), fallback)
    start, end = bounds
    month_years: dict[int, int] = {}
    for month in range(1, 13):
        chosen: int | None = None
        for year in range(start.year, end.year + 1):
            first = date(year, month, 1)
            last = date(year, month, calendar.monthrange(year, month)[1])
            if first <= end and last >= start:
                chosen = year
                break
        month_years[month] = chosen if chosen is not None else fallback
    return month_years


def _period_year_label(period: dict, month_years: dict[int, int]) -> str:
    bounds = _period_date_bounds(period)
    if bounds is not None:
        start_year, end_year = bounds[0].year, bounds[1].year
        if start_year != end_year:
            return f"{start_year}–{end_year}"
        return str(start_year)
    years = sorted(set(month_years.values()))
    if len(years) == 1:
        return str(years[0])
    return f"{years[0]}–{years[-1]}"


def _cases_by_anchor_key(cases: list[dict]) -> dict[str, list[dict]]:
    cases_by_anchor: dict[str, list[dict]] = {}
    for case in cases:
        anchor = case.get("window_anchor")
        if not anchor:
            continue
        key = normalize_window_anchor_key(str(anchor))
        cases_by_anchor.setdefault(key, []).append(case)
    return cases_by_anchor


def _cell_anchor_and_in_run(
    cell_date: date,
    *,
    stored: dict[date, str] | None,
    period_bounds: tuple[date, date] | None,
    run_anchor_keys: set[str],
) -> tuple[str | None, bool]:
    if stored is not None:
        anchor_key = stored.get(cell_date)
        return anchor_key, anchor_key is not None and anchor_key in run_anchor_keys
    anchor_key = normalize_window_anchor_key(anchor_for_calendar_date(cell_date))
    in_period = (
        period_bounds is not None
        and period_bounds[0] <= cell_date <= period_bounds[1]
    )
    return anchor_key, in_period and anchor_key in run_anchor_keys


def _worst_cases_by_scenario(day_cases: list[dict]) -> dict[str, dict]:
    cases_by_scenario: dict[str, dict] = {}
    for scenario_id in {str(c.get("scenario_id", "?")) for c in day_cases}:
        scenario_cases = [
            c for c in day_cases if str(c.get("scenario_id")) == scenario_id
        ]
        worst = _worst_case_for_scenario(scenario_cases)
        if worst is not None:
            cases_by_scenario[scenario_id] = worst
    return cases_by_scenario


def build_deviation_calendar_index(
    meta: dict,
    cases: list[dict],
    *,
    run_anchors: list[datetime],
) -> dict[date, CalendarCellState]:
    """Baut Zellzustände für die 12 Kalendermonate im SE-Zeitraum.

    With the run's saved anchors, a day outside the period can be in the run too (the
    sunrise chain books up to SA(end+1)); older logs map days with the current plan.
    """
    period = meta.get("period") or {}
    month_years = _month_years_in_period(period)
    period_bounds = _period_date_bounds(period)
    stored = stored_window_anchors(meta)
    run_anchor_keys = {
        normalize_window_anchor_key(anchor) for anchor in run_anchors
    }
    cases_by_anchor = _cases_by_anchor_key(cases)

    index: dict[date, CalendarCellState] = {}
    for month, year in month_years.items():
        days_in_month = calendar.monthrange(year, month)[1]
        for day in range(1, days_in_month + 1):
            cell_date = date(year, month, day)
            anchor_key, in_run = _cell_anchor_and_in_run(
                cell_date,
                stored=stored,
                period_bounds=period_bounds,
                run_anchor_keys=run_anchor_keys,
            )
            day_cases = cases_by_anchor.get(anchor_key, []) if anchor_key else []
            severity = worst_severity(day_cases) if in_run else SEVERITY_DISABLED
            index[cell_date] = CalendarCellState(
                date=cell_date,
                in_run=in_run,
                severity=severity,
                anchor_iso=anchor_key if in_run else None,
                cases_by_scenario=_worst_cases_by_scenario(day_cases),
            )
    return index


def cases_for_date_and_scenario(
    index: dict[date, CalendarCellState],
    cell_date: date,
    scenario_id: str,
) -> dict | None:
    cell = index.get(cell_date)
    if cell is None or not cell.in_run:
        return None
    return cell.cases_by_scenario.get(scenario_id)


def _month_grid_weeks(year: int, month: int) -> list[list[int | None]]:
    cal = calendar.Calendar(firstweekday=0)
    weeks: list[list[int | None]] = []
    week: list[int | None] = []
    for day in cal.itermonthdays(year, month):
        week.append(day if day != 0 else None)
        if len(week) == 7:
            weeks.append(week)
            week = []
    if week:
        while len(week) < 7:
            week.append(None)
        weeks.append(week)
    return weeks


def _stored_selected_date() -> date | None:
    stored = st.session_state.get(_SESSION_DATE_KEY)
    if isinstance(stored, date):
        return stored
    if isinstance(stored, str):
        try:
            return date.fromisoformat(stored)
        except ValueError:
            return None
    return None


def month_with_most_deviation_days(
    index: dict[date, CalendarCellState],
    *,
    year: int | None = None,
) -> int | None:
    """Monat mit den meisten in-run Tagen mit mindestens einer Abweichung."""
    counts = dict.fromkeys(range(1, 13), 0)
    for cell_date, cell in index.items():
        if year is not None and cell_date.year != year:
            continue
        if not cell.in_run or not cell.cases_by_scenario:
            continue
        counts[cell_date.month] += 1
    best = max(counts.values())
    if best <= 0:
        return None
    return min(month for month, count in counts.items() if count == best)


def _month_has_in_run_days(
    index: dict[date, CalendarCellState],
    *,
    year: int,
    month: int,
) -> bool:
    return any(
        cell.in_run
        for cell_date, cell in index.items()
        if cell_date.year == year and cell_date.month == month
    )


def _default_visible_month(
    index: dict[date, CalendarCellState],
    year: int,
    selected_date: date | None,
    period: dict | None = None,
) -> int:
    del year  # resolved per month from period (rolling windows span two years)
    period = period or {}
    month_years = _month_years_in_period(period)
    if is_single_month_test_run(period):
        test_month = int(period["start_month"])
        if 1 <= test_month <= 12:
            return test_month
    stored = st.session_state.get(_SESSION_MONTH_KEY)
    if (
        isinstance(stored, int)
        and 1 <= stored <= 12
        and _month_has_in_run_days(
            index, year=month_years[stored], month=stored
        )
    ):
        return stored
    if selected_date is not None and _month_has_in_run_days(
        index, year=selected_date.year, month=selected_date.month
    ):
        return selected_date.month
    deviation_month = month_with_most_deviation_days(index)
    if deviation_month is not None:
        return deviation_month
    default = default_calendar_date(index)
    if default is not None:
        return default.month
    for month in range(1, 13):
        if _month_has_in_run_days(index, year=month_years[month], month=month):
            return month
    return 1


def _render_day_cell(
    year: int,
    month: int,
    day: int | None,
    index: dict[date, CalendarCellState],
    selected_date: date | None,
) -> bool:
    """Draw one grid cell; ``True`` when its day button was clicked."""
    if day is None:
        st.write("")
        return False
    cell_date = date(year, month, day)
    cell = index[cell_date]
    if not cell.in_run:
        st.button(str(day), disabled=True, key=f"cal_off_{cell_date.isoformat()}")
        return False
    marker = _DAY_MARKER.get(cell.severity, "🟢")
    label = f"{marker}{day}"
    is_selected = selected_date == cell_date
    return bool(
        st.button(
            label,
            key=f"cal_day_{cell_date.isoformat()}",
            type="primary" if is_selected else "secondary",
        )
    )


def _render_month(
    year: int,
    month: int,
    index: dict[date, CalendarCellState],
    selected_date: date | None,
) -> date | None:
    header_cols = st.columns(7)
    for col, label in zip(header_cols, _WEEKDAY_HEADERS, strict=True):
        col.markdown(f"**{label}**")

    clicked: date | None = None
    for week in _month_grid_weeks(year, month):
        day_cols = st.columns(7)
        for col, day in zip(day_cols, week, strict=True):
            with col:
                if _render_day_cell(year, month, day, index, selected_date):
                    clicked = date(year, month, day)
    return clicked


def render_deviation_calendar(
    index: dict[date, CalendarCellState],
    meta: dict,
) -> date | None:
    """Ein Monat mit 12 Monats-Buttons; gibt gewählten Kalendertag zurück."""
    period = meta.get("period") or {}
    month_years = _month_years_in_period(period)
    fallback_year = int(period.get("backtesting_year") or BACKTESTING_YEAR)
    selected_date = _stored_selected_date()
    if selected_date is not None:
        cell = index.get(selected_date)
        if cell is None or not cell.in_run:
            selected_date = None
            st.session_state.pop(_SESSION_DATE_KEY, None)
    visible_month = _default_visible_month(
        index, fallback_year, selected_date, period
    )
    st.session_state[_SESSION_MONTH_KEY] = visible_month

    st.caption(
        "Legende: 🟢 ohne Abweichung · ⚪ Verbrauchstoleranz (≤ "
        f"{CONSUMPTION_TOLERANCE_REL:.0%}) / CBC-Marker bei feasiblem 24h-Ergebnis · "
        "🟡 darüber · 🔴 CBC/MILP mit echtem Problem · "
        "ausgegraut = außerhalb Lauf"
    )

    st.markdown(f"**{_period_year_label(period, month_years)}**")
    month_cols = st.columns(12)
    for month in range(1, 13):
        month_year = month_years[month]
        has_days = _month_has_in_run_days(index, year=month_year, month=month)
        is_selected = month == visible_month
        with month_cols[month - 1]:
            if st.button(
                _GERMAN_MONTHS_SHORT[month - 1],
                disabled=not has_days or is_selected,
                type="primary" if is_selected else "secondary",
                key=f"backtesting_calendar_month_{month}",
            ):
                st.session_state[_SESSION_MONTH_KEY] = month
                st.rerun()

    clicked_date = _render_month(
        month_years[visible_month], visible_month, index, selected_date
    )
    if clicked_date is not None:
        st.session_state[_SESSION_DATE_KEY] = clicked_date
        st.session_state[_SESSION_MONTH_KEY] = clicked_date.month
        # The grid above was drawn with the old selection: draw it again with the new one.
        st.rerun()
    return selected_date


def default_calendar_date(index: dict[date, CalendarCellState]) -> date | None:
    """Erster in-run Tag mit Abweichung, sonst erster in-run Tag."""
    deviation_dates = sorted(
        cell.date for cell in index.values() if cell.in_run and cell.cases_by_scenario
    )
    if deviation_dates:
        return deviation_dates[0]
    in_run = sorted(cell.date for cell in index.values() if cell.in_run)
    return in_run[0] if in_run else None
