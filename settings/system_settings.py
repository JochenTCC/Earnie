"""System- und UI-Einstellungen aus config.json / local_settings."""
from __future__ import annotations

import logging
import os

from settings.json_io import read_json_dict, write_json_atomic

logger = logging.getLogger(__name__)

_SILENT_MODE_KEYS = ("silent_mode", "loxone_silent_mode")


def _validate_silent_mode_bool(raw: object, source: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(
            f"Kritischer Konfigurationsfehler: silent_mode in '{source}' "
            "muss true oder false sein."
        )
    return raw


def _read_silent_mode_from_mapping(mapping: dict, source: str) -> bool | None:
    for key in _SILENT_MODE_KEYS:
        if key in mapping:
            return _validate_silent_mode_bool(mapping.get(key), f"{source} ({key})")
    return None


def load_silent_mode(raw_config: dict, local_settings: dict, local_settings_path: str) -> bool:
    local_val = _read_silent_mode_from_mapping(local_settings, local_settings_path)
    if local_val is not None:
        return local_val
    system = raw_config.get("system")
    if not isinstance(system, dict):
        return True
    for key in _SILENT_MODE_KEYS:
        if key in system:
            return _validate_silent_mode_bool(
                system.get(key),
                f"config.json (system.{key})",
            )
    return True


def silent_mode_switched_on(local_settings_path: str) -> bool:
    """Silent mode as currently saved in local_settings.json; False when not set there."""
    document = load_local_settings_document(local_settings_path)
    return bool(_read_silent_mode_from_mapping(document, local_settings_path))


def load_loxone_silent_mode(raw_config: dict, local_settings: dict, local_settings_path: str) -> bool:
    """Deprecated alias for :func:`load_silent_mode`."""
    return load_silent_mode(raw_config, local_settings, local_settings_path)


def load_local_settings_document(local_settings_path: str) -> dict:
    path = local_settings_path
    if not os.path.isfile(path):
        return {}
    return read_json_dict(path)


def write_silent_mode_to_local_settings(local_settings_path: str, silent: bool) -> None:
    """Merge ``silent_mode`` into local_settings.json; drop legacy key. Preserve other keys."""
    if not isinstance(silent, bool):
        raise ValueError("silent_mode muss true oder false sein.")
    path = local_settings_path
    document = load_local_settings_document(path)
    document["silent_mode"] = silent
    document.pop("loxone_silent_mode", None)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    write_json_atomic(path, document)


_MQTT_CONFIRMED_KEY = "mqtt_setpoints_confirmed"


def load_mqtt_setpoints_confirmed(local_settings: dict, local_settings_path: str) -> bool:
    """Whether the user has allowed setpoints over MQTT (default False)."""
    if _MQTT_CONFIRMED_KEY not in local_settings:
        return False
    return _validate_ui_bool(
        local_settings[_MQTT_CONFIRMED_KEY], f"{local_settings_path} ({_MQTT_CONFIRMED_KEY})"
    )


def confirm_mqtt_setpoints(local_settings_path: str) -> None:
    """Allow setpoints over MQTT and switch Silent mode off."""
    document = load_local_settings_document(local_settings_path)
    document[_MQTT_CONFIRMED_KEY] = True
    document["silent_mode"] = False
    document.pop("loxone_silent_mode", None)
    write_json_atomic(local_settings_path, document)


def withdraw_mqtt_setpoint_confirmation(local_settings_path: str) -> None:
    """Forget the permission; the next use of MQTT asks again."""
    document = load_local_settings_document(local_settings_path)
    if document.pop(_MQTT_CONFIRMED_KEY, None) is not None:
        write_json_atomic(local_settings_path, document)


def restore_mqtt_setpoint_confirmation(local_settings_path: str) -> None:
    """Put a withdrawn permission back; Silent mode stays as it is."""
    document = load_local_settings_document(local_settings_path)
    document[_MQTT_CONFIRMED_KEY] = True
    write_json_atomic(local_settings_path, document)


def load_ehal_http_port(raw_config: dict) -> int:
    """Daemon HTTP port for request optimize, telemetry and status.json (default 8541)."""
    system = raw_config.get("system") if isinstance(raw_config.get("system"), dict) else {}
    raw = system.get("ehal_http_port")
    if raw is None:
        raw = system.get("ehal_loxone_http_port")
    if raw is None:
        return 8541
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Kritischer Konfigurationsfehler: system.ehal_http_port "
            "muss eine ganze Zahl sein."
        ) from exc
    if not 1024 <= value <= 65535:
        raise ValueError(
            "Kritischer Konfigurationsfehler: system.ehal_http_port "
            "muss zwischen 1024 und 65535 liegen."
        )
    return value


def load_ehal_loxone_http_port(raw_config: dict) -> int:
    """Deprecated alias for :func:`load_ehal_http_port`."""
    return load_ehal_http_port(raw_config)


def load_ui_fragment_refresh_sec(raw_config: dict, key: str, default: int) -> int:
    raw = raw_config.get("ui", {}).get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: ui.{key} muss eine ganze Zahl sein."
        ) from exc
    if value < 1:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: ui.{key} muss mindestens 1 sein."
        )
    return value


# Monitor charts with a width:height setting (``ui.chart_aspect_ratios``).
UI_CHART_ASPECT_IDS = ("chart1", "chart2", "sankey")
DEFAULT_UI_CHART_ASPECT_RATIO = 3.0


def load_ui_chart_aspect_ratios(raw_config: dict) -> dict[str, float]:
    """Width:height per Monitor chart (``ui.chart_aspect_ratios``), defaults filled in; invalid raises."""
    raw = raw_config.get("ui", {}).get("chart_aspect_ratios")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.chart_aspect_ratios muss ein Objekt sein "
            f"({', '.join(UI_CHART_ASPECT_IDS)})."
        )
    unknown = sorted(set(raw) - set(UI_CHART_ASPECT_IDS))
    if unknown:
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.chart_aspect_ratios kennt "
            f"{', '.join(unknown)} nicht (erlaubt: {', '.join(UI_CHART_ASPECT_IDS)})."
        )
    ratios: dict[str, float] = {}
    for chart_id in UI_CHART_ASPECT_IDS:
        value = raw.get(chart_id)
        if value is None:
            ratios[chart_id] = DEFAULT_UI_CHART_ASPECT_RATIO
            continue
        key = f"ui.chart_aspect_ratios.{chart_id}"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Kritischer Konfigurationsfehler: {key} muss eine Zahl sein.")
        if not 0.0 < float(value) <= 10.0:
            raise ValueError(
                f"Kritischer Konfigurationsfehler: {key} muss größer 0 und höchstens 10 sein."
            )
        ratios[chart_id] = float(value)
    return ratios


def _validate_ui_bool(raw: object, source: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {source} muss true oder false sein."
        )
    return raw


def load_ui_bool(raw_config: dict, key: str, default: bool) -> bool:
    raw = raw_config.get("ui", {}).get(key)
    if raw is None:
        return default
    return _validate_ui_bool(raw, f"ui.{key}")


_REMOVED_DEBUG_DUMP_KEY = "chart_debug_capture_enabled"
_REMOVED_DEBUG_DUMP_ENV = "EARNIE_UI_CHART_DEBUG_CAPTURE_ENABLED"
_warned_removed_debug_dump_sources: set[str] = set()


def _warn_once(source: str, message: str, *args: object) -> None:
    if source in _warned_removed_debug_dump_sources:
        return
    _warned_removed_debug_dump_sources.add(source)
    logger.warning(message, *args)


def reject_removed_debug_dump_flag(
    raw_config: dict,
    local_settings: dict,
    local_settings_path: str,
) -> None:
    """Raise on the removed debug-dump key in config.json; local settings and env var only warn."""
    ui = raw_config.get("ui")
    if isinstance(ui, dict) and _REMOVED_DEBUG_DUMP_KEY in ui:
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.chart_debug_capture_enabled wurde "
            "entfernt (Support-Paket ist immer verfügbar). Bitte die Konfig-Migration "
            "ausführen (Assistent in der App oder python -m scripts.migrate_config)."
        )
    if _REMOVED_DEBUG_DUMP_KEY in local_settings:
        _warn_once(
            local_settings_path,
            "%s: chart_debug_capture_enabled wird nicht mehr ausgewertet "
            "(Support-Paket ist immer verfügbar) – Eintrag bitte löschen.",
            local_settings_path,
        )
    if os.environ.get(_REMOVED_DEBUG_DUMP_ENV, "").strip():
        _warn_once(
            _REMOVED_DEBUG_DUMP_ENV,
            "%s wird nicht mehr ausgewertet (Support-Paket ist immer verfügbar) – "
            "Variable bitte entfernen.",
            _REMOVED_DEBUG_DUMP_ENV,
        )


def load_shadow_feed_enabled(
    local_settings: dict,
    local_settings_path: str,
) -> bool:
    """Prod shadow feed recorder (local_settings only; default off)."""
    if "shadow_feed_enabled" not in local_settings:
        return False
    return _validate_ui_bool(
        local_settings.get("shadow_feed_enabled"),
        f"{local_settings_path} (shadow_feed_enabled)",
    )


def load_shadow_feed_retention_days(
    local_settings: dict,
    local_settings_path: str,
) -> int:
    """JSONL retention days for shadow_feed (default 14)."""
    if "shadow_feed_retention_days" not in local_settings:
        return 14
    raw = local_settings.get("shadow_feed_retention_days")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {local_settings_path} "
            "(shadow_feed_retention_days) muss eine ganze Zahl sein."
        ) from exc
    if value < 1:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {local_settings_path} "
            "(shadow_feed_retention_days) muss mindestens 1 sein."
        )
    return value


def load_recorder_enabled(
    local_settings: dict,
    local_settings_path: str,
) -> bool:
    """Whether the cycle recorder is on (default True)."""
    if "recorder_enabled" not in local_settings:
        return True
    return _validate_ui_bool(
        local_settings.get("recorder_enabled"),
        f"{local_settings_path} (recorder_enabled)",
    )


def load_recorder_retention_days(
    local_settings: dict,
    local_settings_path: str,
) -> int:
    """Ring-buffer retention days for cycle recorder (default 7)."""
    if "recorder_retention_days" not in local_settings:
        return 7
    raw = local_settings.get("recorder_retention_days")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {local_settings_path} "
            "(recorder_retention_days) muss eine ganze Zahl sein."
        ) from exc
    if value < 1:
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {local_settings_path} "
            "(recorder_retention_days) muss mindestens 1 sein."
        )
    return value


def load_ui_streamlit_port(raw_config: dict) -> int:
    raw = raw_config.get("ui", {}).get("streamlit_port")
    if raw is None:
        return 8501
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.streamlit_port muss eine ganze Zahl sein."
        ) from exc
    if not 1024 <= value <= 65535:
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.streamlit_port muss zwischen 1024 und 65535 liegen."
        )
    return value


def load_ui_chart_debug_capture_dir(raw_config: dict) -> str:
    raw = raw_config.get("ui", {}).get("chart_debug_capture_dir")
    if raw is None:
        return "chart_debug"
    path = str(raw).strip()
    if not path:
        raise ValueError(
            "Kritischer Konfigurationsfehler: ui.chart_debug_capture_dir darf nicht leer sein."
        )
    return path


# Allowed values of ``ui.start_page``.
START_PAGES = ("cockpit", "monitor")
_START_PAGE_ENV = "EARNIE_DEFAULT_START_PAGE"


def _validate_start_page(raw: object, source: str) -> str:
    value = str(raw).strip().lower() if isinstance(raw, str) else None
    if value not in START_PAGES:
        allowed = " oder ".join(f"„{p}“" for p in START_PAGES)
        raise ValueError(
            f"Kritischer Konfigurationsfehler: {source} muss {allowed} sein, nicht {raw!r}."
        )
    return value


def load_ui_start_page(raw_config: dict, environ: dict | None = None) -> str:
    """Start page: ``ui.start_page``, else ``EARNIE_DEFAULT_START_PAGE``, else monitor; invalid raises."""
    env = os.environ if environ is None else environ
    raw_env = str(env.get(_START_PAGE_ENV) or "").strip()
    packaging_default = (
        _validate_start_page(raw_env, _START_PAGE_ENV) if raw_env else "monitor"
    )
    raw = raw_config.get("ui", {}).get("start_page")
    if raw is None:
        return packaging_default
    return _validate_start_page(raw, "ui.start_page")


def set_ui_start_page(config_path: str, page: str) -> None:
    """Store the user's start page as ``ui.start_page`` in config.json."""
    from settings.json_io import write_json_dict

    value = _validate_start_page(page, "start_page")
    raw = read_json_dict(config_path)
    ui = raw.get("ui")
    if ui is None:
        ui = {}
        raw["ui"] = ui
    elif not isinstance(ui, dict):
        raise ValueError("Kritischer Konfigurationsfehler: ui in config.json muss ein Objekt sein.")
    ui["start_page"] = value
    write_json_dict(config_path, raw)
