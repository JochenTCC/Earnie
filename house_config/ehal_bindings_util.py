"""Small helpers shared by the EHAL binding migration modules (split from ehal_bindings)."""
from __future__ import annotations


def _nonempty(value: object) -> str:
    return str(value or "").strip()


def _put_binding(bindings: dict[str, str], field: str, address: object) -> None:
    """Set ``field`` to a hub address; the first address wins, it fills an empty flag."""
    name = _nonempty(address)
    if field and name and not bindings.get(field):
        bindings[field] = name


def _put_stored_binding(bindings: dict[str, str], field: str, value: object) -> None:
    """Copy a stored ``ehal_bindings`` entry: an empty value is an activation flag (Q8).

    The key is kept with ``""``; a flag never replaces an address.
    """
    if not field:
        return
    if _nonempty(value):
        _put_binding(bindings, field, value)
    else:
        bindings.setdefault(field, "")


def _stored_binding_map(raw: object) -> dict[str, str]:
    """Stored ``ehal_bindings`` with stripped values; empty activation flags kept."""
    if not isinstance(raw, dict):
        return {}
    return {str(k): _nonempty(v) for k, v in raw.items() if str(k or "").strip()}
