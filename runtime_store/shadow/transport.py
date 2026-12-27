"""Shared Shadow record/replay intercept of the hub and ``ext:*`` HTTP clients."""
from __future__ import annotations

from typing import Any, Callable, TypeVar

from runtime_store.shadow.hooks import record_transport
from runtime_store.shadow.mode import is_shadow_mode

T = TypeVar("T")


def safe_record(
    key: str,
    *,
    ok: bool,
    payload: Any = None,
    status: int | None = None,
    error: str | None = None,
) -> None:
    """Record a transport primitive; never raises to the caller."""
    try:
        record_transport(key, ok=ok, payload=payload, status=status, error=error)
    except Exception:  # noqa: BLE001 — recorder must never break callers
        pass


def hub_get(*, replay: Callable[[], T], live: Callable[[], T]) -> T:
    """Shadow runs ``replay`` only; Prod runs ``live``."""
    if is_shadow_mode():
        return replay()
    return live()


def ext_get(
    *,
    replay: Callable[[], T | None],
    live: Callable[[], T],
    allow_live_fallback: bool,
) -> T | None:
    """Shadow: ``replay`` hit, else ``live`` if allowed, else ``None``; Prod: ``live``."""
    if is_shadow_mode():
        hit = replay()
        if hit is not None:
            return hit
        if allow_live_fallback:
            return live()
        return None
    return live()
