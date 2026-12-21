"""Names for the origin of a price slot; no imports from Earnie, so every layer can use them.

``optimizer`` needs these names while ``data.market_prices`` is still loading (it imports
``optimizer.slot_duration`` through ``data.ols_forecaster``). Keep this module free of
imports from ``data`` and ``optimizer``: anything else brings the circular import back.
"""
from __future__ import annotations

PRICE_SOURCE_DAY_AHEAD = "day_ahead"
PRICE_SOURCE_MIRRORED = "mirrored"
PRICE_SOURCE_PREDICTED = "predicted"


def is_extrapolated_source(price_source: str | None) -> bool:
    """Chart/UI: extrapoliert = gespiegelt oder prognostiziert."""
    return price_source in (PRICE_SOURCE_MIRRORED, PRICE_SOURCE_PREDICTED)
