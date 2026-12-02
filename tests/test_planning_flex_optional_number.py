"""``_optional_number`` bounds and NaN rejection (Sonar S1764 cleanup)."""
from __future__ import annotations

import pytest

from house_config.planning_flex_converters import _optional_number


def test_optional_number_default_and_value() -> None:
    assert _optional_number({}, "x", default=2, minimum=0.0) == 2.0
    assert _optional_number({"x": "3.5"}, "x", default=2, minimum=0.0) == 3.5


@pytest.mark.parametrize("raw", [float("nan"), -1.0])
def test_optional_number_rejects_nan_and_below_minimum(raw: float) -> None:
    with pytest.raises(ValueError, match="x muss"):
        _optional_number({"id": "c1", "x": raw}, "x", default=1, minimum=0.0)


def test_optional_number_exclusive_minimum() -> None:
    with pytest.raises(ValueError):
        _optional_number({"x": 0.0}, "x", default=1, minimum=0.0, exclusive=True)
