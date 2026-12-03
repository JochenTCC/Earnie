"""Guard of ``_flex_nominal_power_kw``: an explicit value must be a positive number.

Pins the NaN case: the check was ``not value > 0.0``, which SonarCloud (S1940) proposes to
write as ``value <= 0.0`` — that form would let NaN through as the MILP power.
"""

from __future__ import annotations

import pytest

from house_config.planning_flex_converters import _flex_nominal_power_kw


@pytest.mark.parametrize("raw", [float("nan"), "nan", 0, 0.0, -1.5])
def test_explicit_non_positive_or_nan_power_raises(raw):
    with pytest.raises(ValueError, match="nominal_power_kw muss > 0 sein"):
        _flex_nominal_power_kw({"id": "pool", "nominal_power_kw": raw}, default=2.8)


def test_missing_power_takes_the_default():
    assert _flex_nominal_power_kw({"id": "pool"}, default=2.8) == 2.8


def test_positive_power_is_kept():
    assert _flex_nominal_power_kw({"id": "pool", "nominal_power_kw": "0.36"}, default=2.8) == 0.36
