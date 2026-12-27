"""State derivation for hub push signals (no inbox state)."""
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
from runtime_store.loxone_push_parse import REQUEST_OPTIMIZE_ID, SHADOW_FEED_SOURCE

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
# [s]
LAST_KNOWN_MAX_S = 300.0
STARTUP_WAIT_MAX_S = 40.0
BEFORE_OUTAGE = "before_outage"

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
    """Configured push repeat interval [s] (``EARNIE_PUSH_REPEAT_S`` or legacy name), default 10."""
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
    """True when the last push of ``row`` is too old; never for shadow-feed rows or without ``last_ts``."""
    if str(row.get("source") or "") == SHADOW_FEED_SOURCE:
        return False
    age = age_seconds(row, now=now)
    if age is None:
        return False
    limit = float(repeat_s) if repeat_s else expected_repeat_s()
    return age > factor * limit


# --- Derived value state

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
            continue
        value = row.get("value")
        if value is None or float(value) == 0.0:
            continue
        if not is_stale(row, repeat_s=repeat_s, now=now):
            return True
    return False


def push_outage(signals: dict[str, dict[str, Any]], *, now: datetime | None = None) -> bool:
    """MQTT only: True when no signal at all arrived within ``LAST_KNOWN_MAX_S``."""
    from integrations import ehal_live

    if not ehal_live.is_mqtt_backend():
        return False
    ages = [age_seconds(row, now=now) for eid, row in signals.items() if eid != REQUEST_OPTIMIZE_ID]
    if any(str(row.get("source") or "") == SHADOW_FEED_SOURCE for row in signals.values()):
        return False
    return not any(age is not None and age <= LAST_KNOWN_MAX_S for age in ages)


def lost_in_outage(
    signals: dict[str, dict[str, Any]], ehal_id: str, *, now: datetime | None = None
) -> bool:
    """MQTT only: True during an outage and until the signal arrives again after it."""
    from integrations import ehal_live

    if push_outage(signals, now=now):
        return True
    return ehal_live.is_mqtt_backend() and BEFORE_OUTAGE in signals.get(ehal_id, {})


def silent_power_is_zero() -> bool:
    """True on Loxone and OpenEMS: a silent power signal is then taken as 0 W."""
    from integrations import ehal_live

    if ehal_live.is_ehal_push_backend():
        return False
    if not ehal_live.is_openems_backend():
        ehal_live.require_loxone_backend()
    return True


def _is_energy_kind(kind: str) -> bool:
    return "energy" in str(kind or "")


def _derive_never_received(*, power: bool, digital: bool, link: bool) -> tuple[str, float | None]:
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
    """(state label, value) of an expected signal for display; ``row`` is ``None`` if never received."""
    kind = field_kind(ehal_id)
    digital = is_digital_id(ehal_id)
    power = _is_power_kind(kind) and not _is_energy_kind(kind) and silent_zero
    if row is None:
        return _derive_never_received(power=power, digital=digital, link=link)
    if not row.get("parse_ok", True) or row.get("value") is None:
        return (STATE_UNREADABLE, None)
    value = float(row["value"])
    if value == 0.0:
        return (STATE_ZERO_HELD, 0.0) if link else (STATE_ZERO_HELD_NO_LINK, 0.0)
    if not is_stale(row, repeat_s=repeat_s, now=now):
        return (STATE_OK, value)
    if digital:
        return (STATE_DIGITAL_HELD, value)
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
    """(state, value) of a push signal for the optimizer read; value ``None`` means a read error."""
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
