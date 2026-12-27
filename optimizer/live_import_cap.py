"""Live import caps for the max-power tariff."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from optimizer.import_power_limit import ImportCaps, import_caps_from_params


def _slot_datetimes(matrix: Sequence[dict[str, Any]]) -> list[datetime]:
    slots = []
    for row in matrix:
        slot = row["slot_datetime"]
        slots.append(slot.replace(tzinfo=None) if slot.tzinfo else slot)
    return slots


def resolve_live_import_caps(
    matrix: Sequence[dict[str, Any]],
    *,
    params: dict | None = None,
    read_peak: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """``import_caps`` for the MILP plus what the cycle record keeps."""
    from house_config.import_cap import MODE_OBSERVE, parse_import_cap_mode

    if params is None:
        import config

        params = config.get_resolved_runtime_settings()
    mode = parse_import_cap_mode(params, required=True)
    if read_peak is None:
        from runtime_store.capacity_peak_store import month_peak, observe_path

        if mode == MODE_OBSERVE:
            observe_file = observe_path()

            def read_peak(month: str) -> Any:
                return month_peak(month, path=observe_file)
        else:
            read_peak = month_peak
    slots = _slot_datetimes(matrix)
    peak_by_month: dict[str, float] = {}
    unknown_months: list[str] = []
    caps: ImportCaps | None = None
    if params.get("import_cap_kw") is not None:
        for month in sorted({f"{slot:%Y-%m}" for slot in slots}):
            peak = read_peak(month)
            if peak is None:
                unknown_months.append(month)
            else:
                peak_by_month[month] = float(peak.peak_kw)
        caps = import_caps_from_params(params, slots, peak_by_month)
    return {
        "import_caps": caps,
        "mode": mode,
        "peak_by_month": peak_by_month,
        "unknown_months": unknown_months,
    }
