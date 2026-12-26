"""Fixed comparison tariffs of the user test environment (design internal doc setup-assistant-user-test § 5).

The assistant normally compares a fixed price with the country's dynamic tariff from the type
defaults. The test environment compares the present tariffs with the dynamic tariffs of vkw
instead. They hold in one grid area only; elsewhere the proposal names that as a conflict, no
other tariff takes their place.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TariffComparison:
    id: str
    label: str
    import_tariff_id: str
    export_tariff_id: str | None = None  # None: the present feed-in stays


@dataclass(frozen=True)
class TariffComparisonSet:
    supplier: str
    grid_area_id: str
    comparisons: tuple[TariffComparison, ...]


VKW_COMPARISON = TariffComparisonSet(
    supplier="vkw",
    grid_area_id="AT-VBG",  # Vorarlberg without the Kleinwalsertal (AT-KLWT)
    comparisons=(
        TariffComparison(
            "einrichtung_vkw_dynamisch_bezug", "VKW dynamisch (Bezug)", "at_vkw_strom_dynamisch"
        ),
        TariffComparison(
            "einrichtung_vkw_dynamisch_beide",
            "VKW dynamisch (Bezug und Einspeisung)",
            "at_vkw_strom_dynamisch",
            "at_vkw_pv_dynamisch",
        ),
    ),
)
