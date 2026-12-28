"""Collects what the matrix of the running cycle is priced with; no imports from Earnie."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PlannedSeries:
    """Price points of one tariff that the matrix was built with."""

    tariff: Any
    ref: dict[str, Any]
    points: tuple[Any, ...]
    rates: Any


@dataclass
class PriceCapture:
    """What one matrix build was priced with: ``market`` and one series per direction."""

    market: Any = None
    series: dict[str, PlannedSeries] = field(default_factory=dict)


_active: ContextVar[PriceCapture | None] = ContextVar("price_capture", default=None)


@contextmanager
def capture_prices() -> Iterator[PriceCapture]:
    """Collect market data and price points of the matrix built inside the block."""
    capture = PriceCapture()
    token = _active.set(capture)
    try:
        yield capture
    finally:
        _active.reset(token)


def note_market(data: Any) -> None:
    """Market data of the running build, when it is collected."""
    capture = _active.get()
    if capture is not None:
        capture.market = data


def note_series(
    direction: str, tariff: Any, ref: dict[str, Any], points: list[Any], rates: Any
) -> None:
    """Price points of the running build, when they are collected."""
    capture = _active.get()
    if capture is not None:
        capture.series[direction] = PlannedSeries(tariff, ref, tuple(points), rates)
