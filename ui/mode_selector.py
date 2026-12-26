"""UI-Modus-Gating für die Menüstruktur (welche Seiten werden registriert)."""
from __future__ import annotations

import config
from runtime_store.env_vars import (
    DEVICE_DETECTION_MODE,
    HIDDEN_UI_MODE_KEYS,
    RULE_REFERENCE_MODE,
    read_env,
)
from ui.frontend import st

UI_MODE_KEYS = (
    "sunset2sunset",
    "scenario_explorer",
    "live_environment",
    "price_forecast",
    DEVICE_DETECTION_MODE,
    RULE_REFERENCE_MODE,
)
UI_MODE_LABELS = {
    "sunset2sunset": "Sunset-2-Sunset",
    "scenario_explorer": "Szenario-Explorer",
    "live_environment": "Daemon Control",
    "price_forecast": "Preis-Prognose (Dev)",
    DEVICE_DETECTION_MODE: "Geräteerkennung (Dev)",
    RULE_REFERENCE_MODE: "Standard-Regeln (Dev)",
}


def _mode_keys_from_env(raw: str) -> list[str]:
    requested = {part.strip().lower() for part in raw.split(",") if part.strip()}
    # Hidden keys have no page of their own; alone they must not empty the menu.
    if not requested - HIDDEN_UI_MODE_KEYS:
        return ["sunset2sunset"] + [k for k in UI_MODE_KEYS if k in requested]
    enabled = [k for k in UI_MODE_KEYS if k in requested]
    return enabled or ["sunset2sunset"]


_missing_modes: frozenset[str] = frozenset()


def set_missing_modes(keys: set[str]) -> None:
    """Modes this process cannot offer whatever the settings say (web UI: no Scenario Explorer)."""
    global _missing_modes
    _missing_modes = frozenset(keys)


def get_enabled_ui_mode_keys() -> list[str]:
    """
    Aktivierte UI-Modus-Schlüssel aus EARNIE_UI_MODES
    (kommagetrennt: sunset2sunset,scenario_explorer,live_environment,price_forecast).
    ``device_detection`` (Dev) hat keine eigene Seite; es schaltet das Phasen-Log
    der Geräteerkennung im Daemon frei (``runtime_store.env_vars``).

    Ohne Env-Variable: Sunset-2-Sunset, Szenario-Explorer und Daemon Control;
    Preis-Prognose nur wenn ui.price_forecast_page_enabled in config.json true ist
    (Standard: false).
    """
    return [key for key in _configured_mode_keys() if key not in _missing_modes]


def _configured_mode_keys() -> list[str]:
    raw = read_env("UI_MODES")
    if raw:
        return _mode_keys_from_env(raw)
    keys = ["sunset2sunset", "scenario_explorer", "live_environment"]
    if config.get_ui_price_forecast_page_enabled():
        keys.append("price_forecast")
    return keys


def get_enabled_ui_modes() -> list[str]:
    """Anzeigenamen der aktiven Modi (Reihenfolge wie get_enabled_ui_mode_keys)."""
    return [UI_MODE_LABELS[k] for k in get_enabled_ui_mode_keys()]


def render_ui_mode_env_notices() -> None:
    """Zeigt Hinweise zu ungültigen/entfallenen EARNIE_UI_MODES-Werten."""
    raw = read_env("UI_MODES")
    if not raw:
        return
    requested = {part.strip().lower() for part in raw.split(",") if part.strip()}
    if "historical" in requested:
        st.sidebar.info(
            "Modus „Historischer Tag“ entfällt — Nachrechnung folgt in Szenario-Explorer."
        )
    if "backtesting" in requested:
        st.sidebar.info(
            "Modus „Backtesting“ umbenannt — nutzen Sie "
            "`scenario_explorer` in EARNIE_UI_MODES."
        )
    if "scenario_exploration" in requested:
        st.sidebar.info(
            "Modus-Schlüssel `scenario_exploration` umbenannt — nutzen Sie "
            "`scenario_explorer` in EARNIE_UI_MODES."
        )
    if requested and not any(part in UI_MODE_LABELS for part in requested):
        st.sidebar.warning(
            "Ungültige EARNIE_UI_MODES – gültige Keys: "
            "sunset2sunset, scenario_explorer, live_environment, price_forecast."
        )
