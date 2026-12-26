"""Parse Loxone Merker values returned as strings (often with units)."""
from __future__ import annotations

import math


_BINARY_TRUE = frozenset({"on", "true", "away", "1", "yes"})
_BINARY_FALSE = frozenset({"off", "false", "home", "0", "no"})


def parse_binary_value(raw) -> bool | None:
    """Live value (number or on/off style text) → True/False; None when unreadable."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        try:
            return int(round(float(raw))) == 1
        except (TypeError, ValueError, OverflowError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered in _BINARY_TRUE:
        return True
    if lowered in _BINARY_FALSE:
        return False
    try:
        return int(round(float(text.split()[0]))) == 1
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def parse_text_value(raw) -> str | None:
    """Stripped text of a value; None for None or empty."""
    if raw is None:
        return None
    text = str(raw).strip()
    return text if text else None


def parse_analog_value(raw) -> float | None:
    """Finite float rounded to two decimals; None on read/parse failure."""
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return round(value, 2)
