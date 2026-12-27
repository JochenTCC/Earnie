"""Debug-dump snapshot of the Live power read.

``live_power`` in [kW]; grid + = import, battery + = discharge.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ehal.qualified_ids import field_kind

POWER_FLOW_KINDS: frozenset[str] = frozenset(
    {
        "sens_grid_power_active",
        "sens_ess_power",
        "sens_inv_power_pv",
        "sens_pv_production_active",
        "sens_power_consumers",
    }
)

PUSH_BACKENDS: frozenset[str] = frozenset({"loxone", "ha", "mqtt"})


def _bound_power_flow_ids() -> set[str]:
    from ehal.loxone_push_source import get_ehal_index

    return {eid for eid in get_ehal_index() if field_kind(eid) in POWER_FLOW_KINDS}


def push_signal_status(*, now: datetime | None = None) -> list[dict[str, Any]]:
    """Push-inbox state, value and age [s] per power-flow signal (bound or received); no side effects."""
    from runtime_store import ehal_push_inbox as inbox

    ref = now if now is not None else datetime.now(timezone.utc)
    signals = inbox.memory_snapshot()
    link = inbox.link_alive(signals, now=ref)
    silent_zero = inbox.silent_power_is_zero()
    outage = inbox.push_outage(signals, now=ref)
    ids = _bound_power_flow_ids() | {
        eid for eid in signals if field_kind(eid) in POWER_FLOW_KINDS
    }
    rows: list[dict[str, Any]] = []
    for eid in sorted(ids):
        row = signals.get(eid)
        state, value = (
            (inbox.STATE_READ_ERROR, None)
            if outage
            else inbox.derive_state(eid, row, link=link, now=ref, silent_zero=silent_zero)
        )
        rows.append(
            {
                "ehal_id": eid,
                "state": state,
                "value": value,
                "raw_value": row.get("value") if isinstance(row, dict) else None,
                "last_ts": row.get("last_ts") if isinstance(row, dict) else None,
                "age_s": inbox.age_seconds(row, now=ref) if isinstance(row, dict) else None,
            }
        )
    return rows


def capture_live_power(*, now: datetime | None = None) -> dict[str, Any]:
    """``{live_power, live_power_capture}``; ``live_power`` is None when the EHAL read failed."""
    from integrations import ehal_live
    from runtime_store.ehal_setup import active_ehal_backend

    ref = now if now is not None else datetime.now(timezone.utc)
    backend = active_ehal_backend()
    power: dict[str, float] | None = None
    error: str | None = None
    try:
        power = ehal_live.read_live_power_kw_strict()
    except ehal_live.LIVE_POWER_READ_ERRORS as exc:
        error = f"{type(exc).__name__}: {exc}"
    push_signals: list[dict[str, Any]] | None = None
    push_error: str | None = None
    if backend in PUSH_BACKENDS:
        try:
            push_signals = push_signal_status(now=ref)
        except (OSError, ValueError) as exc:
            push_error = f"{type(exc).__name__}: {exc}"
    meta: dict[str, Any] = {
        "source": "ehal_live.read_live_power_kw",
        "read_at": ref.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "backend": backend,
        "error": error,
        "push_signals": push_signals,
        "push_signals_error": push_error,
    }
    return {"live_power": power, "live_power_capture": meta}
