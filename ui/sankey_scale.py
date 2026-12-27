"""Height of the Monitor Sankey by the total power flow."""
from __future__ import annotations

from ui.number_format import format_decimal

FRACTION_STEP = 0.05
_LABEL_ROW_PX = 30
_FLOOR_BASE_PX = 60


def floor_fraction(full_height_px: int, *, consumer_count: int, row_px: int = _LABEL_ROW_PX) -> float:
    """Smallest fraction of ``full_height_px`` (max. 1) that still fits the sink-column labels."""
    if full_height_px <= 0:
        raise ValueError(f"Sankey-Höhe muss > 0 sein (ist {full_height_px}).")
    needed_px = _FLOOR_BASE_PX + (int(consumer_count) + 1) * int(row_px)
    return min(1.0, needed_px / float(full_height_px))


def flow_fraction(total_kw: float, reference_kw: float, *, floor: float) -> float:
    """Height fraction ``total_kw / reference_kw``, stepped and limited to ``floor``…1; bad input raises."""
    if reference_kw <= 0:
        raise ValueError(f"Bezugsleistung muss > 0 sein (ist {reference_kw}).")
    if not 0.0 < floor <= 1.0:
        raise ValueError(f"Untergrenze muss in (0, 1] liegen (ist {floor}).")
    raw = max(0.0, float(total_kw)) / float(reference_kw)
    stepped = round(raw / FRACTION_STEP) * FRACTION_STEP
    return round(min(1.0, max(float(floor), stepped)), 4)


def scale_caption(total_kw: float, reference_kw: float | None) -> str:
    """Line under the Sankey: the total power and what the height is measured against."""
    total = f"Gesamtleistung {format_decimal(total_kw)} kW"
    if reference_kw is None:
        return (
            f"{total}. Die Höhe des Diagramms ist fest: Im Produktiv-Log der letzten 7 Tage "
            "gibt es noch keine Leistungswerte als Bezug."
        )
    return (
        f"{total}. Die Höhe des Diagramms zeigt sie im Verhältnis zur Spitze der letzten "
        f"7 Tage ({format_decimal(reference_kw)} kW)."
    )
