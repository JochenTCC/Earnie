"""Card contents of Cockpit prototype A (P5): next steps, prices, sun, reach, flow."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ui import cockpit_cards as cards
from ui.cockpit_status import NO_PLAN_MISSING, PlanSlot, StatusFacts

TZ = timezone(timedelta(hours=1))
START = datetime(2026, 12, 14, 13, 0, tzinfo=TZ)
NOW = START + timedelta(minutes=5)


def _slot(i: int, **kw) -> PlanSlot:
    values = dict(
        start=START + timedelta(minutes=15 * i), price_ct=20.0, feed_in_ct=8.0, pv_kw=0.0,
        load_kw=0.5, battery_kw=0.0, grid_kw=0.5, battery_command="", ev_kw=0.0, heat_kw=0.0,
    )
    values.update(kw)
    return PlanSlot(**values)


def _facts(slots, *, no_plan=None) -> StatusFacts:
    return StatusFacts(now=NOW, connected=True, absent=False, no_plan=no_plan, slots=tuple(slots))


def _plan(n: int = 96, **changes: dict) -> list[PlanSlot]:
    """``n`` quiet slots; ``changes`` maps "i" or "i-j" (inclusive) to slot values."""
    over: dict[int, dict] = {}
    for key, values in changes.items():
        lo, _, hi = key.lstrip("s").partition("_")
        for i in range(int(lo), int(hi or lo) + 1):
            over[i] = values
    return [_slot(i, **over.get(i, {})) for i in range(n)]


# --- next steps -----------------------------------------------------------------------------


def test_next_steps_list_starts_in_order():
    slots = _plan(s4_7={"battery_kw": 2.0, "pv_kw": 3.0, "grid_kw": 0.0},
                  s16_20={"battery_kw": -1.0}, s40_44={"ev_kw": 7.0})
    steps = cards.next_steps(_facts(slots))
    assert [cards.step_label(s, NOW) for s in steps] == [
        "14 Uhr · 🔋 lädt mit Sonnenstrom",
        "17 Uhr · 🔋 versorgt das Haus",
        "23 Uhr · 🚗 lädt",
    ]


def test_next_steps_grid_charge_names_the_price_and_is_limited():
    slots = _plan(s1={"battery_kw": 2.0, "grid_kw": 2.5, "price_ct": 12.4},
                  s3={"heat_kw": 2.0}, s5={"ev_kw": 7.0}, s7={"battery_kw": -1.0})
    steps = cards.next_steps(_facts(slots), limit=3)
    assert [s.text for s in steps] == [
        "🔋 lädt günstig aus dem Netz (12 ct)", "♨️ Wärmepumpe heizt", "🚗 lädt",
    ]


def test_next_steps_ignore_ends_and_the_far_future():
    slots = _plan(n=120, s0_3={"ev_kw": 7.0}, s100={"battery_kw": -1.0})
    assert cards.next_steps(_facts(slots)) == []  # EV stops (not listed); slot 100 > 24 h


def test_next_steps_without_plan_are_empty():
    assert cards.next_steps(_facts([], no_plan=NO_PLAN_MISSING)) == []


# --- prices ---------------------------------------------------------------------------------


def test_price_view_thirds_and_cheapest_two_hours():
    prices = [30.0] * 96
    for i in range(20, 28):
        prices[i] = 10.0  # 18:00–20:00
    prices[60] = 9.0  # a single cheap slot does not beat two cheap hours
    slots = [_slot(i, price_ct=p) for i, p in enumerate(prices)]
    view = cards.price_view(_facts(slots))
    assert view.now_ct == 30.0
    assert view.cheapest_start == START + timedelta(hours=5)
    assert view.cheapest_avg_ct == pytest.approx(10.0)
    assert len(view.strip) == 96
    assert {band for _s, p, band in view.strip if p <= 10.0} == {cards.PRICE_LOW}
    assert cards.price_line(view, NOW) == "Jetzt 30 ct · am günstigsten 18 Uhr bis 20 Uhr (ca. 10 ct)"


def test_price_view_uses_only_the_coming_day_and_names_tomorrow():
    prices = [30.0] * 120
    prices[100:108] = [5.0] * 8  # beyond 24 h: not considered
    prices[44:52] = [15.0] * 8  # 00:00–02:00 tomorrow
    view = cards.price_view(_facts([_slot(i, price_ct=p) for i, p in enumerate(prices)]))
    assert len(view.strip) == 96
    assert "morgen 0 Uhr bis morgen 2 Uhr" in cards.price_line(view, NOW)


def test_price_view_flat_price_is_neither_cheap_nor_expensive():
    """Review bug: a fixed price showed 24 h of red („teuer“) and a „cheapest“ window."""
    view = cards.price_view(_facts([_slot(i, price_ct=30.0) for i in range(96)]))
    assert {band for _start, _ct, band in view.strip} == {cards.PRICE_MID}
    assert view.cheapest_start is None
    assert cards.price_line(view, NOW) == "Jetzt 30 ct"


def test_price_view_two_tariffs_low_tariff_is_cheap():
    """Review bug: with 2/3 low tariff the low price showed yellow („mittel“), never green."""
    prices = [20.0] * 64 + [30.0] * 32
    view = cards.price_view(_facts([_slot(i, price_ct=p) for i, p in enumerate(prices)]))
    bands = {ct: band for _start, ct, band in view.strip}
    assert bands == {20.0: cards.PRICE_LOW, 30.0: cards.PRICE_HIGH}


def test_price_view_too_short_for_a_window():
    view = cards.price_view(_facts(_plan(n=4)))
    assert view.cheapest_start is None
    assert cards.price_line(view, NOW) == "Jetzt 20 ct"


def test_price_view_without_plan():
    assert cards.price_view(_facts([], no_plan=NO_PLAN_MISSING)) is None


# --- sun ------------------------------------------------------------------------------------


def test_pv_days_rest_of_today_and_full_tomorrow():
    # 13:00 today + 140 slots = until 00:00 the day after tomorrow (44 today, 96 tomorrow)
    slots = [_slot(i, pv_kw=2.0) for i in range(140)]
    sun = cards.pv_days(_facts(slots))
    assert sun.today_rest_kwh == pytest.approx(44 * 0.5)
    assert sun.tomorrow_kwh == pytest.approx(96 * 0.5)


def test_pv_days_tomorrow_open_when_plan_ends_early():
    sun = cards.pv_days(_facts([_slot(i, pv_kw=1.0) for i in range(60)]))
    assert sun.tomorrow_kwh is None


# --- EV and flow ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("soc", "capacity", "km"),
    [(50.0, 40.0, 110), (100.0, 77.0, 430), (0.0, 40.0, 0), (None, 40.0, None), (50.0, None, None),
     (120.0, 40.0, 220)],
)
def test_ev_reach(soc, capacity, km):
    assert cards.ev_reach_km(soc, capacity) == km


# --- grid prices ----------------------------------------------------------------------------


def test_grid_prices_rate_a_high_feed_in_price_as_good():
    slots = _plan(s0={"price_ct": 34.0, "feed_in_ct": 15.0}, s4_40={"price_ct": 12.0, "feed_in_ct": 2.0})
    prices = cards.grid_prices(_facts(slots))
    assert prices == cards.GridPrices(34.0, cards.PRICE_HIGH, 15.0, cards.PRICE_LOW)


def test_grid_prices_with_fixed_prices_are_all_middle():
    prices = cards.grid_prices(_facts(_plan()))
    assert (prices.buy_band, prices.sell_band) == (cards.PRICE_MID, cards.PRICE_MID)


def test_grid_prices_selling_below_zero_is_bad_and_a_missing_one_stays_missing():
    assert cards.grid_prices(_facts(_plan(s0_95={"feed_in_ct": -1.0}))).sell_band == cards.PRICE_HIGH
    assert cards.grid_prices(_facts(_plan(s0={"feed_in_ct": None}))).sell_ct is None


def test_grid_prices_need_a_plan():
    assert cards.grid_prices(_facts([], no_plan=NO_PLAN_MISSING)) is None
