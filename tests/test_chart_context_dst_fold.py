"""Chart 1 lookups on the autumn DST night (review 2026-11-28, ``ui`` 15).

Chart slots carry fixed offsets (``quarter_hour_grid``), plan rows are aligned to the
planning ``ZoneInfo``. Python never treats an aware time in a fold as equal to one in
another zone, and ``ZoneInfo`` keys ignore ``fold`` in hashing, so both passes of
02:00-02:45 collided and the chart slots of 01:00-04:00 came back empty.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from optimizer.slot_duration import quarter_hour_grid
from ui import chart_context as cc

TZ = ZoneInfo("Europe/Vienna")
# 2026-10-25 01:00+02:00 .. 04:00+01:00: 16 quarter-hours, 02:00-02:45 twice.
_START = datetime(2026, 10, 24, 23, 0, tzinfo=timezone.utc)
_END = datetime(2026, 10, 25, 3, 0, tzinfo=timezone.utc)


def _chart_slots() -> list[datetime]:
    return quarter_hour_grid(
        _START, _END, step=timedelta(minutes=15), include_end=False, zone=TZ
    )


def _plan_rows(slots: list[datetime]) -> list[dict]:
    # Matrix rows carry ISO strings with the offset of their instant.
    return [
        {"slot_datetime": slot.isoformat(), "Simulierter SoC (%)": float(index)}
        for index, slot in enumerate(slots)
    ]


def _chart(slots: list[datetime]) -> SimpleNamespace:
    return SimpleNamespace(slot_datetimes=tuple(slots), start=slots[0], end=slots[-1])


def test_grid_has_sixteen_slots_with_the_repeated_hour():
    slots = _chart_slots()

    assert len(slots) == 16
    assert [s.strftime("%H:%M%z") for s in slots[4:12]] == [
        "02:00+0200", "02:15+0200", "02:30+0200", "02:45+0200",
        "02:00+0100", "02:15+0100", "02:30+0100", "02:45+0100",
    ]


def test_align_rows_to_chart_slots_keeps_both_passes_of_the_repeated_hour():
    slots = _chart_slots()

    aligned = cc.align_rows_to_chart_slots(_plan_rows(slots), _chart(slots))

    assert [row["Simulierter SoC (%)"] for row in aligned] == [float(i) for i in range(16)]


def test_align_rows_to_display_slots_keeps_both_passes_of_the_repeated_hour():
    slots = _chart_slots()

    aligned = cc.align_rows_to_display_slots(_plan_rows(slots), tuple(slots))

    assert [row["Simulierter SoC (%)"] for row in aligned] == [float(i) for i in range(16)]


def test_align_hourly_values_maps_every_slot_of_the_night():
    slots = _chart_slots()
    values = [float(i) for i in range(16)]

    aligned = cc.align_hourly_values_to_chart_slots(
        values, _plan_rows(slots), _chart(slots), fill=-1.0
    )

    assert aligned == values


def test_milp_row_lookup_finds_the_second_pass():
    slots = _chart_slots()
    rows = _plan_rows(slots)
    second_pass = slots[9]  # 02:15+01:00

    row = cc._milp_row_for_quarter_slot(rows, second_pass, second_pass.replace(minute=0))

    assert row["Simulierter SoC (%)"] == 9.0
