"""Height of the Monitor Sankey by the total power flow (decided 2026-12-11).

Drawn height = total flow / reference, between a floor that still fits the node labels and
the full height. Total flow = sum of the sources (PV + grid import + battery discharge);
reference = peak of the total flow in the Produktiv-Log of the last 7 days
(``runtime_store.power_flow_peak``). The chart box keeps its size (the page does not jump on
a refresh): on desktop and tablet only the Sankey trace shrinks inside it (``domain.y``),
on phones (no aspect box) the figure height follows the same fraction.
"""
from __future__ import annotations

from ui.number_format import format_decimal

FRACTION_STEP = 0.05
_LABEL_ROW_PX = 30
_FLOOR_BASE_PX = 60


def floor_fraction(full_height_px: int, *, consumer_count: int, row_px: int = _LABEL_ROW_PX) -> float:
    """Smallest fraction of ``full_height_px`` that still fits the labels of the sink column.

    The sink column holds the house / base-load node plus one node per consumer.
    """
    if full_height_px <= 0:
        raise ValueError(f"Sankey-Höhe muss > 0 sein (ist {full_height_px}).")
    needed_px = _FLOOR_BASE_PX + (int(consumer_count) + 1) * int(row_px)
    return min(1.0, needed_px / float(full_height_px))


def flow_fraction(total_kw: float, reference_kw: float, *, floor: float) -> float:
    """``total / reference`` clamped to ``floor``…1, in steps of ``FRACTION_STEP`` (no twitching)."""
    if reference_kw <= 0:
        raise ValueError(f"Bezugsleistung muss > 0 sein (ist {reference_kw}).")
    if not 0.0 < floor <= 1.0:
        raise ValueError(f"Untergrenze muss in (0, 1] liegen (ist {floor}).")
    raw = max(0.0, float(total_kw)) / float(reference_kw)
    stepped = round(raw / FRACTION_STEP) * FRACTION_STEP
    return round(min(1.0, max(float(floor), stepped)), 4)


def domain_y(fraction: float) -> list[float]:
    """Vertical domain of the Sankey trace: ``fraction`` of the box, anchored at the top."""
    if not 0.0 < fraction <= 1.0:
        raise ValueError(f"Anteil muss in (0, 1] liegen (ist {fraction}).")
    return [round(1.0 - fraction, 4), 1.0]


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
