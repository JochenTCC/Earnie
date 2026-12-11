"""DC losses of a PV system besides module temperature (SUSI P3b)."""
from __future__ import annotations

# Default of ``pv_systems[].dc_loss_fraction`` (soiling, mismatch, DC cabling, ageing);
# written explicitly into every PV system by migration ``dm6.pv_dc_loss`` and offered as the
# start value of a new PV system. Maintainer decision 2026-12-11 (SUSI P3b).
DEFAULT_PV_DC_LOSS_FRACTION = 0.10


def validate_dc_loss_fraction(value: object, *, where: str) -> float:
    """``dc_loss_fraction`` as float in [0, 1); fail loud otherwise."""
    if value is None or value == "" or isinstance(value, bool):
        raise ValueError(f"{where}: dc_loss_fraction fehlt.")
    try:
        fraction = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{where}: dc_loss_fraction ist keine Zahl ({value!r}).") from exc
    if not 0.0 <= fraction < 1.0:
        raise ValueError(
            f"{where}: dc_loss_fraction muss zwischen 0 und 1 liegen (ist {fraction!r})."
        )
    return fraction


def pv_systems_missing_dc_loss(components: dict | None) -> list[str]:
    """Ids of ``pv_systems[]`` entries without ``dc_loss_fraction`` (migration ``dm6.pv_dc_loss``)."""
    if not isinstance(components, dict):
        return []
    items = components.get("pv_systems")
    if not isinstance(items, list):
        return []
    return [
        str(item.get("id") or f"pv_systems[{index}]")
        for index, item in enumerate(items)
        if isinstance(item, dict) and "dc_loss_fraction" not in item
    ]


def add_default_pv_dc_loss(components: dict) -> tuple[dict, list[str]]:
    """Copy of ``components`` with :data:`DEFAULT_PV_DC_LOSS_FRACTION` on every PV system that
    lacks ``dc_loss_fraction``; also returns the ids that got it."""
    import copy

    out = copy.deepcopy(components)
    added: list[str] = []
    for index, item in enumerate(out.get("pv_systems") or []):
        if isinstance(item, dict) and "dc_loss_fraction" not in item:
            item["dc_loss_fraction"] = DEFAULT_PV_DC_LOSS_FRACTION
            added.append(str(item.get("id") or f"pv_systems[{index}]"))
    return out, added
