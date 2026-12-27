"""Test guard: a solved plan with opposite flows in one slot fails the test (not in worker processes)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

MARKER = "allow_simultaneous_flows"


def install() -> tuple[list[dict[str, list[int]]], Callable[[], None]]:
    """Record plans with opposite flows; returns (growing list of hits, restore function)."""
    from optimizer import milp_model

    original = milp_model.simultaneous_flow_slots
    found: list[dict[str, list[int]]] = []

    def _recording(model: Any) -> dict[str, list[int]]:
        result = original(model)
        if result.get("grid") or result.get("battery"):
            found.append(result)
        return result

    def _restore() -> None:
        milp_model.simultaneous_flow_slots = original

    milp_model.simultaneous_flow_slots = _recording
    return found, _restore


def check(found: list[dict[str, list[int]]]) -> None:
    """Fail the test when a plan ran opposite flows at once."""
    if found:
        pytest.fail(
            "MILP plan runs opposite flows at once (sparse exclusivity guard): "
            f"{found[:3]} — fix the exclusivity slots or mark the test "
            f"'{MARKER}' with a reason.",
            pytrace=False,
        )
