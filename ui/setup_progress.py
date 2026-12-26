"""Hinweis zur Greenfield-Einrichtung in der Sidebar."""
from __future__ import annotations

from ui.frontend import st

from ui.setup_readiness import (
    is_betrieb_unlocked,
    is_house_config_ready,
    is_planning_ready,
    is_setup_navigation_restricted,
    missing_house_config_items,
    missing_planning_setup_items,
    missing_runtime_scenario_items,
    needs_planning_onboarding,
)


def setup_progress_notice() -> tuple[str, str] | None:
    """(kind, text) while the navigation is restricted or operation is still locked."""
    if not needs_planning_onboarding():
        return None
    if is_planning_ready():
        if is_betrieb_unlocked():
            return None
        return "success", (
            "Planungs-Konfiguration vollständig — Analyse ist freigeschaltet. "
            "Betrieb folgt nach korrekter Smarthome-Anbindung "
            "(**Daemon Control → EHAL-Com**)."
        )
    if not is_setup_navigation_restricted():
        return None
    lines = _missing_lines()
    if not lines:
        return None
    return "info", "Einrichtung unvollständig — noch offen:\n\n" + "\n".join(lines)


def _missing_lines() -> list[str]:
    house_missing = missing_house_config_items()
    runtime_missing = missing_runtime_scenario_items()
    lines: list[str] = []
    if house_missing:
        lines.append("**Hauskonfigurator:**")
        lines.extend(f"- {item}" for item in house_missing)
    if is_house_config_ready() and runtime_missing:
        lines.append("**Szenarienkonfigurator (Ist-Szenario):**")
        lines.extend(f"- {item}" for item in runtime_missing)
    return lines or [f"- {item}" for item in missing_planning_setup_items()]


def render_setup_progress_notice() -> None:
    """Zeigt fehlende Einrichtungsschritte, solange Navigation eingeschränkt ist."""
    notice = setup_progress_notice()
    if notice is not None:
        kind, text = notice
        getattr(st.sidebar, kind)(text)
