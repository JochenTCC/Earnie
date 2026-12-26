"""Page specs for the credit tests, independent of the setup state."""
from __future__ import annotations

from ui import navigation


def all_page_specs() -> dict[str, navigation.PageSpec]:
    """Every page the app can register, by ``url_path``."""
    specs = [
        *navigation._betrieb_page_specs(["live_environment"]),
        *navigation._konfiguration_core_specs(house_config_default=False),
        *navigation._echtzeit_page_specs(),
        navigation._price_forecast_spec(is_default=False),
        navigation._scenario_explorer_spec(is_default=False),
    ]
    return {spec.url_path: spec for spec in specs}


def page_spec(url_path: str) -> navigation.PageSpec:
    return all_page_specs()[url_path]
