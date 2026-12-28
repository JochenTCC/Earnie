"""Prices as one run plans with them, for the tests of the MQTT price topics."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from data.planned_prices import TariffPrices, day_slots, planned_tariff_prices
from data.price_capture import capture_prices
from data.tared_slot_prices import price_points, pricing_reference
from house_config.netznutzung import default_netznutzung_config

CONFIG = Path(__file__).resolve().parents[1] / "share" / "config"
VIENNA = ZoneInfo("Europe/Vienna")
NOON = datetime(2026, 7, 14, 12, 0, 4, tzinfo=VIENNA)
QUARTER_HOURLY = ("at_vkw_strom_dynamisch", "at_vkw_pv_dynamisch")
HOURLY = ("awattar_at", "dynamic_epex")
FIXED = ("at_vkw_strom_einfach", "at_verbund_v_strom_sonneneinspeisung_fix")


def reference(tariffs: tuple[str, str]) -> dict:
    """Pricing reference of a house in Vorarlberg with the two tariffs."""
    return pricing_reference(
        tariffs_path=str(CONFIG / "tariffs.json"),
        grid_fees_path=str(CONFIG / "grid_fees.json"),
        import_tariff_id=tariffs[0],
        export_tariff_id=tariffs[1],
        timezone_name="Europe/Vienna",
        profile={"land": "AT", "region": "8",
                 "netznutzung": {**default_netznutzung_config(), "area_id": "AT-VBG"}},
    )


def market_cent(slot: datetime) -> float:
    """Another market price [ct/kWh] for every quarter hour of three days."""
    return round((slot.timestamp() // 900) % 288 * 0.05, 4)


def matrix_of(tariffs: tuple[str, str], known_days: list[date], start: datetime, end: datetime):
    """``(capture, market rows, matrix)`` of a plan from ``start`` to ``end``."""
    known = {slot for day in known_days for slot in day_slots(day, VIENNA)}
    rows = [{"timestamp": slot, "price_buy": market_cent(slot)} for slot in sorted(known)]
    first, count = start.astimezone(UTC), (end - start) // timedelta(minutes=15)
    slots = [first + timedelta(minutes=15 * i) for i in range(count)]
    market = [market_cent(slot) for slot in slots]
    ref = reference(tariffs)
    with capture_prices() as capture:
        points = {
            direction: price_points(
                direction, slots, market, ref, market_for=lambda wanted: [market_cent(s) for s in wanted]
            )
            for direction in ("import", "export")
        }
    matrix = [
        {
            "slot_datetime": slot.astimezone(VIENNA), "k_act": bought.cent, "k_push_act": sold.cent,
            "price_source": "day_ahead" if slot in known else "mirrored",
        }
        for slot, bought, sold in zip(slots, points["import"], points["export"], strict=True)
    ]
    return capture, rows, matrix


def planned(
    now: datetime,
    tariffs: tuple[str, str] = QUARTER_HOURLY,
    *,
    tomorrow_known: bool = True,
    start: datetime | None = None,
) -> tuple[TariffPrices, ...]:
    """Prices of a run at ``now`` that plans until 05:30 on the day after tomorrow."""
    today = now.date()
    if start is None:
        start = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    end = datetime.combine(today + timedelta(days=2), time(5, 30), tzinfo=VIENNA)
    days = [today, today + timedelta(days=1)][: 2 if tomorrow_known else 1]
    return planned_tariff_prices(
        *matrix_of(tariffs, days, start.astimezone(UTC), end.astimezone(UTC)), now
    )
