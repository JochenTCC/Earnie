"""Household-electricity reference values per household size [kWh/a, without heat generator].

Source: SUSI planning calculator, Energieinstitut Vorarlberg.
"""
from __future__ import annotations

from house_config.baseload import consumer_annual_kwh

_REFERENCE_KWH_BY_PERSONS: dict[int, float] = {1: 1700.0, 2: 3400.0, 3: 4200.0, 4: 4700.0}
_MAX_LISTED_PERSONS = max(_REFERENCE_KWH_BY_PERSONS)
DEVIATION_WARN_FRACTION = 0.40
NON_HOUSEHOLD_CONSUMER_TYPES: tuple[str, ...] = ("thermal_annual", "ev", "thermal_rc")


def household_reference_kwh(persons: int) -> float:
    """SUSI reference value [kWh/a] for ``persons``."""
    count = int(persons)
    if count < 1:
        raise ValueError(f"persons muss >= 1 sein (ist {count}).")
    return _REFERENCE_KWH_BY_PERSONS[min(count, _MAX_LISTED_PERSONS)]


def household_comparison(
    annual_kwh: float, persons: int, consumers: list[dict], *, cooling_kwh: float = 0.0
) -> dict:
    """Household electricity [kWh/a] vs. the reference: ``deviation`` as a fraction, ``warn`` above the limit."""
    reference = household_reference_kwh(persons)
    excluded = [c for c in consumers if c.get("type") in NON_HOUSEHOLD_CONSUMER_TYPES]
    excluded_kwh = sum(float(consumer_annual_kwh(c)) for c in excluded) + float(cooling_kwh)
    labels = [str(c.get("label") or c.get("name") or c.get("id")) for c in excluded]
    if cooling_kwh > 0.0:
        labels.append("Klimaanlage")
    household = float(annual_kwh) - excluded_kwh
    deviation = (household - reference) / reference
    return {
        "reference_kwh": reference,
        "excluded_kwh": round(excluded_kwh, 3),
        "excluded_labels": labels,
        "household_kwh": round(household, 3),
        "deviation": deviation,
        "warn": abs(deviation) > DEVIATION_WARN_FRACTION,
    }
