"""Fixed comparison tariffs of the user test environment; internal doc ``setup-assistant-user-test``."""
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
