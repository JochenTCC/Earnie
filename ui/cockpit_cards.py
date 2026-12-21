"""Card contents of the Cockpit prototype A „Auf einen Blick“ (epic Cockpit, phase P5).

Pure functions, no Streamlit and no I/O, like ``ui.cockpit_status``: they read the plan
slots of ``StatusFacts`` (from the current slot on) and live values the page passes in.

- ``next_steps``: the next changes in the plan („17 Uhr 🔋 versorgt das Haus“).
- ``price_view``: price now, cheapest two hours of the coming day, a strip in thirds.
- ``pv_days``: planned sun energy for the rest of today and for tomorrow.
- ``ev_reach_km``: estimated reach from SoC and capacity with a fixed consumption.

Wording as in the status sentence: plain words, prices in ct, times of day. Only the PV
energy shows kWh, as planned amounts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from ui.cockpit_status import PRICE_DIFF_CT, SLOT, PlanSlot, StatusFacts, _ct, _time

# Placeholder until a house profile field per EV exists: kWh per 100 km (shown with „ca.“).
EV_CONSUMPTION_KWH_PER_100KM = 18.0
NEXT_STEPS_LOOKAHEAD = timedelta(hours=24)
PRICE_DAY = timedelta(hours=24)
CHEAP_WINDOW = timedelta(hours=2)
_ACTIVE_KW = 0.1  # below this a device counts as idle (same order as the status rules)

BATTERY_CHARGE = "charge"
BATTERY_DISCHARGE = "discharge"
BATTERY_IDLE = "idle"
PRICE_LOW, PRICE_MID, PRICE_HIGH = "low", "mid", "high"


# --- next steps -----------------------------------------------------------------------------


def battery_mode(slot: PlanSlot) -> str:
    if slot.battery_kw > _ACTIVE_KW:
        return BATTERY_CHARGE
    if slot.battery_kw < -_ACTIVE_KW:
        return BATTERY_DISCHARGE
    return BATTERY_IDLE


def _battery_text(slot: PlanSlot) -> str | None:
    mode = battery_mode(slot)
    if mode == BATTERY_CHARGE:
        if slot.grid_kw > _ACTIVE_KW:
            return f"🔋 lädt günstig aus dem Netz ({_ct(slot.price_ct)})"
        return "🔋 lädt mit Sonnenstrom"
    if mode == BATTERY_DISCHARGE:
        return "🔋 versorgt das Haus"
    return None


@dataclass(frozen=True)
class NextStep:
    start: datetime
    text: str


def _slot_state(slot: PlanSlot) -> tuple[str, bool, bool]:
    return battery_mode(slot), slot.ev_kw > _ACTIVE_KW, slot.heat_kw > _ACTIVE_KW


def _changes(prev: PlanSlot, slot: PlanSlot) -> list[str]:
    """What starts in ``slot`` compared with ``prev``; ends are not listed."""
    old_battery, old_ev, old_heat = _slot_state(prev)
    battery, ev, heat = _slot_state(slot)
    texts: list[str] = []
    if battery != old_battery:
        text = _battery_text(slot)
        if text:
            texts.append(text)
    if ev and not old_ev:
        texts.append("🚗 lädt")
    if heat and not old_heat:
        texts.append("♨️ Wärmepumpe heizt")
    return texts


def next_steps(facts: StatusFacts, *, limit: int = 3) -> list[NextStep]:
    """The next ``limit`` starts within ``NEXT_STEPS_LOOKAHEAD``; empty without a plan."""
    if facts.no_plan or not facts.slots:
        return []
    end = facts.slots[0].start + NEXT_STEPS_LOOKAHEAD
    steps: list[NextStep] = []
    for prev, slot in zip(facts.slots, facts.slots[1:]):
        if slot.start >= end:
            break
        steps.extend(NextStep(slot.start, text) for text in _changes(prev, slot))
        if len(steps) >= limit:
            break
    return steps[:limit]


def step_label(step: NextStep, now: datetime) -> str:
    return f"{_time(step.start, now)} · {step.text}"


# --- prices ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class PriceView:
    now_ct: float
    cheapest_start: datetime | None  # start of the cheapest two hours, None if too few slots
    cheapest_avg_ct: float | None
    strip: tuple[tuple[datetime, float, str], ...]  # (start, ct, PRICE_LOW / MID / HIGH)


def price_is_flat(prices: list[float]) -> bool:
    """Fixed price (or nearly): no cheap or expensive hours to show."""
    return max(prices) - min(prices) < PRICE_DIFF_CT


def price_bands(prices: list[float]) -> list[str]:
    """Thirds of the prices: cheap / middle / expensive.

    A flat price is all middle. The lowest price is always cheap and the highest always
    expensive, so with a two-tier tariff the low tariff is green even when it fills more
    than a third of the day.
    """
    if price_is_flat(prices):
        return [PRICE_MID] * len(prices)
    ordered = sorted(prices)
    n = len(ordered)
    low_cut, high_cut = ordered[n // 3], ordered[(2 * n) // 3]
    lowest, highest = ordered[0], ordered[-1]

    def band(price: float) -> str:
        if price == lowest or price < low_cut:
            return PRICE_LOW
        if price == highest or price >= high_cut:
            return PRICE_HIGH
        return PRICE_MID

    return [band(p) for p in prices]


def _cheapest_window(slots: list[PlanSlot]) -> tuple[datetime, float] | None:
    width = int(CHEAP_WINDOW / SLOT)
    if len(slots) < width:
        return None
    best: tuple[datetime, float] | None = None
    for i in range(len(slots) - width + 1):
        avg = sum(s.price_ct for s in slots[i : i + width]) / width
        if best is None or avg < best[1]:
            best = (slots[i].start, avg)
    return best


def price_view(facts: StatusFacts) -> PriceView | None:
    """Prices of the coming ``PRICE_DAY`` from the plan; ``None`` without a plan."""
    if facts.no_plan or not facts.slots:
        return None
    end = facts.slots[0].start + PRICE_DAY
    day = [s for s in facts.slots if s.start < end]
    prices = [s.price_ct for s in day]
    strip = tuple((s.start, s.price_ct, band) for s, band in zip(day, price_bands(prices)))
    cheapest = None if price_is_flat(prices) else _cheapest_window(day)
    return PriceView(
        now_ct=day[0].price_ct,
        cheapest_start=cheapest[0] if cheapest else None,
        cheapest_avg_ct=cheapest[1] if cheapest else None,
        strip=strip,
    )


@dataclass(frozen=True)
class GridPrices:
    """Prices of the current slot in ct/kWh with their band; good for the user is ``PRICE_LOW``."""

    buy_ct: float  # with grid fee and VAT, as in the plan
    buy_band: str
    sell_ct: float | None  # None: the plan carries no feed-in price
    sell_band: str


def grid_prices(facts: StatusFacts) -> GridPrices | None:
    """Buying and selling now, rated against the coming ``PRICE_DAY``; ``None`` without a plan."""
    if facts.no_plan or not facts.slots:
        return None
    now_slot = facts.slots[0]
    day = [s for s in facts.slots if s.start < now_slot.start + PRICE_DAY]
    sell_ct = now_slot.feed_in_ct
    sell_band = PRICE_MID
    if sell_ct is not None:
        # A high feed-in price is the good one, so rate the negated prices.
        sell_band = price_bands([-s.feed_in_ct for s in day if s.feed_in_ct is not None])[0]
        if sell_ct < 0:
            sell_band = PRICE_HIGH  # selling costs money
    return GridPrices(
        buy_ct=now_slot.price_ct,
        buy_band=price_bands([s.price_ct for s in day])[0],
        sell_ct=sell_ct,
        sell_band=sell_band,
    )


def price_line(view: PriceView, now: datetime) -> str:
    text = f"Jetzt {_ct(view.now_ct)}"
    if view.cheapest_start is not None and view.cheapest_avg_ct is not None:
        end = view.cheapest_start + CHEAP_WINDOW
        text += (
            f" · am günstigsten {_time(view.cheapest_start, now)} bis {_time(end, now)}"
            f" (ca. {_ct(view.cheapest_avg_ct)})"
        )
    return text


# --- sun ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PvDays:
    today_rest_kwh: float
    tomorrow_kwh: float | None  # None when the plan does not cover all of tomorrow


def pv_days(facts: StatusFacts) -> PvDays | None:
    if facts.no_plan or not facts.slots:
        return None
    today = facts.now.date()
    tomorrow = today + timedelta(days=1)
    hours = SLOT.total_seconds() / 3600.0
    today_kwh = sum(s.pv_kw for s in facts.slots if s.start.date() == today) * hours
    tomorrow_slots = [s for s in facts.slots if s.start.date() == tomorrow]
    full_day = len(tomorrow_slots) >= int(timedelta(days=1) / SLOT) - 4  # DST days: 92 slots
    tomorrow_kwh = sum(s.pv_kw for s in tomorrow_slots) * hours if full_day else None
    return PvDays(today_rest_kwh=today_kwh, tomorrow_kwh=tomorrow_kwh)


# --- EV ------------------------------------------------------------------------------------


def ev_reach_km(soc_percent: float | None, capacity_kwh: float | None) -> int | None:
    """Estimated reach, rounded to 10 km; ``None`` without SoC or capacity."""
    if soc_percent is None or not capacity_kwh or capacity_kwh <= 0:
        return None
    energy = max(0.0, min(100.0, float(soc_percent))) / 100.0 * float(capacity_kwh)
    return int(round(energy / EV_CONSUMPTION_KWH_PER_100KM * 100.0 / 10.0)) * 10


# --- live flow ------------------------------------------------------------------------------
