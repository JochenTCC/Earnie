"""Small helpers of the EHAL binding modules."""
from __future__ import annotations


def _nonempty(value: object) -> str:
    return str(value or "").strip()


def _put_binding(bindings: dict[str, str], field: str, address: object) -> None:
    name = _nonempty(address)
    if field and name and not bindings.get(field):
        bindings[field] = name


def _put_stored_binding(bindings: dict[str, str], field: str, value: object) -> None:
    if not field:
        return
    if _nonempty(value):
        _put_binding(bindings, field, value)
    else:
        bindings.setdefault(field, "")


def _stored_binding_map(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): _nonempty(v) for k, v in raw.items() if str(k or "").strip()}
