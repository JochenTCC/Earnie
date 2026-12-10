"""State derivation for hub push signals (pure functions, no inbox state).

Staleness, link detection and the zero / last-known rules that turn an inbox row into a
``(state, value)`` pair. Split out of ``runtime_store.ehal_push_inbox``, which re-exports
every name here and owns the in-process cache and the JSON file.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timezone
from functools import partial
from typing import Any

from ehal.qualified_ids import (
    DIGITAL_KINDS,
    field_kind,
    is_digital_id,
)
from runtime_store.loxone_push_parse import SHADOW_FEED_SOURCE

def _parse_ts(value: object) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def age_seconds(row: dict[str, Any], *, now: datetime | None = None) -> float | None:
    """Seconds since the last push, or ``None`` if unknown."""
    last = _parse_ts(row.get("last_ts"))
    if last is None:
        return None
    ref = now if now is not None else datetime.now(timezone.utc)
    return max(0.0, (ref - last).total_seconds())


REPEAT_ENV = "EARNIE_PUSH_REPEAT_S"
REPEAT_ENV_LEGACY = "EARNIE_PILOT_PUSH_REPEAT_S"
DEFAULT_REPEAT_S = 10.0
# Hold last known value this long after silence / link loss before a read error.
LAST_KNOWN_MAX_S = 300.0
STARTUP_WAIT_MAX_S = 40.0

# Powers: silence while link alive → assume 0 (analog VO has no Off command).
POWER_KINDS = frozenset(
    {
        "sens_power_act",
        "sens_ess_power",
        "sens_ess_charge_power",
        "sens_ess_discharge_power",
        "sens_evcs_active_power",
        "sens_grid_power_active",
        "sens_pv_production_active",
        "sens_power_consumers",
    }
)

STATE_LAST_KNOWN = "Zuletzt bekannt (gehalten)"
STATE_READ_ERROR = "Lesefehler"


def expected_repeat_s() -> float:
    """Configured push repeat interval in seconds (default 10).

    Prefers ``EARNIE_PUSH_REPEAT_S``; falls back to ``EARNIE_PILOT_PUSH_REPEAT_S``.
    """
    raw = os.getenv(REPEAT_ENV) or os.getenv(REPEAT_ENV_LEGACY) or DEFAULT_REPEAT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_REPEAT_S
    return value if value > 0 else DEFAULT_REPEAT_S


def is_stale(
    row: dict[str, Any],
    *,
    factor: float = 3.0,
    repeat_s: float | None = None,
    now: datetime | None = None,
) -> bool:
    """True when the last push is older than ``factor`` × the configured repeat interval.

    Not based on ``interval_ema_s``: changes arrive between repeats, so the smoothed
    gap is shorter than the repeat interval and would flag quiet signals as stale.

    Shadow-feed rows are never inbox-stale: ``lookup_record`` already gated them
    against feed ``max_age`` / ``cycle_ts``. Re-applying the VO silence window
    falsely marks slow-changing signals (e.g. SoC) as ``Lesefehler``.
    """
    if str(row.get("source") or "") == SHADOW_FEED_SOURCE:
        return False
    age = age_seconds(row, now=now)
    if age is None:
        return False
    limit = float(repeat_s) if repeat_s else expected_repeat_s()
    return age > factor * limit


# --- Derived value state ---------------------------------------------------------------
# A Loxone output reports "On" (value != 0) and "Off" (value == 0) separately. The Off
# command is sent once on the edge, not repeated; an analog output from a template made
# before the Off command was added sends nothing at 0. So a silent *power* means 0 if the
# link is alive; the link is judged from repeating non-zero signals (the heartbeat, or any
# fresh analog value). Without the Off command a drop to 0 is noticed only after the stale
# limit (3 x repeat, default 30 s at 10 s repeat). Other kinds (SoC, limits, temperatures)
# are never assumed 0: they need the explicit 0 from the Off command.

STATE_OK = "OK"
STATE_ZERO_HELD = "0 (gehalten)"
STATE_ZERO_HELD_NO_LINK = "0 (gehalten, Verbindung unbekannt)"
STATE_DIGITAL_HELD = "Digital (gehalten)"
STATE_ZERO_ASSUMED_SILENT = "0 angenommen (verstummt)"
STATE_ZERO_ASSUMED_NEVER = "0 angenommen (nie gesendet)"
STATE_UNKNOWN = "Unbekannt (keine Verbindung)"
STATE_UNREADABLE = "Nicht lesbar"


def link_alive(
    signals: dict[str, dict[str, Any]],
    *,
    repeat_s: float | None = None,
    now: datetime | None = None,
) -> bool:
    """True when a repeating non-zero signal arrived recently (heartbeat or analog value)."""
    for ehal_id, row in signals.items():
        if is_digital_id(ehal_id):
            continue  # edge-based, its age says nothing about the link
        value = row.get("value")
        if value is None or float(value) == 0.0:
            continue
        if not is_stale(row, repeat_s=repeat_s, now=now):
            return True
    return False


def silent_power_is_zero() -> bool:
    """Whether a silent power signal is taken as 0 W for the configured backend.

    Loxone needs the rule: an analog output without the Off command sends nothing at 0.
    The HA carrier pushes an explicit 0 and skips the push only for ``unavailable`` /
    ``unknown``, so on HA a silent power is a missing value (last-known hold, then a
    read error), never 0 W.
    """
    import config

    return str(config.get("EHAL_BACKEND") or "").strip().lower() != "ha"


def _is_energy_kind(kind: str) -> bool:
    """Cumulative kWh counters — never invent 0 when silent (Q6)."""
    return "energy" in str(kind or "")


def _derive_never_received(*, power: bool, digital: bool, link: bool) -> tuple[str, float | None]:
    """``derive_state`` for a signal never received: 0 only for a power or digital with link."""
    if not (power or digital):
        return (STATE_UNKNOWN, None)
    return (STATE_ZERO_ASSUMED_NEVER, 0.0) if link else (STATE_UNKNOWN, None)


def derive_state(
    ehal_id: str,
    row: dict[str, Any] | None,
    *,
    link: bool,
    repeat_s: float | None = None,
    now: datetime | None = None,
    silent_zero: bool = True,
) -> tuple[str, float | None]:
    """(state label, derived value) for one expected signal; ``row`` is ``None`` if never received.

    Display counterpart of ``resolve_push_read`` with the same zero rule: only a power (and a
    never-received digital signal) is taken as 0 when silent. Every other kind (SoC, limit,
    temperature, energy) has no value then, as the optimizer read path sees it once its
    last-known hold has run out. ``silent_zero=False`` (HA, see ``silent_power_is_zero``)
    drops the rule for a power too.
    """
    kind = field_kind(ehal_id)
    digital = is_digital_id(ehal_id)
    power = _is_power_kind(kind) and not _is_energy_kind(kind) and silent_zero
    if row is None:
        return _derive_never_received(power=power, digital=digital, link=link)
    if not row.get("parse_ok", True) or row.get("value") is None:
        return (STATE_UNREADABLE, None)
    value = float(row["value"])
    if value == 0.0:
        # explicit Off message: held until the next message; the link cannot confirm it
        return (STATE_ZERO_HELD, 0.0) if link else (STATE_ZERO_HELD_NO_LINK, 0.0)
    if not is_stale(row, repeat_s=repeat_s, now=now):
        return (STATE_OK, value)
    if digital:
        return (STATE_DIGITAL_HELD, value)  # edge-complete (On and Off commands)
    if not power:
        return (STATE_READ_ERROR, None)
    return (STATE_ZERO_ASSUMED_SILENT, 0.0) if link else (STATE_UNKNOWN, None)


def _is_power_kind(kind: str) -> bool:
    return kind in POWER_KINDS or (kind.startswith("sens_") and "power" in kind)


def _hold_last_known(
    held: tuple[float, datetime] | None,
    *,
    now: datetime,
    max_age_s: float = LAST_KNOWN_MAX_S,
) -> tuple[str, float | None]:
    if held is None:
        return (STATE_READ_ERROR, None)
    value, stamp = held
    age = (now - stamp).total_seconds()
    if age <= max_age_s:
        return (STATE_LAST_KNOWN, float(value))
    return (STATE_READ_ERROR, None)


def _resolve_received_value(
    row: dict[str, Any],
    *,
    link: bool,
    repeat_s: float | None,
    now: datetime,
    digital: bool,
    power: bool,
    energy: bool,
    hold: Callable[[], tuple[str, float | None]],
) -> tuple[str, float | None]:
    """``resolve_push_read`` for a row with a parsed value."""
    value = float(row["value"])
    if value == 0.0:
        return (STATE_ZERO_HELD, 0.0) if link else (STATE_ZERO_HELD_NO_LINK, 0.0)
    if not is_stale(row, repeat_s=repeat_s, now=now):
        return (STATE_OK, value)
    if digital:
        return (STATE_DIGITAL_HELD, value)
    if energy:
        return (STATE_READ_ERROR, None)
    if power and link:
        return (STATE_ZERO_ASSUMED_SILENT, 0.0)
    return hold()


def resolve_push_read(
    ehal_id: str,
    row: dict[str, Any] | None,
    *,
    link: bool,
    repeat_s: float | None = None,
    now: datetime | None = None,
    last_known: tuple[float, datetime] | None = None,
    last_known_max_s: float = LAST_KNOWN_MAX_S,
    silent_zero: bool = True,
) -> tuple[str, float | None]:
    """Resolve a push signal for the optimizer read path (zero rule + 5 min last-known).

    Returns ``(state, value)``. ``value is None`` means a read error for the caller.
    ``silent_zero=False`` (HA, see ``silent_power_is_zero``): a silent power is held and
    then a read error, never 0 W.
    """
    ref = now if now is not None else datetime.now(timezone.utc)
    kind = field_kind(ehal_id)
    digital = kind in DIGITAL_KINDS
    power = _is_power_kind(kind) and silent_zero
    energy = _is_energy_kind(kind)
    hold = partial(_hold_last_known, last_known, now=ref, max_age_s=last_known_max_s)

    if row is not None and row.get("parse_ok", True) and row.get("value") is not None:
        return _resolve_received_value(
            row,
            link=link,
            repeat_s=repeat_s,
            now=ref,
            digital=digital,
            power=power,
            energy=energy,
            hold=hold,
        )

    if row is not None and (not row.get("parse_ok", True) or row.get("value") is None):
        if energy:
            return (STATE_READ_ERROR, None)
        return hold()

    if energy:
        return (STATE_READ_ERROR, None)
    if digital and link:
        return (STATE_ZERO_ASSUMED_NEVER, 0.0)
    if power and link:
        return (STATE_ZERO_ASSUMED_NEVER, 0.0)
    return hold()
