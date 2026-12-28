"""Which device minimum SoC is repeated on the MQTT broker (internal doc ``mqtt-backend``)."""
from __future__ import annotations

KIND = "set_ess_min_soc"
# [%]
_TOLERANCE_PCT = 0.05

_decided: tuple[str, float] | None = None


def note_decided(battery_id: str, pct: float) -> None:
    """The last cycle wants this value, and Earnie counts on it in the device."""
    global _decided
    from ehal.ess_fields import ess_field

    _decided = (ess_field(battery_id, KIND), float(pct))


def forget_decided() -> None:
    """No value is valid until the next cycle has decided."""
    global _decided
    _decided = None


def is_decided(qualified_id: str, value: float) -> bool:
    """True when the published ``value`` is the decided one and Earnie controls it now."""
    from ehal.qualified_ids import field_kind

    if field_kind(qualified_id) != KIND:
        return False
    if not _is_controlled(qualified_id):
        forget_decided()
        return False
    decided = _decided
    return decided is not None and decided[0] == qualified_id and _is_same(decided[1], value)


def align_ledger(battery_id: str, pct: float) -> None:
    """Publish ``pct`` again when the ledger of the MQTT backend holds another value or none."""
    from ehal.ess_fields import ess_field
    from integrations import ehal_live as live
    from integrations.ehal_write import load_published, write_field

    if not live.is_mqtt_backend():
        return
    field = ess_field(battery_id, KIND)
    published = load_published().get(field)
    if published is None or not _is_same(published, pct):
        write_field(field, float(pct))


def _is_same(one: float, other: float) -> bool:
    return abs(float(one) - float(other)) <= _TOLERANCE_PCT


def _is_controlled(qualified_id: str) -> bool:
    from ehal.ess_fields import ess_field
    from house_config.battery_control import (
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )
    from house_config.ess_bindings import primary_battery
    from integrations.ehal_live_ess_min_soc import channel_binding

    primary = primary_battery() or {}
    battery_id = str(primary.get("id") or "").strip()
    return (
        bool(battery_id)
        and qualified_id == ess_field(battery_id, KIND)
        and bool(channel_binding())
        and control_from_battery_params(primary) != BATTERY_CONTROL_READ_ONLY
    )
