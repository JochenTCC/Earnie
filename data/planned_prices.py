"""Prices of the active tariffs as the running cycle plans with them (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from data.market_prices import (
    MISSING_PRICE_STRATEGY_FORECAST,
    MISSING_PRICE_STRATEGY_MIRROR,
    known_market_prices,
)
from data.price_capture import PlannedSeries, PriceCapture
from data.price_sources import PRICE_SOURCE_MIRRORED, PRICE_SOURCE_PREDICTED
from data.tared_slot_prices import market_quarters, price_points, pricing_context
from house_config import tared_tariffs as eb

logger = logging.getLogger(__name__)

EXACT = "exact"
FORECAST = "forecast"
METHOD_MIXED = "mixed"
_METHODS = {
    PRICE_SOURCE_MIRRORED: MISSING_PRICE_STRATEGY_MIRROR,
    PRICE_SOURCE_PREDICTED: MISSING_PRICE_STRATEGY_FORECAST,
}
_SLOT = timedelta(minutes=15)
_DAYS = 3
_logged: set[str] = set()


@dataclass(frozen=True)
class TariffPrices:
    """Quarter-hour prices of one tariff; ``quality`` of a point is ``exact`` or ``forecast``."""

    direction: str
    tariff_id: str
    label: str
    currency: str
    tz: ZoneInfo
    points: tuple[Any, ...]
    market: Any


def day_slots(day: date, tz: ZoneInfo) -> list[datetime]:
    """UTC starts of the quarter hours of a local day (92, 96 or 100)."""
    start, end = (
        datetime.combine(d, time(0), tzinfo=tz).astimezone(UTC) for d in (day, day + timedelta(days=1))
    )
    return [start + _SLOT * index for index in range((end - start) // _SLOT)]


def _fixed_offset(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone(moment.utcoffset()), fold=0)


@dataclass(frozen=True)
class _Pricing:
    series: PlannedSeries
    known: Mapping[datetime, float]
    sources: Mapping[datetime, str]
    ctx: Any

    def _open_quarters(self, slot: datetime) -> list[datetime]:
        tariff = self.series.tariff
        if not tariff.uses_market_price_on(self.ctx.to_local(slot).date()):
            return []
        return [q for q in market_quarters(tariff, slot, self.ctx) if q not in self.known]

    def marked(self, point: Any) -> Any:
        slot = point.start.astimezone(UTC)
        missing = self._open_quarters(slot)
        methods = {_METHODS.get(self.sources.get(quarter, "")) for quarter in missing} - {None}
        method = methods.pop() if len(methods) == 1 else (METHOD_MIXED if methods else None)
        return replace(
            point,
            start=_fixed_offset(point.start),
            end=_fixed_offset(point.end),
            quality=FORECAST if missing else EXACT,
            method=method if missing else EXACT,
        )

    def points_beside_the_plan(self, day: date) -> list[Any]:
        planned = {point.start.astimezone(UTC) for point in self.series.points}
        slots = [
            slot
            for slot in day_slots(day, self.ctx.tz)
            if slot not in planned and not self._open_quarters(slot)
        ]
        try:
            return price_points(
                self.series.tariff.direction,
                slots,
                [self.known.get(slot) for slot in slots],
                self.series.ref,
                market_for=lambda wanted: [self.known.get(q.astimezone(UTC)) for q in wanted],
                rates=self.series.rates,
            )
        except ValueError as exc:
            text = f"{self.series.tariff.id}, {day}: {exc}"
            if text not in _logged:
                _logged.add(text)
                logger.warning("Preise neben dem Plan nicht berechnet (%s).", text)
            return []


def _tariff_prices(pricing: _Pricing, today: date, market: Any) -> TariffPrices:
    tariff = pricing.series.tariff
    points = list(pricing.series.points)
    for offset in range(_DAYS):
        points += pricing.points_beside_the_plan(today + timedelta(days=offset))
    points.sort(key=lambda point: point.start.astimezone(UTC))
    return TariffPrices(
        direction=tariff.direction,
        tariff_id=tariff.id,
        label=tariff.label,
        currency=tariff.price_currency,
        tz=pricing.ctx.tz,
        points=tuple(pricing.marked(point) for point in points),
        market=market if tariff.any_version_uses_market_price else None,
    )


def planned_tariff_prices(
    capture: PriceCapture, market_rows: list[dict[str, Any]], matrix: list[dict[str, Any]], now: datetime
) -> tuple[TariffPrices, ...]:
    """Import and export prices of the planned slots and of the rest of today, tomorrow and the day after."""
    if set(capture.series) != {eb.IMPORT, eb.EXPORT}:
        raise ValueError(f"Preise des Plans unvollständig: {sorted(capture.series)}")
    known = known_market_prices(market_rows)
    prices = []
    for direction in (eb.IMPORT, eb.EXPORT):
        series = capture.series[direction]
        ctx = pricing_context(series.ref)
        sources = {ctx.to_local(row["slot_datetime"]).astimezone(UTC): row["price_source"] for row in matrix}
        pricing = _Pricing(series, known, sources, ctx)
        prices.append(_tariff_prices(pricing, ctx.to_local(now).date(), capture.market))
    return tuple(prices)
