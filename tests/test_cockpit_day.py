"""Day axis of the Cockpit card „So plant Earnie“ (P6): model and figure."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ui import cockpit_cards as cards
from ui import cockpit_day as day
from ui.cockpit_status import NO_PLAN_MISSING, PlanSlot, StatusFacts

TZ = timezone(timedelta(hours=1))
START = datetime(2026, 12, 14, 13, 0, tzinfo=TZ)
NOW = START + timedelta(minutes=5)


def _slot(i: int, **kw) -> PlanSlot:
    values = dict(
        start=START + timedelta(minutes=15 * i), price_ct=20.0 + i % 3, feed_in_ct=8.0,
        pv_kw=1.0, load_kw=0.5, battery_kw=0.0, grid_kw=0.5, battery_command="",
        ev_kw=0.0, heat_kw=0.0,
    )
    values.update(kw)
    return PlanSlot(**values)


def _facts(slots, *, no_plan=None) -> StatusFacts:
    return StatusFacts(now=NOW, connected=True, absent=False, no_plan=no_plan, slots=tuple(slots))


def _axis(slots, **kw):
    flags = {"has_battery": False, "has_ev": False, "has_heat": False}
    flags.update(kw)
    return day.day_axis(_facts(slots), **flags)


def test_axis_covers_24_hours_and_marks_devices():
    slots = [_slot(i, battery_kw=2.0 if i < 4 else (-1.0 if 10 <= i < 12 else 0.0),
                   ev_kw=7.0 if 40 <= i < 44 else 0.0) for i in range(140)]
    axis = _axis(slots)
    assert len(axis.starts) == 96
    assert axis.battery[0] == cards.BATTERY_CHARGE and axis.battery[10] == cards.BATTERY_DISCHARGE
    assert axis.ev_on[40] and not axis.ev_on[39]
    assert axis.rows == (day.ROW_SUN, day.ROW_PRICE, day.ROW_BATTERY, day.ROW_EV)  # used by the plan


def test_rows_follow_the_devices():
    quiet = [_slot(i) for i in range(96)]
    assert _axis(quiet).rows == (day.ROW_SUN, day.ROW_PRICE)
    assert _axis(quiet, has_battery=True, has_ev=True, has_heat=True).rows == (
        day.ROW_SUN, day.ROW_PRICE, day.ROW_BATTERY, day.ROW_EV, day.ROW_HEAT,
    )


def test_ready_markers_only_inside_the_day():
    quiet = [_slot(i) for i in range(96)]
    inside = day.ready_marker(START + timedelta(hours=18), 80.0, NOW)
    outside = day.ready_marker(START + timedelta(hours=30), None, NOW)
    axis = _axis(quiet, has_ev=True, ready_markers=(inside, outside))
    assert axis.ready_markers == (inside,)
    assert inside.label == "⏰ 7:00 · 80 %"
    assert outside.label == "⏰ 19:00"


def test_no_axis_without_plan():
    assert day.day_axis(_facts([], no_plan=NO_PLAN_MISSING), has_battery=True, has_ev=True,
                        has_heat=True) is None


def test_figure_has_one_trace_per_row_and_the_markers():
    slots = [_slot(i, battery_kw=1.0, ev_kw=7.0 if i > 50 else 0.0) for i in range(96)]
    marker = day.ready_marker(START + timedelta(hours=18), 80.0, NOW)
    axis = _axis(slots, has_battery=True, has_ev=True, has_heat=True, ready_markers=(marker,))
    fig = day.day_figure(axis, NOW)
    assert [t.name for t in fig.data] == ["Sonne", "Preis", "Batterie", "Auto lädt", "Wärmepumpe"]
    assert [a.text for a in fig.layout.annotations] == ["⏰ 7:00 · 80 %"]
    price = fig.data[1]
    assert len(price.marker.color) == 96
    heat = fig.data[4]
    assert set(heat.marker.color) == {"rgba(0,0,0,0)"}  # no heat in the plan: an empty band


def test_price_row_flat_price_is_one_band():
    """Review bug (also on the day axis): a fixed price was drawn as 24 h „teuer“."""
    axis = _axis([_slot(i, price_ct=30.0) for i in range(96)])
    assert set(axis.price_band) == {cards.PRICE_MID}


def test_ready_marker_sits_at_the_local_clock_time():
    """Review nit: the marker kept the deadline's own offset; Plotly ignores offsets, so a
    deadline in UTC was drawn an hour off."""
    utc = (START + timedelta(hours=18)).astimezone(timezone.utc)
    marker = day.ready_marker(utc, None, NOW)
    assert marker.when.utcoffset() == NOW.utcoffset()
    assert marker.when == utc
