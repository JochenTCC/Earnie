"""Install-context detection via ``EARNIE_INSTALL_CONTEXT``.

See internal doc smarthome-backend-page and internal doc SB-Identification-Draft.
"""
from __future__ import annotations

from typing import Literal

from runtime_store.env_vars import read_env

InstallContext = Literal["loxberry", "homeassistant_addon", "manual"]

_VALID_CONTEXTS = ("loxberry", "homeassistant_addon")


def detect_install_context() -> InstallContext:
    """``EARNIE_INSTALL_CONTEXT`` from the environment, normalized to a known value."""
    raw = read_env("INSTALL_CONTEXT").strip().lower()
    if raw in _VALID_CONTEXTS:
        return raw  # type: ignore[return-value]
    return "manual"


def install_context_target_kinds(
    context: InstallContext | None = None,
) -> list[str] | None:
    """Backend kinds implied by the install context, or ``None`` for no narrowing."""
    resolved = context if context is not None else detect_install_context()
    if resolved == "loxberry":
        return ["loxone"]
    if resolved == "homeassistant_addon":
        return ["home_assistant"]
    return None
