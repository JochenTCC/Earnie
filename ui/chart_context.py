"""Live-Chart: S-2-Segmente SA₀→SA₁ / SA₁→SA₂, Zonen und Kosten-Summen."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import config
from data.planning_window import (
    PlanningWindow,
    UiChartWindow,
    UiChartZones,
    ChartSpan,
    chart_uses_live_zones,
    compute_ui_chart_window,
    history_log_end_exclusive,
    normalize_hour_slot,
    normalize_planning_hour_slot,
    parse_chart_row_slot_datetime,
    parse_row_slot_datetime,
    ui_chart_zones,
)
from runtime_store import optimization_history
from ui.chart_ledger_savings import load_ledger_chart_savings
from optimizer.deviation_eval import DeviationEvent
from optimizer.deviation_timeline import empty_deviation_series
from runtime_store.history_timeline import (
    ChartHistoryResult,
    SLOT_MISSING,
    SLOT_PRESENT,
    build_chart_history,
    quarter_hour_slots_between,
)

SLOT_MILP = "milp"


@dataclass(frozen=True)
class ChartDisplayContext:
    """Gemischte Chart-/Tabellen-Zeilen: Produktiv-Log (15 min) + MILP (1 h)."""

    rows: list[dict]
    slot_datetimes: tuple[datetime, ...]
    slot_qualities: tuple[str, ...]
    history_slot_count: int
    history_result: ChartHistoryResult | None
    gap_notice: str | None
    history_only: bool
    slot_deviation_events: tuple[tuple[DeviationEvent, ...], ...] = ()


@dataclass(frozen=True)
class LiveChartContext:
    """Darstellungskontext für den Live-Optimierungschart."""

    now: datetime
    chart_window: UiChartWindow
    zones: UiChartZones
    cycle_offset: int
    segment_index: int
    zone_reference: datetime
    planning_window: PlanningWindow | None = None
    span: ChartSpan = "segment"


def live_now() -> datetime:
    tz = ZoneInfo(config.get_planning_timezone())
    return datetime.now(tz).replace(second=0, microsecond=0)


def max_sunrise_cycle_offset(now: datetime | None = None) -> int:
    """Max. SA-Zyklen zurück, solange SA₀ >= frühestem JSONL-Eintrag."""
    earliest = optimization_history.earliest_replay_completed_at()
    if earliest is None:
        return 0
    moment = now if now is not None else live_now()
    if moment.tzinfo is None:
        raise ValueError("now muss timezone-aware sein.")
    lat = config.get("LATITUDE", cast=float)
    lon = config.get("LONGITUDE", cast=float)
    tz_name = config.get_planning_timezone()
    earliest_slot = normalize_planning_hour_slot(earliest, tz_name)
    offset = 0
    while True:
        next_offset = offset + 1
        chart = compute_ui_chart_window(
            moment, lat, lon, tz_name, cycle_offset=next_offset
        )
        if normalize_hour_slot(chart.sa0) < earliest_slot:
            break
        offset = next_offset
    return offset


def s2_navigable_cycles(now: datetime | None = None) -> list[tuple[int, datetime]]:
    """(cycle_offset, SA₀) für jeden navigierbaren Zyklus (0 = Live)."""
    moment = now if now is not None else live_now()
    if moment.tzinfo is None:
        raise ValueError("now muss timezone-aware sein.")
    lat = config.get("LATITUDE", cast=float)
    lon = config.get("LONGITUDE", cast=float)
    tz_name = config.get_planning_timezone()
    max_cycle = max_sunrise_cycle_offset(moment)
    return [
        (
            offset,
            compute_ui_chart_window(
                moment, lat, lon, tz_name, cycle_offset=offset
            ).sa0,
        )
        for offset in range(max_cycle + 1)
    ]


def sa0_date_for_s2_cycle(cycle_offset: int, now: datetime | None = None) -> date:
    """Kalenderdatum von SA₀ für einen Zyklus-Offset."""
    if cycle_offset < 0:
        raise ValueError(f"cycle_offset muss >= 0 sein, erhalten: {cycle_offset}.")
    moment = now if now is not None else live_now()
    if moment.tzinfo is None:
        raise ValueError("now muss timezone-aware sein.")
    lat = config.get("LATITUDE", cast=float)
    lon = config.get("LONGITUDE", cast=float)
    tz_name = config.get_planning_timezone()
    chart = compute_ui_chart_window(
        moment, lat, lon, tz_name, cycle_offset=cycle_offset
    )
    return chart.sa0.date()


def cycle_offset_for_sa0_date(target: date, now: datetime | None = None) -> int | None:
    """Zyklus-Offset zu einem SA₀-Kalenderdatum; None wenn nicht navigierbar."""
    for offset, sa0 in s2_navigable_cycles(now):
        if sa0.date() == target:
            return offset
    return None


def s2_date_picker_bounds(now: datetime | None = None) -> tuple[date, date] | None:
    """Min-/Max-Datum für die S-2-Datumsauswahl (nur Tage mit Log-Daten)."""
    cycles = s2_navigable_cycles(now)
    if not cycles:
        return None
    dates = [sa0.date() for _, sa0 in cycles]
    return min(dates), max(dates)


def build_live_chart_context(
    cycle_offset: int,
    segment_index: int,
    *,
    now: datetime | None = None,
    planning_window: PlanningWindow | None = None,
    sim_rows: list[dict] | None = None,
    span: ChartSpan = "segment",
) -> LiveChartContext:
    if cycle_offset < 0:
        raise ValueError(f"cycle_offset muss >= 0 sein, erhalten: {cycle_offset}.")
    if segment_index not in (0, 1):
        raise ValueError(
            f"segment_index muss 0 oder 1 sein, erhalten: {segment_index}."
        )
    if span not in ("segment", "full"):
        raise ValueError(f"span muss 'segment' oder 'full' sein, erhalten: {span!r}.")
    resolved_segment = 0 if span == "full" else segment_index
    moment = now if now is not None else live_now()
    if moment.tzinfo is None:
        raise ValueError("now muss timezone-aware sein.")
    lat = config.get("LATITUDE", cast=float)
    lon = config.get("LONGITUDE", cast=float)
    tz_name = config.get_planning_timezone()
    chart = compute_ui_chart_window(
        moment,
        lat,
        lon,
        tz_name,
        segment_index=resolved_segment,
        cycle_offset=cycle_offset,
        span=span,
    )
    uses_live = chart_uses_live_zones(chart, moment)
    reference = moment if uses_live else chart.end
    zone_now = moment if uses_live else chart.end
    zones = ui_chart_zones(
        zone_now,
        chart,
        sim_rows=sim_rows,
        is_live_segment=uses_live,
    )
    return LiveChartContext(
        now=moment,
        chart_window=chart,
        zones=zones,
        cycle_offset=cycle_offset,
        segment_index=resolved_segment,
        zone_reference=reference,
        planning_window=planning_window,
        span=span,
    )


def _row_slot(row: dict) -> datetime | None:
    """Prefer QH-preserving parse; fall back to hour-normalized for legacy rows."""
    return parse_chart_row_slot_datetime(row) or parse_row_slot_datetime(row)


def _instant(slot: datetime) -> datetime:
    """Lookup key of a slot: the UTC instant.

    Chart slots carry fixed offsets, plan rows the planning ``ZoneInfo``. A ``ZoneInfo``
    time in the autumn fold ignores ``fold`` when hashed and never equals a time of
    another zone, so a lookup by the raw value misses or merges the repeated hour.
    """
    if slot.tzinfo is None:
        raise ValueError(f"chart slot without timezone: {slot!r}")
    return slot.astimezone(timezone.utc)


def _first_chart_slot(chart: UiChartWindow) -> datetime:
    """Start of the first chart slot.

    ``chart.start`` is the exact sunrise (e.g. 04:53:58); the slot that contains it
    starts earlier (04:45) and belongs to the window.
    """
    if chart.slot_datetimes:
        return chart.slot_datetimes[0]
    return chart.start


def matrix_indices_for_chart(
    matrix: list[dict],
    chart: UiChartWindow,
) -> list[int]:
    indices: list[int] = []
    first_slot = _first_chart_slot(chart)
    for index, row in enumerate(matrix):
        slot = _row_slot(row)
        if slot is None:
            continue
        if first_slot <= slot <= chart.end:
            indices.append(index)
    return indices


def _empty_chart_row(slot: datetime) -> dict:
    return {
        "slot_datetime": slot,
        "Uhrzeit": slot.strftime("%d.%m. %H:%M"),
        "Strompreis (Cent/kWh)": None,
        "Einspeisevergütung (Cent/kWh)": None,
        "Preis extrapoliert": False,
        "PV-Prognose (kW)": 0.0,
        "Verbrauch-Prognose (kW)": 0.0,
        "Geplante Batterie-Aktion (kW)": 0.0,
        "Netzbezug (kW)": 0.0,
        "Simulierter SoC (%)": None,
        "Steuerbefehl": "",
    }


def align_rows_to_chart_slots(
    sim_rows: list[dict],
    chart: UiChartWindow,
) -> list[dict]:
    by_slot: dict[datetime, dict] = {}
    by_hour: dict[datetime, dict] = {}
    for row in sim_rows:
        slot = _row_slot(row)
        if slot is None:
            continue
        by_slot[_instant(slot)] = row
        by_hour[_instant(normalize_hour_slot(slot))] = row
    aligned: list[dict] = []
    for slot in chart.slot_datetimes:
        if _instant(slot) in by_slot:
            aligned.append(_quarter_row_from_milp(by_slot[_instant(slot)], slot))
            continue
        hour = _instant(normalize_hour_slot(slot))
        if hour in by_hour:
            # Stamp chart slot (ZoneInfo); never keep matrix ISO strings.
            aligned.append(_quarter_row_from_milp(by_hour[hour], slot))
        else:
            aligned.append(_empty_chart_row(slot))
    return aligned


def _hourly_tail_rows(
    sim_rows: list[dict],
    chart: UiChartWindow,
    from_slot: datetime,
) -> tuple[list[dict], tuple[datetime, ...]]:
    aligned = align_rows_to_chart_slots(sim_rows, chart)
    tail_rows: list[dict] = []
    tail_slots: list[datetime] = []
    for slot, row in zip(chart.slot_datetimes, aligned):
        if slot >= from_slot:
            tail_rows.append(row)
            tail_slots.append(slot)
    return tail_rows, tuple(tail_slots)


def _milp_row_for_hour(sim_rows: list[dict], hour_start: datetime) -> dict:
    for row in sim_rows:
        slot = _row_slot(row)
        if slot is not None and _instant(slot) == _instant(hour_start):
            return row
    return _empty_chart_row(hour_start)


def _milp_row_for_quarter_slot(
    sim_rows: list[dict],
    slot: datetime,
    hour_start: datetime,
) -> dict:
    """Prefer exact QH MILP row; fall back to hour-start for legacy hourly matrices."""
    for row in sim_rows:
        row_slot = _row_slot(row)
        if row_slot is not None and _instant(row_slot) == _instant(slot):
            return row
    return _milp_row_for_hour(sim_rows, hour_start)


def _quarter_row_from_milp(milp_row: dict, slot: datetime) -> dict:
    """Copy MILP payload onto ``slot`` — always replace ISO-string slot_datetime."""
    row = dict(milp_row)
    row["slot_datetime"] = slot
    row["Uhrzeit"] = slot.strftime("%d.%m. %H:%M")
    return row


def _milp_tail_rows(
    chart_context: LiveChartContext,
    sim_rows: list[dict],
    history_end_exclusive: datetime,
) -> tuple[list[dict], tuple[datetime, ...], tuple[str, ...]]:
    """MILP-Zeilen ab history_end_exclusive (1h oder 15-min in laufender Stunde ab x:15)."""
    chart = chart_context.chart_window
    now = chart_context.now
    hour_start = normalize_hour_slot(now)
    next_hour = hour_start + timedelta(hours=1)

    if now.minute < 15:
        rows, slots = _hourly_tail_rows(sim_rows, chart, history_end_exclusive)
        return rows, slots, tuple(SLOT_MILP for _ in rows)

    tail_rows: list[dict] = []
    tail_slots: list[datetime] = []
    if history_end_exclusive < next_hour:
        for slot in quarter_hour_slots_between(history_end_exclusive, next_hour):
            if slot > chart.end:
                break
            milp_row = _milp_row_for_quarter_slot(sim_rows, slot, hour_start)
            tail_rows.append(_quarter_row_from_milp(milp_row, slot))
            tail_slots.append(slot)

    if next_hour <= chart.end:
        hourly_rows, hourly_slots = _hourly_tail_rows(sim_rows, chart, next_hour)
        tail_rows.extend(hourly_rows)
        tail_slots.extend(hourly_slots)

    return tail_rows, tuple(tail_slots), tuple(SLOT_MILP for _ in tail_rows)


def _history_gap_notice(result: ChartHistoryResult | None) -> str | None:
    if result is None or not result.rows:
        return None
    if not result.missing_slot_count:
        return None
    return f"{result.missing_slot_count} Viertelstunden-Slots ohne Log-Daten"


def _display_deviation_events(
    history: ChartHistoryResult | None,
    history_slot_count: int,
    total_slot_count: int,
) -> tuple[tuple[DeviationEvent, ...], ...]:
    """Historie-Events + leere Tuples für MILP/neutral/grün."""
    if history is None or history_slot_count <= 0:
        return empty_deviation_series(total_slot_count)
    history_events = history.slot_deviation_events
    if len(history_events) != history_slot_count:
        return empty_deviation_series(total_slot_count)
    tail = empty_deviation_series(total_slot_count - history_slot_count)
    return history_events + tail


def _milp_only_context(
    chart: UiChartWindow,
    rows_input: list[dict],
) -> ChartDisplayContext:
    """Segment SA₁→SA₂: ausschließlich MILP-Zeilen auf den Chart-Slots."""
    hourly_rows = align_rows_to_chart_slots(rows_input, chart)
    return ChartDisplayContext(
        rows=hourly_rows,
        slot_datetimes=chart.slot_datetimes,
        slot_qualities=tuple(SLOT_MILP for _ in hourly_rows),
        history_slot_count=0,
        history_result=None,
        gap_notice=None,
        history_only=False,
        slot_deviation_events=empty_deviation_series(len(hourly_rows)),
    )


def _history_only_end_exclusive(chart: UiChartWindow) -> datetime:
    if chart.slot_datetimes:
        return chart.slot_datetimes[-1] + timedelta(minutes=15)
    return chart.end


def _history_only_context(chart: UiChartWindow) -> ChartDisplayContext:
    """Vergangener SA-Zyklus: ausschließlich Produktiv-Log."""
    # Same slots as the chart window: up to and including the slot that holds chart.end.
    history = build_chart_history(chart.start, _history_only_end_exclusive(chart))
    return ChartDisplayContext(
        rows=history.rows,
        slot_datetimes=history.slot_starts,
        slot_qualities=history.slot_qualities,
        history_slot_count=len(history.rows),
        history_result=history,
        gap_notice=_history_gap_notice(history),
        history_only=True,
        slot_deviation_events=history.slot_deviation_events,
    )


def _milp_tail_context(
    chart_context: LiveChartContext,
    rows_input: list[dict],
    history_end: datetime,
) -> ChartDisplayContext:
    """Live-Segment ohne Log-Historie: nur der MILP-Tail."""
    milp_rows, milp_slots, milp_qualities = _milp_tail_rows(
        chart_context, rows_input, history_end
    )
    return ChartDisplayContext(
        rows=milp_rows,
        slot_datetimes=milp_slots,
        slot_qualities=milp_qualities,
        history_slot_count=0,
        history_result=None,
        gap_notice=None,
        history_only=False,
        slot_deviation_events=empty_deviation_series(len(milp_rows)),
    )


def _mixed_history_milp_context(
    chart_context: LiveChartContext,
    rows_input: list[dict],
    history_end: datetime,
) -> ChartDisplayContext:
    """Live-Segment: Produktiv-Log bis ``history_end``, danach MILP."""
    history = build_chart_history(chart_context.chart_window.start, history_end)
    milp_rows, milp_slots, milp_qualities = _milp_tail_rows(
        chart_context, rows_input, history_end
    )
    return ChartDisplayContext(
        rows=history.rows + milp_rows,
        slot_datetimes=history.slot_starts + milp_slots,
        slot_qualities=history.slot_qualities + milp_qualities,
        history_slot_count=len(history.rows),
        history_result=history,
        gap_notice=_history_gap_notice(history),
        history_only=False,
        slot_deviation_events=_display_deviation_events(
            history,
            len(history.rows),
            len(history.rows) + len(milp_rows),
        ),
    )


def build_chart_display_context(
    chart_context: LiveChartContext,
    sim_rows: list[dict] | None,
) -> ChartDisplayContext:
    """
    Mischt Produktiv-Log (15 min) mit MILP (1 h bzw. 15-min-Soll in laufender Stunde ab x:15).

    Segment SA₁→SA₂: nur MILP. Vergangene SA-Zyklen: nur Log.
    """
    chart = chart_context.chart_window
    rows_input = sim_rows or []

    if chart.span == "segment" and chart.segment_index == 1:
        return _milp_only_context(chart, rows_input)
    if not chart_uses_live_zones(chart, chart_context.now):
        return _history_only_context(chart)

    history_end = history_log_end_exclusive(chart_context.now, chart)
    if history_end <= chart.start:
        return _milp_tail_context(chart_context, rows_input, history_end)
    return _mixed_history_milp_context(chart_context, rows_input, history_end)


def align_rows_to_display_slots(
    sim_rows: list[dict],
    slot_datetimes: tuple[datetime, ...],
) -> list[dict]:
    """MILP-Zeilen auf beliebige Display-Slots (inkl. Viertelstunden) abbilden.

    A row for the exact slot wins; only without one does the row of the full hour fill
    the slot (hourly rows). Quarter-hour plans start at *Jetzt*, e.g. 18:15: looking up
    the hour alone found no 18:00 row and left 18:15-18:45 empty (gap in SoC BL Ziel).
    """
    by_slot: dict[datetime, dict] = {}
    for row in sim_rows:
        slot = _row_slot(row)
        if slot is not None:
            by_slot[_instant(slot)] = row
    aligned: list[dict] = []
    for slot in slot_datetimes:
        row = by_slot.get(_instant(slot))
        if row is None:
            row = by_slot.get(_instant(normalize_hour_slot(slot)))
        if row is not None:
            aligned.append(_quarter_row_from_milp(row, slot))
        else:
            aligned.append(_empty_chart_row(slot))
    return aligned


def _slot_durations(starts: list[datetime]) -> list[timedelta]:
    """Length of each slot = gap to the next start; the last one repeats the previous gap.

    A single slot is one quarter-hour (the MILP matrix and the log are quarter-hourly).
    """
    if not starts:
        return []
    if len(starts) == 1:
        return [timedelta(minutes=15)]
    gaps = [later - earlier for earlier, later in zip(starts, starts[1:])]
    return gaps + [gaps[-1]]


def _matrix_rows_on_axis(
    hourly_values: list[float], matrix: list[dict], chart: UiChartWindow
) -> list[tuple[datetime, float]]:
    rows: list[tuple[datetime, float]] = []
    first_slot = _first_chart_slot(chart)
    for index, row in enumerate(matrix):
        slot = _row_slot(row)
        if slot is None or not (first_slot <= slot <= chart.end):
            continue
        if index < len(hourly_values):
            rows.append((slot, float(hourly_values[index])))
    rows.sort(key=lambda item: item[0])
    return rows


def align_hourly_increments_to_display_slots(
    hourly_values: list[float],
    matrix: list[dict],
    chart: UiChartWindow,
    slot_datetimes: tuple[datetime, ...],
) -> list[float]:
    """Map per-row matrix increments (€ / kWh) onto the display slots, keeping the sum.

    Each matrix row covers ``[slot, next row slot)``. Its value is split evenly over the
    display slots that start inside that interval (display finer than the matrix, e.g. a
    legacy hourly matrix on quarter-hour slots); a row with no display slot starting
    inside it goes whole to the display slot that contains its start (display coarser
    than the matrix, e.g. four quarter-hour rows on one hourly slot). Rows outside the
    display axis are dropped, so Σ result = Σ of the rows that lie on the axis.
    """
    rows = _matrix_rows_on_axis(hourly_values, matrix, chart)
    display = list(slot_datetimes)
    display_ends = [
        start + length for start, length in zip(display, _slot_durations(display))
    ]
    row_lengths = _slot_durations([start for start, _ in rows])
    increments = [0.0] * len(display)
    for (row_start, value), length in zip(rows, row_lengths):
        row_end = row_start + length
        inside = [
            index for index, start in enumerate(display) if row_start <= start < row_end
        ]
        if inside:
            share = value / len(inside)
            for index in inside:
                increments[index] += share
            continue
        for index, start in enumerate(display):
            if start <= row_start < display_ends[index]:
                increments[index] += value
                break
    return increments


def _actual_slot_increments(
    display_ctx: ChartDisplayContext,
) -> tuple[list[float], list[float]]:
    """Pro-Slot-Ist-Inkremente aus dem Produktiv-Log (fehlende Slots = NaN)."""
    slot_count = len(display_ctx.slot_datetimes)
    cost = [float("nan")] * slot_count
    kwh = [float("nan")] * slot_count
    history = display_ctx.history_result
    if history is None or display_ctx.history_slot_count <= 0:
        return cost, kwh
    for index in range(display_ctx.history_slot_count):
        quality = display_ctx.slot_qualities[index]
        if quality == SLOT_PRESENT:
            cost[index] = history.slot_costs_euro[index]
            kwh[index] = history.slot_consumption_kwh[index]
    return cost, kwh


def _plan_kwh_after_window(
    source: dict,
    matrix: list[dict],
    chart: UiChartWindow,
) -> tuple[float, float]:
    """Plan energy of baseline and optimized after the window, up to the horizon end.

    Chart 2's consumption control is zero at the horizon end, also when the window
    (a phone's 24 h segment) ends before it.
    """
    baseline = source.get("hourly_matched_baseline_consumption_kwh") or []
    optimized = source.get("hourly_optimized_consumption_kwh") or []
    baseline_total = 0.0
    optimized_total = 0.0
    for index, row in enumerate(matrix):
        slot = _row_slot(row)
        if slot is None or slot <= chart.end:
            continue
        if index < len(baseline):
            baseline_total += float(baseline[index])
        if index < len(optimized):
            optimized_total += float(optimized[index])
    return baseline_total, optimized_total


def build_display_savings_series(
    display_ctx: ChartDisplayContext,
    savings_view: dict,
    matrix: list[dict],
    chart: UiChartWindow,
    *,
    savings_info: dict | None = None,
) -> dict:
    """Kosten-/Verbrauchs-Inkremente auf die gemischte Display-Achse abbilden."""
    slots = display_ctx.slot_datetimes
    view = dict(savings_view)
    matrix_source = savings_info if savings_info is not None else savings_view
    cost_keys = (
        "hourly_matched_baseline_cost_euro",
        "hourly_optimized_cost_euro",
        "hourly_savings_euro",
    )
    kwh_keys = (
        "hourly_matched_baseline_consumption_kwh",
        "hourly_optimized_consumption_kwh",
    )
    for key in cost_keys + kwh_keys:
        values = matrix_source.get(key) or []
        view[key] = align_hourly_increments_to_display_slots(
            values, matrix, chart, slots
        )
    soc_correction = matrix_source.get("hourly_soc_correction_euro")
    if soc_correction:
        view["hourly_soc_correction_euro"] = align_hourly_increments_to_display_slots(
            soc_correction, matrix, chart, slots
        )
    else:
        view.pop("hourly_soc_correction_euro", None)
    baseline_after, optimized_after = _plan_kwh_after_window(matrix_source, matrix, chart)
    view["hourly_matched_baseline_consumption_after_window_kwh"] = baseline_after
    view["hourly_optimized_consumption_after_window_kwh"] = optimized_after
    actual_cost, actual_kwh = _actual_slot_increments(display_ctx)
    view["slot_actual_cost_euro"] = actual_cost
    view["slot_actual_consumption_kwh"] = actual_kwh
    view["ledger_savings"] = load_ledger_chart_savings(
        slots,
        display_ctx.history_slot_count,
        window_start=chart.start,
        window_end=chart.end,
    )
    return view


def align_hourly_values_to_chart_slots(
    values: list,
    matrix: list[dict],
    chart: UiChartWindow,
    *,
    fill: float = 0.0,
) -> list:
    """Stundenwerte auf chart.slot_datetimes abbilden (fehlende Slots mit fill)."""
    by_slot: dict[datetime, object] = {}
    first_slot = _first_chart_slot(chart)
    for index, row in enumerate(matrix):
        slot = _row_slot(row)
        if slot is None or not (first_slot <= slot <= chart.end):
            continue
        if index < len(values):
            by_slot[_instant(slot)] = values[index]
    return [by_slot.get(_instant(slot), fill) for slot in chart.slot_datetimes]


def savings_view_for_chart(
    savings_info: dict,
    matrix: list[dict],
    chart: UiChartWindow,
) -> dict:
    """Stunden-Inkremente auf das Chart-Segment abbilden; Horizont-Summen im Dict unverändert."""
    if not matrix_indices_for_chart(matrix, chart):
        return savings_info

    def _pick(key: str) -> list:
        values = savings_info.get(key) or []
        return align_hourly_values_to_chart_slots(values, matrix, chart)

    view = dict(savings_info)
    view["hourly_matched_baseline_cost_euro"] = _pick("hourly_matched_baseline_cost_euro")
    view["hourly_optimized_cost_euro"] = _pick("hourly_optimized_cost_euro")
    view["hourly_savings_euro"] = _pick("hourly_savings_euro")
    view["hourly_matched_baseline_consumption_kwh"] = _pick(
        "hourly_matched_baseline_consumption_kwh"
    )
    view["hourly_optimized_consumption_kwh"] = _pick("hourly_optimized_consumption_kwh")
    return view


def chart_window_label(chart: UiChartWindow) -> str:
    return (
        f"{chart.start.strftime('%d.%m.%Y %H:%M')} – "
        f"{chart.end.strftime('%d.%m.%Y %H:%M')}"
    )


def segment_navigation_label(
    chart: UiChartWindow,
    *,
    cycle_offset: int,
    segment_index: int,
) -> str:
    if chart.span == "full":
        prefix = "SA₀→SA₂ (Live)" if cycle_offset == 0 else "SA₀→SA₂"
    elif segment_index == 0:
        prefix = "SA₀→SA₁ (Live)" if cycle_offset == 0 else "SA₀→SA₁"
    else:
        prefix = "SA₁→SA₂ (Vorausschau)"
    return f"{prefix} · {chart_window_label(chart)}"


def s2_chart_header_label(chart_context: LiveChartContext) -> str:
    """Streamlit-Überschrift für Chart 1 (Segment + optional Zyklus-Hinweis)."""
    label = segment_navigation_label(
        chart_context.chart_window,
        cycle_offset=chart_context.cycle_offset,
        segment_index=chart_context.segment_index,
    )
    if chart_context.cycle_offset > 0:
        label += f" · {chart_context.cycle_offset} Zyklus/Zyklen zurück"
    return label
