"""Checks for the fields of simulator events."""
from __future__ import annotations


class EventError(ValueError):
    """Unknown event or wrong arguments."""


def number(event: dict, name: str, low: float, high: float) -> float:
    value = event.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EventError(f"{name}: number expected")
    if not low <= value <= high:
        raise EventError(f"{name}: must be {low:g}..{high:g}")
    return float(value)


def switch(event: dict, name: str) -> bool:
    value = event.get(name)
    if not isinstance(value, bool):
        raise EventError(f"{name}: true or false expected")
    return value


def choice(event: dict, name: str, allowed: tuple[str, ...]) -> str:
    value = event.get(name)
    if value not in allowed:
        raise EventError(f"{name}: one of {', '.join(allowed)}")
    return value
