"""Import and export price of Earnie on the MQTT broker (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from tared.publish import payloads

from data.planned_prices import (
    FORECAST,
    METHOD_MIXED,
    TariffPrices,
    day_slots,
    planned_tariff_prices,
)
from data.price_capture import PriceCapture
from ehal.validate import validate_mqtt_state
from integrations.mqtt_contract import PRICE_SCHEMA_KIND
from integrations.mqtt_retained import RetainedPublisher, switched_on
from integrations.mqtt_state_places import PRICE_GROUP
from integrations.openems_setpoint_hold import MAX_HOLD_SEC

logger = logging.getLogger(__name__)

PRICE_SCHEMA = "earnie/price/1"
SLOT_MINUTES = 15
DIRECTIONS = ("import", "export")


def _exact_day(prices: TariffPrices, day: date) -> list[Any] | None:
    points = [p for p in prices.points if p.start.date() == day and p.quality != FORECAST]
    return points if len(points) == len(day_slots(day, prices.tz)) else None


def _forecast(prices: TariffPrices, start: datetime) -> tuple[list[Any], str | None]:
    points = [point for point in prices.points if point.start >= start]
    methods = {point.method for point in points if point.quality == FORECAST}
    if not methods:
        return [], None
    return points, methods.pop() if len(methods) == 1 else METHOD_MIXED


def price_attributes(prices: TariffPrices, now: datetime) -> dict[str, Any] | None:
    """Attributes document at ``now`` (fixed offset); ``None`` when a price of today is not final."""
    today = _exact_day(prices, now.date())
    if today is None:
        return None
    tomorrow = _exact_day(prices, now.date() + timedelta(days=1))
    points = [*today, *(tomorrow or [])]
    forecast, method = _forecast(prices, points[-1].end)
    attributes = payloads.attributes(
        tariff_id=prices.tariff_id,
        label=prices.label,
        direction=prices.direction,
        resolution_min=SLOT_MINUTES,
        points=tuple(points),
        forecast=tuple(forecast),
        forecast_method=method,
        now=now,
        tomorrow_valid=tomorrow is not None,
        market=prices.market,
        currency=prices.currency,
    )
    return validate_mqtt_state(PRICE_SCHEMA_KIND, {"schema": PRICE_SCHEMA, **attributes})


class PriceBoard:
    """Prices of the last matrix built by this process; nothing from before its start."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._clock, self._now = clock, now
        self._lock = threading.Lock()
        self._prices: tuple[TariffPrices, ...] = ()
        self._seen = 0.0
        self._built: tuple[tuple[Any, ...], dict[str, Any]] | None = None
        self.version = 0

    def note(self, prices: tuple[TariffPrices, ...]) -> None:
        """Take over the prices of a run; an empty tuple withdraws the older ones."""
        with self._lock:
            self._prices, self._seen = prices, self._clock()
            self.version += 1

    def documents(self) -> dict[str, Any]:
        """Documents of ``PRICE_DOCUMENTS`` as they are valid now, in the order of sending."""
        with self._lock:
            now = self._now()
            is_outdated = self._clock() - self._seen > MAX_HOLD_SEC
            key = (self.version, now.timestamp() // (SLOT_MINUTES * 60), is_outdated)
            if self._built is None or self._built[0] != key:
                documents: dict[str, Any] = {}
                known = {prices.direction: prices for prices in self._prices}
                for direction in DIRECTIONS:
                    documents.update(self._price_documents(direction, known.get(direction), now, is_outdated))
                self._built = (key, documents)
            return dict(self._built[1])

    @staticmethod
    def _price_documents(
        direction: str, prices: TariffPrices | None, now: datetime, is_outdated: bool
    ) -> dict[str, Any]:
        base = f"price/{direction}/active"
        if prices is None:
            return {f"{base}/availability": payloads.OFFLINE}
        local = now.astimezone(prices.tz)
        local = local.astimezone(timezone(local.utcoffset()))
        try:
            attributes = None if is_outdated else price_attributes(prices, local)
        except Exception:  # noqa: BLE001 — logged; then the price is offline
            logger.exception("MQTT: Preis %s nicht veröffentlicht", prices.tariff_id)
            attributes = None
        if attributes is None:
            return {f"{base}/availability": payloads.OFFLINE}
        current = payloads.current_point(prices.points, local)
        return {
            f"{base}/attributes": attributes,
            f"{base}/state": payloads.state_payload(current),
            f"{base}/availability": payloads.ONLINE,
        }


BOARD = PriceBoard()


def prices_wanted() -> bool:
    """True when the loaded configuration publishes the prices."""
    return switched_on("publish_prices")


def note_planned_prices(
    capture: PriceCapture, market_rows: list[dict[str, Any]], matrix: list[dict[str, Any]], now: datetime
) -> None:
    """Take over the prices the matrix was built with; without usable ones the older ones are withdrawn."""
    try:
        BOARD.note(planned_tariff_prices(capture, market_rows, matrix, now))
    except Exception:  # noqa: BLE001 — logged; the cycle must go on
        logger.exception("MQTT: Preise nicht veröffentlicht")
        BOARD.note(())


class PricePublisher(RetainedPublisher):
    """Publisher of the prices."""

    def __init__(self, board: PriceBoard, *, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(board, PRICE_GROUP, clock=clock)
