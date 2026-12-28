import os
import json

from runtime_store.dotenv_io import loxone_credentials_configured
from runtime_store.dotenv_loader import load_app_dotenv

load_app_dotenv(override=True)

from runtime_store.persist_paths import (
    resolve_backtesting_scenarios_json_path,
    resolve_components_json_path,
    resolve_config_json_path,
    resolve_house_profiles_json_path,
    resolve_local_settings_json_path,
    resolve_tariffs_json_path,
)
from settings import appliances as appliance_settings
from settings import config_loaders
from settings import flexible_consumers as fc_settings
from settings import live_scenario
from settings import scenarios as scenario_settings
from settings import system_settings
from settings.json_io import read_json_dict

CONFIG_JSON_PATH = resolve_config_json_path()
BACKTESTING_SCENARIOS_JSON_PATH = resolve_backtesting_scenarios_json_path()
LOCAL_SETTINGS_JSON_PATH = resolve_local_settings_json_path()
TARIFFS_JSON_PATH = resolve_tariffs_json_path()
HOUSE_PROFILES_JSON_PATH = resolve_house_profiles_json_path()
COMPONENTS_JSON_PATH = resolve_components_json_path()


def _default_require_loxone_credentials() -> bool:
    from runtime_store.env_vars import is_effective_offline

    if is_effective_offline():
        return False
    return loxone_credentials_configured()


class Config:
    # --- Delegation an settings/*
    _read_json_dict = staticmethod(read_json_dict)
    _consumer_has_daily_target = staticmethod(fc_settings.consumer_has_daily_target)
    _charging_efficiency = staticmethod(fc_settings.charging_efficiency)
    target_kwh_from_rest_soc = staticmethod(fc_settings.target_kwh_from_rest_soc)
    target_kwh_from_day_schedule = staticmethod(fc_settings.target_kwh_from_day_schedule)
    _normalize_appliance = staticmethod(appliance_settings.normalize_appliance)
    _optional_positive = staticmethod(appliance_settings.optional_positive)
    _normalize_appliance_recommendation = staticmethod(
        appliance_settings.normalize_appliance_recommendation
    )
    _normalize_scenario = staticmethod(scenario_settings.normalize_scenario)
    _load_silent_mode = staticmethod(system_settings.load_silent_mode)
    _load_loxone_silent_mode = staticmethod(system_settings.load_loxone_silent_mode)
    _load_ui_fragment_refresh_sec = staticmethod(system_settings.load_ui_fragment_refresh_sec)
    _load_ui_bool = staticmethod(system_settings.load_ui_bool)
    _load_ui_streamlit_port = staticmethod(system_settings.load_ui_streamlit_port)
    _load_ui_chart_debug_capture_dir = staticmethod(
        system_settings.load_ui_chart_debug_capture_dir
    )
    _validate_threshold_power = staticmethod(config_loaders.validate_threshold_power)
    _normalize_runtime_settings_key = staticmethod(
        live_scenario.normalize_runtime_settings_key
    )
    _RUNTIME_REF_KEYS = live_scenario.RUNTIME_REF_KEYS
    _DEPRECATED_RUNTIME_GEO_KEYS = live_scenario.DEPRECATED_RUNTIME_GEO_KEYS
    _DEPRECATED_RUNTIME_FLAT_KEYS = live_scenario.DEPRECATED_RUNTIME_FLAT_KEYS

    def __init__(
        self,
        config_path: str = CONFIG_JSON_PATH,
        backtesting_scenarios_path: str = BACKTESTING_SCENARIOS_JSON_PATH,
        local_settings_path: str = LOCAL_SETTINGS_JSON_PATH,
        tariffs_path: str = TARIFFS_JSON_PATH,
        house_profiles_path: str = HOUSE_PROFILES_JSON_PATH,
        components_path: str = COMPONENTS_JSON_PATH,
        require_loxone_credentials: bool | None = None,
    ):
        self.config_path = config_path
        self.backtesting_scenarios_path = backtesting_scenarios_path
        self.local_settings_path = local_settings_path
        self.tariffs_path = tariffs_path
        self.house_profiles_path = house_profiles_path
        self.components_path = components_path
        if require_loxone_credentials is None:
            require_loxone_credentials = _default_require_loxone_credentials()
        self.require_loxone_credentials = require_loxone_credentials
        self._raw_config = None
        self._components_doc = None
        self._runtime_params_deferred = False
        self._load_all()

    def _load_all(self) -> None:
        self._raw_config = self._load_json()
        self._load_components()
        self._load_env_vars()
        self._load_static_params()
        self._load_dynamic_params()

    def _load_components(self) -> None:
        from house_config.components_store import load_components_document

        self._components_doc = load_components_document(self.components_path)

    def _load_json(self) -> dict:
        if not os.path.exists(self.config_path):
            raise FileNotFoundError(
                f"Kritischer Fehler: Die Konfigurationsdatei '{self.config_path}' wurde nicht gefunden!"
            )

        try:
            return read_json_dict(self.config_path)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Kritischer Fehler: '{self.config_path}' enthält ungültiges JSON: {e}"
            ) from e
        except ValueError as e:
            raise ValueError(
                f"Kritischer Fehler: '{self.config_path}' konnte nicht gelesen werden: {e}"
            ) from e

    def _load_house_profiles_raw(self) -> dict:
        if not os.path.isfile(self.house_profiles_path):
            return {}
        try:
            return read_json_dict(self.house_profiles_path)
        except (OSError, ValueError, json.JSONDecodeError):
            return {}

    def _load_env_vars(self) -> None:
        config_loaders.apply_attrs(
            self,
            config_loaders.load_env_vars(
                require_loxone_credentials=self.require_loxone_credentials
            ),
        )

    def _load_static_params(self) -> None:
        config_loaders.apply_attrs(
            self,
            config_loaders.load_system_and_ui_params(
                self._raw_config,
                local_settings_path=self.local_settings_path,
                config_path=self.config_path,
            ),
        )
        config_loaders.apply_attrs(
            self,
            config_loaders.load_ehal_params(self._raw_config),
        )
        config_loaders.apply_attrs(
            self,
            config_loaders.load_sim_path_params(self._raw_config),
        )

    def get_resolved_runtime_settings(self) -> dict:
        """Aufgelöstes Runtime-Szenario (Entitäts-IDs → flache Parameter)."""
        return dict(self._resolved_runtime_settings)

    def is_runtime_params_deferred(self) -> bool:
        """True während Greenfield-Onboarding, bevor Planungs-Konfiguration vollständig ist."""
        return self._runtime_params_deferred

    def require_runtime_params_loaded(self) -> None:
        """Erzwingt vollständig aufgelöste PV-/Batterie-/Tarif-Parameter (Live-Optimierung)."""
        live_scenario.require_runtime_params_loaded(
            deferred=self._runtime_params_deferred,
            raw_config=self._raw_config,
            components_path=self.components_path,
            tariffs_path=self.tariffs_path,
            house_profiles_path=self.house_profiles_path,
            backtesting_scenarios_path=self.backtesting_scenarios_path,
        )

    def _load_dynamic_params(self) -> None:
        config_loaders.apply_attrs(
            self,
            config_loaders.load_dynamic_params(
                self._raw_config,
                config_path=self.config_path,
                backtesting_scenarios_path=self.backtesting_scenarios_path,
                components_path=self.components_path,
                tariffs_path=self.tariffs_path,
                house_profiles_path=self.house_profiles_path,
            ),
        )

    def get_planning_timezone(self) -> str:
        return str(self.PLANNING_TIMEZONE)

    def is_sunrise_planning_horizon(self) -> bool:
        if self.PLANNING_HORIZON_MODE != "sunrise_window":
            raise ValueError(
                "Unbekannter planning_horizon.mode "
                f"'{self.PLANNING_HORIZON_MODE}' — erwartet 'sunrise_window'."
            )
        return True

    def get(self, name: str, default=None, cast=None):
        value = getattr(self, name, default)
        if value is None:
            value = default
        return cast(value) if cast and value is not None else value

    def get_planning_pv_systems(self) -> list[dict]:
        """PV systems of the live scenario (copies), else one from the scalar PV values, else empty."""
        return live_scenario.get_planning_pv_systems(
            planning_pv_systems=getattr(self, "_planning_pv_systems", None),
            pv_kwp=float(getattr(self, "PV_KWP", 0.0) or 0.0),
            pv_tilt=float(getattr(self, "PV_TILT", 0.0) or 0.0),
            pv_azimuth=float(getattr(self, "PV_AZIMUTH", 0.0) or 0.0),
        )

    def get_planning_inverters(self) -> list[dict]:
        """Resolved inverters referenced by the selected PV systems and batteries (copies)."""
        planning = getattr(self, "_planning_inverters", None)
        if isinstance(planning, list):
            return [dict(item) for item in planning if isinstance(item, dict)]
        return []

    def get_runtime_settings(self) -> dict:
        return live_scenario.runtime_settings_snapshot(self.get)

    def get_battery_params(self) -> dict:
        return live_scenario.battery_params_snapshot(self.get)

    def get_battery_params_list(self) -> list:
        return live_scenario.battery_params_list_snapshot(self.get)

    def get_flexible_consumers(
        self, optimizer_only: bool = False, *, raw_dynamic: bool = False
    ) -> list:
        """Lädt alle konfigurierten flexiblen Verbraucher."""
        return fc_settings.load_flexible_consumers(
            self.get_resolved_runtime_settings(),
            optimizer_only=optimizer_only,
            raw_dynamic=raw_dynamic,
        )

    def get_appliances(self) -> list[dict]:
        """Manuelle Geräte für den Empfehlungsmodus (aus Hausprofil appliance_recommendation)."""
        profile = self.get_resolved_runtime_settings().get("_house_profile")
        if isinstance(profile, dict):
            return appliance_settings.recommendation_appliances_from_profile(profile)
        return []

    def update_appliance_defaults(
        self,
        appliance_id: str,
        *,
        power_kw: float,
        runtime_h: float,
    ) -> None:
        """Persistiert Nennleistung und Laufzeit-Vorbelegung für ein manuelles Gerät."""
        appliance_settings.update_appliance_defaults_from_resolved(
            self.get_resolved_runtime_settings(),
            self.house_profiles_path,
            appliance_id,
            power_kw=power_kw,
            runtime_h=runtime_h,
        )

    def get_appliance_recommendation_settings(self) -> dict:
        """Schwellen für Sterne-Vergabe bei manuellen Geräten."""
        return appliance_settings.normalize_appliance_recommendation(
            self._raw_config.get("appliance_recommendation")
        )

    def update_appliance_recommendation_settings(self, new_settings: dict) -> None:
        self._raw_config = appliance_settings.update_appliance_recommendation_in_file(
            self.config_path,
            self.get_appliance_recommendation_settings(),
            new_settings,
        )

    def get_battery_wear_cent_per_kwh(self, capacity_kwh: float) -> float:
        """Verschleiß [ct/kWh Durchsatz] für MILP; ohne Batterie 0, ``battery_wear`` fehlt: ValueError."""
        return live_scenario.get_battery_wear_cent_per_kwh(
            resolved=self.get_resolved_runtime_settings(),
            live_scenario_id=self.get_live_scenario_id(),
            backtesting_scenarios_path=self.backtesting_scenarios_path,
            capacity_kwh=capacity_kwh,
        )

    def get_push_price_cent(self) -> float | None:
        """Constant of a fixed export tariff [ct/kWh]; ``None`` for other tariffs (slot prices only)."""
        return self.get('K_PUSH_CENT', cast=float)

    def get_feed_in_settings(self, runtime_override: dict | None = None):
        runtime = (
            runtime_override
            if runtime_override is not None
            else self.get_resolved_runtime_settings()
        )
        return live_scenario.get_feed_in_settings(runtime)

    def get_backtesting_feed_in_settings(self, runtime_override: dict | None = None):
        """Einspeise-Settings für Backtesting aus dem Runtime-Szenario oder ``runtime_override``."""
        runtime = (
            runtime_override
            if runtime_override is not None
            else self.get_resolved_runtime_settings()
        )
        return live_scenario.get_backtesting_feed_in_settings(
            runtime,
            load_scenarios_document=self._load_backtesting_scenarios_document,
            load_tariffs_document=self._load_tariffs_document,
        )

    def get_threshold_power(self) -> float:
        """Relativer Leistungsschwellenwert (Anteil von battery_max_power_kw)."""
        return self.get('THRESHOLD_POWER', cast=float)

    def get_global_timeout(self, default: int = 5) -> int:
        return self.get('GLOBAL_TIMEOUT', default=default, cast=int)

    def is_silent_mode(self) -> bool:
        from runtime_store.shadow.mode import is_shadow_mode

        if is_shadow_mode() or self.awaits_mqtt_confirmation():
            return True
        return bool(self.get("SILENT_MODE", default=True))

    def awaits_mqtt_confirmation(self) -> bool:
        """True with MQTT until the user has confirmed the fallback of the smarthome."""
        from runtime_store.ehal_setup import BACKEND_MQTT

        return self.get("EHAL_BACKEND") == BACKEND_MQTT and not self.get(
            "MQTT_SETPOINTS_CONFIRMED", default=False
        )

    def is_loxone_silent_mode(self) -> bool:
        return self.is_silent_mode()


    def get_ehal_http_port(self) -> int:
        """Daemon HTTP port; env ``EARNIE_EHAL_HTTP_PORT`` or legacy ``…_LOXONE_…``."""
        from runtime_store.env_vars import read_env

        raw = read_env("EHAL_HTTP_PORT") or read_env("EHAL_LOXONE_HTTP_PORT")
        if raw:
            try:
                value = int(raw)
            except ValueError as exc:
                raise ValueError(
                    "Umgebungsvariable EARNIE_EHAL_HTTP_PORT "
                    "(oder EARNIE_EHAL_LOXONE_HTTP_PORT) muss eine "
                    f"ganze Zahl sein, erhalten: {raw!r}."
                ) from exc
            if not 1024 <= value <= 65535:
                raise ValueError(
                    "Umgebungsvariable EARNIE_EHAL_HTTP_PORT "
                    "(oder EARNIE_EHAL_LOXONE_HTTP_PORT) muss "
                    "zwischen 1024 und 65535 liegen."
                )
            return value
        return int(
            self.get("EHAL_HTTP_PORT", default=self.get("EHAL_LOXONE_HTTP_PORT", default=8541))
        )

    def get_ehal_loxone_http_port(self) -> int:
        """Deprecated alias for :meth:`get_ehal_http_port`."""
        return self.get_ehal_http_port()

    def get_ui_fragment_charts_sec(self) -> int:
        return int(self.get("UI_FRAGMENT_REFRESH_CHARTS_SEC", default=60))

    def get_ui_fragment_status_sec(self) -> int:
        return int(self.get("UI_FRAGMENT_REFRESH_STATUS_SEC", default=10))

    def get_ui_main_sync_poll_sec(self) -> int:
        return int(self.get("UI_MAIN_SYNC_POLL_SEC", default=15))

    def get_ui_chart_debug_capture_dir(self) -> str:
        return str(self.get("UI_CHART_DEBUG_CAPTURE_DIR", default="chart_debug"))

    def get_ui_chart_aspect_ratio(self, chart_id: str) -> float:
        ratios = self.UI_CHART_ASPECT_RATIOS
        if chart_id not in ratios:
            raise ValueError(f"Unbekannte Chart-Kennung für das Seitenverhältnis: {chart_id!r}.")
        return float(ratios[chart_id])

    def is_shadow_feed_enabled(self) -> bool:
        return bool(self.get("SHADOW_FEED_ENABLED", default=False))

    def get_shadow_feed_retention_days(self) -> int:
        return int(self.get("SHADOW_FEED_RETENTION_DAYS", default=14))

    def is_recorder_enabled(self) -> bool:
        return bool(self.get("RECORDER_ENABLED", default=True))

    def get_recorder_retention_days(self) -> int:
        return int(self.get("RECORDER_RETENTION_DAYS", default=7))

    def get_ui_streamlit_port(self) -> int:
        return int(self.get("UI_STREAMLIT_PORT", default=8501))

    def get_ui_price_forecast_page_enabled(self) -> bool:
        return bool(self.get("UI_PRICE_FORECAST_PAGE_ENABLED", default=False))

    def get_ui_start_page(self) -> str:
        """``cockpit`` or ``monitor`` (``ui.start_page``, else ``EARNIE_DEFAULT_START_PAGE``)."""
        value = self.get("UI_START_PAGE")
        if value not in system_settings.START_PAGES:
            raise RuntimeError(f"UI_START_PAGE not loaded from config.json (got {value!r}).")
        return value

    def set_ui_start_page(self, page: str) -> None:
        """Store the user's start page in config.json (``ui.start_page``)."""
        system_settings.set_ui_start_page(self.config_path, page)
        self._load_all()

    def get_scenario_explorer_conf(self) -> dict:
        """Die geladenen Werte des Blocks ``scenario_explorer_conf`` als dict."""
        return live_scenario.scenario_explorer_conf_snapshot(self)

    def get_scenario_settings(self) -> dict:
        """Lädt Szenario-Parameter als {id: settings}-Dict (Abwärtskompatibilität)."""
        return {scenario["id"]: scenario["settings"] for scenario in self.get_scenarios()}

    def _load_backtesting_scenarios_document(self) -> dict:
        return scenario_settings.load_backtesting_scenarios_document(
            self.backtesting_scenarios_path
        )

    def _load_tariffs_document(self) -> dict:
        return read_json_dict(self.tariffs_path)

    def get_backtesting_cbc_gap_rel(self) -> float:
        return scenario_settings.get_backtesting_cbc_gap_rel(self.backtesting_scenarios_path)

    def get_backtesting_commit_hours(self) -> int:
        return scenario_settings.get_backtesting_commit_hours(self.backtesting_scenarios_path)

    def get_backtesting_cbc_strict_time_limit_sec(self) -> float:
        return scenario_settings.get_backtesting_cbc_strict_time_limit_sec(
            self.backtesting_scenarios_path
        )

    def get_backtesting_milp_solver(self) -> str:
        return scenario_settings.get_backtesting_milp_solver(
            self.backtesting_scenarios_path
        )

    def get_backtesting_disable_horizon_soc_anchor(self) -> bool:
        return scenario_settings.get_backtesting_disable_horizon_soc_anchor(
            self.backtesting_scenarios_path
        )

    def get_backtesting_sunrise_full_horizon_trial(self) -> bool:
        return scenario_settings.get_backtesting_sunrise_full_horizon_trial(
            self.backtesting_scenarios_path
        )

    def _load_backtesting_scenarios_entries(self) -> list:
        return scenario_settings.load_backtesting_scenarios_entries(
            self.backtesting_scenarios_path,
            self._raw_config,
        )

    def get_scenarios(self) -> list[dict]:
        """Lädt alle Backtesting-Szenarien aus backtesting_scenarios.json."""
        raw = self._load_backtesting_scenarios_entries()
        if not raw:
            return []
        return [
            scenario_settings.normalize_scenario(entry, index)
            for index, entry in enumerate(raw)
        ]

    def get_scenario_labels(self) -> dict[str, str]:
        """Anzeigenamen für Scenario-Exploration-Szenarien."""
        return {scenario["id"]: scenario["label"] for scenario in self.get_scenarios()}

    def get_live_scenario_id(self) -> str:
        from house_config.scenario_resolution import get_live_scenario_id

        return get_live_scenario_id(self._raw_config)

    def get_batteries(self) -> list[dict]:
        from house_config.entity_resolution import batteries_by_id

        return list(batteries_by_id(self._components_doc).values())

    def get_pv_systems(self) -> list[dict]:
        from house_config.entity_resolution import pv_systems_by_id

        return list(pv_systems_by_id(self._components_doc).values())

    def get_inverters(self) -> list[dict]:
        from house_config.inverter import inverters_by_id

        return list(inverters_by_id(self._components_doc).values())

    def get_components_catalog(self) -> dict:
        """Normalisiertes components.json (inverters[], batteries[], pv_systems[])."""
        return dict(self._components_doc)

    def resolve_scenario_settings_dict(self, settings: dict) -> dict:
        return self._resolve_scenario_settings_dict(settings)

    def _resolve_scenario_settings_dict(self, settings: dict) -> dict:
        return live_scenario.resolve_scenario_settings_dict(
            settings,
            raw_config=self._raw_config,
            components_path=self.components_path,
            tariffs_path=self.tariffs_path,
            house_profiles_path=self.house_profiles_path,
        )

    def get_backtesting_scenarios(self) -> dict[str, dict]:
        """Aktivierte Szenarien aus backtesting_scenarios.json, aufgelöst, nach ID."""
        scenarios = self.get_scenarios()
        live_scenario.ensure_live_scenario_enabled(scenarios, self.get_live_scenario_id())
        return live_scenario.get_backtesting_scenarios(
            scenarios,
            resolve_settings=self._resolve_scenario_settings_dict,
        )

    def get_value(self, name: str, default=None, cast=None):
        return self.get(name, default=default, cast=cast)

    def reload(self) -> None:
        self._load_all()

    def update_live_scenario_settings(self, new_settings: dict) -> None:
        """Aktualisiert Entitäts-Referenzen im Ist-Szenario (backtesting_scenarios.json)."""
        live_scenario.update_live_scenario_settings(
            backtesting_scenarios_path=self.backtesting_scenarios_path,
            live_scenario_id=self.get_live_scenario_id(),
            new_settings=new_settings,
        )
        self._load_dynamic_params()

    def set_live_scenario_id(self, scenario_id: str) -> None:
        """Setzt live_scenario_id in config.json (Szenario muss existieren)."""
        live_scenario.set_live_scenario_id(
            config_path=self.config_path,
            backtesting_scenarios_path=self.backtesting_scenarios_path,
            scenario_id=scenario_id,
        )
        self._load_all()

    def update_runtime_settings(self, new_settings: dict) -> None:
        """Alias für update_live_scenario_settings."""
        self.update_live_scenario_settings(new_settings)


def get_resolved_runtime_settings() -> dict:
    return CONFIG.get_resolved_runtime_settings()


def is_runtime_params_deferred() -> bool:
    return CONFIG.is_runtime_params_deferred()


def require_runtime_params_loaded() -> None:
    CONFIG.require_runtime_params_loaded()


CONFIG = Config(require_loxone_credentials=_default_require_loxone_credentials())


def reinit_config(require_loxone_credentials: bool | None = None) -> None:
    """Löst die Config-Pfade neu auf und ersetzt ``CONFIG``."""
    global CONFIG, CONFIG_JSON_PATH, BACKTESTING_SCENARIOS_JSON_PATH, LOCAL_SETTINGS_JSON_PATH
    global TARIFFS_JSON_PATH, HOUSE_PROFILES_JSON_PATH, COMPONENTS_JSON_PATH
    CONFIG_JSON_PATH = resolve_config_json_path()
    BACKTESTING_SCENARIOS_JSON_PATH = resolve_backtesting_scenarios_json_path()
    LOCAL_SETTINGS_JSON_PATH = resolve_local_settings_json_path()
    TARIFFS_JSON_PATH = resolve_tariffs_json_path()
    HOUSE_PROFILES_JSON_PATH = resolve_house_profiles_json_path()
    COMPONENTS_JSON_PATH = resolve_components_json_path()
    if require_loxone_credentials is None:
        require_loxone_credentials = _default_require_loxone_credentials()
    CONFIG = Config(
        config_path=CONFIG_JSON_PATH,
        backtesting_scenarios_path=BACKTESTING_SCENARIOS_JSON_PATH,
        local_settings_path=LOCAL_SETTINGS_JSON_PATH,
        tariffs_path=TARIFFS_JSON_PATH,
        house_profiles_path=HOUSE_PROFILES_JSON_PATH,
        components_path=COMPONENTS_JSON_PATH,
        require_loxone_credentials=require_loxone_credentials,
    )


def get(name: str, default=None, cast=None):
    return CONFIG.get(name, default=default, cast=cast)


def get_runtime_settings() -> dict:
    return CONFIG.get_runtime_settings()


def get_battery_params() -> dict:
    return CONFIG.get_battery_params()


def get_battery_params_list() -> list:
    return CONFIG.get_battery_params_list()


def get_flexible_consumers(optimizer_only: bool = False, *, raw_dynamic: bool = False) -> list:
    return CONFIG.get_flexible_consumers(optimizer_only=optimizer_only, raw_dynamic=raw_dynamic)


def get_appliances() -> list[dict]:
    return CONFIG.get_appliances()


def get_appliance_recommendation_settings() -> dict:
    return CONFIG.get_appliance_recommendation_settings()


def update_appliance_recommendation_settings(new_settings: dict) -> None:
    return CONFIG.update_appliance_recommendation_settings(new_settings)


def get_battery_wear_cent_per_kwh(capacity_kwh: float) -> float:
    return CONFIG.get_battery_wear_cent_per_kwh(capacity_kwh)


def get_push_price_cent() -> float | None:
    return CONFIG.get_push_price_cent()


def get_feed_in_settings(runtime_override: dict | None = None):
    return CONFIG.get_feed_in_settings(runtime_override=runtime_override)


def get_backtesting_feed_in_settings(runtime_override: dict | None = None):
    return CONFIG.get_backtesting_feed_in_settings(runtime_override=runtime_override)


def get_threshold_power() -> float:
    return CONFIG.get_threshold_power()


def get_planning_timezone() -> str:
    return CONFIG.get_planning_timezone()


def is_sunrise_planning_horizon() -> bool:
    return CONFIG.is_sunrise_planning_horizon()


def get_global_timeout(default: int = 5) -> int:
    return CONFIG.get_global_timeout(default=default)


def is_silent_mode() -> bool:
    return CONFIG.is_silent_mode()


def is_loxone_silent_mode() -> bool:
    return CONFIG.is_loxone_silent_mode()


def awaits_mqtt_confirmation() -> bool:
    return CONFIG.awaits_mqtt_confirmation()



def get_ehal_http_port() -> int:
    return CONFIG.get_ehal_http_port()


def get_ehal_loxone_http_port() -> int:
    """Deprecated alias for :func:`get_ehal_http_port`."""
    return CONFIG.get_ehal_http_port()


def get_ui_fragment_charts_sec() -> int:
    return CONFIG.get_ui_fragment_charts_sec()


def get_ui_fragment_status_sec() -> int:
    return CONFIG.get_ui_fragment_status_sec()


def get_ui_main_sync_poll_sec() -> int:
    return CONFIG.get_ui_main_sync_poll_sec()


def get_ui_chart_debug_capture_dir() -> str:
    return CONFIG.get_ui_chart_debug_capture_dir()


def get_ui_chart_aspect_ratio(chart_id: str) -> float:
    return CONFIG.get_ui_chart_aspect_ratio(chart_id)


def is_shadow_feed_enabled() -> bool:
    return CONFIG.is_shadow_feed_enabled()


def get_shadow_feed_retention_days() -> int:
    return CONFIG.get_shadow_feed_retention_days()


def is_recorder_enabled() -> bool:
    return CONFIG.is_recorder_enabled()


def get_recorder_retention_days() -> int:
    return CONFIG.get_recorder_retention_days()


def get_ui_streamlit_port() -> int:
    return CONFIG.get_ui_streamlit_port()


def get_ui_price_forecast_page_enabled() -> bool:
    return CONFIG.get_ui_price_forecast_page_enabled()


def get_ui_start_page() -> str:
    return CONFIG.get_ui_start_page()


def set_ui_start_page(page: str) -> None:
    CONFIG.set_ui_start_page(page)


def get_scenario_explorer_conf() -> dict:
    return CONFIG.get_scenario_explorer_conf()


def get_scenario_settings() -> dict:
    return CONFIG.get_scenario_settings()


def get_scenarios() -> list[dict]:
    return CONFIG.get_scenarios()


def get_scenario_labels() -> dict[str, str]:
    return CONFIG.get_scenario_labels()


def get_live_scenario_id() -> str:
    return CONFIG.get_live_scenario_id()


def get_backtesting_scenarios() -> dict[str, dict]:
    return CONFIG.get_backtesting_scenarios()


def get_batteries() -> list[dict]:
    return CONFIG.get_batteries()


def get_pv_systems() -> list[dict]:
    return CONFIG.get_pv_systems()


def get_inverters() -> list[dict]:
    return CONFIG.get_inverters()


def get_planning_pv_systems() -> list[dict]:
    return CONFIG.get_planning_pv_systems()


def get_planning_inverters() -> list[dict]:
    return CONFIG.get_planning_inverters()


def get_backtesting_cbc_gap_rel() -> float:
    return CONFIG.get_backtesting_cbc_gap_rel()


def get_backtesting_commit_hours() -> int:
    return CONFIG.get_backtesting_commit_hours()


def get_backtesting_cbc_strict_time_limit_sec() -> float:
    return CONFIG.get_backtesting_cbc_strict_time_limit_sec()


def get_backtesting_milp_solver() -> str:
    return CONFIG.get_backtesting_milp_solver()


def get_backtesting_disable_horizon_soc_anchor() -> bool:
    return CONFIG.get_backtesting_disable_horizon_soc_anchor()


def get_backtesting_sunrise_full_horizon_trial() -> bool:
    return CONFIG.get_backtesting_sunrise_full_horizon_trial()


def get_value(name: str, default=None, cast=None):
    return CONFIG.get_value(name, default=default, cast=cast)


def reload_config() -> None:
    """Lädt config.json neu (z. B. vor jedem main.py-Durchlauf oder in der App)."""
    CONFIG.reload()


def update_runtime_settings(new_settings: dict) -> None:
    return CONFIG.update_runtime_settings(new_settings)


def update_live_scenario_settings(new_settings: dict) -> None:
    return CONFIG.update_live_scenario_settings(new_settings)


def set_live_scenario_id(scenario_id: str) -> None:
    return CONFIG.set_live_scenario_id(scenario_id)


def update_appliance_defaults(
    appliance_id: str,
    *,
    power_kw: float,
    runtime_h: float,
) -> None:
    return CONFIG.update_appliance_defaults(
        appliance_id, power_kw=power_kw, runtime_h=runtime_h
    )
