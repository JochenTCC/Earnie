"""Hauskonfigurator: Verbraucher, PV, Batterien, Wechselrichter und Wallboxen."""
from __future__ import annotations

import streamlit as st

from runtime_store.persist_paths import resolve_house_profiles_json_path
from ui.help_hint import render_page_title_with_help
from ui.heating_variants_editor import render_heating_variants_editor
from ui.house_config_profile_form import render_house_profile_tab
from ui.planning_battery_form import render_battery_planning_tab
from ui.planning_inverter_form import render_inverter_planning_tab
from ui.planning_pv_form import render_pv_planning_tab
from ui.planning_wallbox_form import render_wallbox_planning_tab

_HOUSE_CONFIG_TAB_KEY = "house_config_active_tab"
_HOUSE_CONFIG_TABS = (
    "Hausprofil",
    "Heizsysteme",
    "Wechselrichter",
    "PV-Felder",
    "Batterien",
    "Wallboxen",
)


def _help_text() -> str:
    return (
        "Backtesting-Planung: Hausprofil, Heizsysteme, Wechselrichter, PV-Felder, Batterien "
        "und Wallboxen. "
        "Szenarien und Live-Zuordnung (Tarife, Entitäts-Referenzen) im Szenarienkonfigurator. "
        "Grundlast = max(2 % Jahresverbrauch, Jahresverbrauch − Summe Verbraucher)."
    )


_CLIMATE_FETCH_BUDGET_S = 30.0
_OPEN_METEO_UNREACHABLE = (
    "Das Open-Meteo-Archiv ist gerade nicht nutzbar, die Klimadaten für Heizung und PV "
    "konnten nicht geladen werden ({reason}). Bitte die Seite in einer Minute neu laden."
)


def render() -> None:
    from data.open_meteo_solar_archive import (
        ClimateFetchBudgetExceeded,
        climate_fetch_budget,
    )
    import requests

    from opendata import ApiUnreachableError

    try:
        with st.spinner(
            "Klimadaten werden ggf. von Open-Meteo geladen (beim ersten Öffnen bis zu 30 s) …"
        ), climate_fetch_budget(_CLIMATE_FETCH_BUDGET_S):
            _render_body()
    except ClimateFetchBudgetExceeded as exc:
        st.error(str(exc))
    except (ApiUnreachableError, requests.RequestException) as exc:
        # Timeout / no connection, or an HTTP error answer (also 429/5xx once the retries are
        # used up). No retry here: reloading the page asks again.
        st.error(_OPEN_METEO_UNREACHABLE.format(reason=exc))


def _render_body() -> None:
    from runtime_store.shadow.mode import is_shadow_config_readonly


    render_page_title_with_help(
        "🏠 Hauskonfigurator",
        _help_text(),
        key="house_config_help",
        page_docs_key="house-config",
    )
    st.caption(f"Datei: `{resolve_house_profiles_json_path()}`")
    if is_shadow_config_readonly():
        st.info(
            "Shadow-Modus: Hauskonfigurator ist schreibgeschützt "
            "(Prod-Config). EHAL-Mapping kann weiterhin ins Runtime-Overlay."
        )

    # Reseed before widget when missing OR None/invalid (deselection leaves key present as None).
    if st.session_state.get(_HOUSE_CONFIG_TAB_KEY) not in _HOUSE_CONFIG_TABS:
        st.session_state[_HOUSE_CONFIG_TAB_KEY] = _HOUSE_CONFIG_TABS[0]
    active = st.segmented_control(
        "Bereich",
        options=list(_HOUSE_CONFIG_TABS),
        key=_HOUSE_CONFIG_TAB_KEY,
        label_visibility="collapsed",
    )
    # Never write widget key after instantiate; next run reseeds before the widget.
    if active not in _HOUSE_CONFIG_TABS:
        active = _HOUSE_CONFIG_TABS[0]

    if active == "Hausprofil":
        render_house_profile_tab()
    elif active == "Heizsysteme":
        render_heating_variants_editor()
    elif active == "PV-Felder":
        render_pv_planning_tab()
    elif active == "Batterien":
        render_battery_planning_tab()
    elif active == "Wallboxen":
        render_wallbox_planning_tab()
    else:
        render_inverter_planning_tab()
