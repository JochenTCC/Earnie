"""Seiten-Registry für die native Menüstruktur (st.navigation / st.Page).

Das Env-/Config-Gating (EARNIE_UI_MODES)
steuert, welche Seiten registriert werden: Betrieb (Cockpit, Monitor, Manuelle Geräte)
braucht ``sunset2sunset``; Daemon Control braucht ``live_environment``;
Szenario-Explorer und Preis-Prognose (Dev) folgen ihren Keys.
Konfigurations-Seiten bleiben über Setup-Readiness gesteuert.
Das Ist-Szenario wird im Szenarienkonfigurator gepflegt (``live_scenario_id``).

Nach Minimal-Bootstrap (Greenfield) sind bis zur vollständigen Planungs-
Konfiguration nur Hauskonfigurator und ggf. Daemon Control sichtbar
(Szenarienkonfigurator nach Hausprofil). Danach wird Szenario-Explorer freigeschaltet;
Betrieb erst nach vollständiger Loxone-Merker-Konfiguration und wenn
``sunset2sunset`` in EARNIE_UI_MODES steht. Startseite im Betrieb ist Cockpit oder
Monitor (``config.get_ui_start_page``: ``ui.start_page``, sonst
``EARNIE_DEFAULT_START_PAGE``, sonst Monitor).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from ui.setup_readiness import (
    has_house_profile,
    is_betrieb_unlocked,
    is_planning_ready,
    is_scenario_editor_unlocked,
    is_setup_navigation_restricted,
)

SECTION_BETRIEB = "Betrieb"
SECTION_KONFIGURATION = "Konfiguration"
SECTION_ECHTZEIT = "Daemon Control"

_VA_OFFLINE_NOTICE = (
    "Analyse Verbrauch & Kosten ist ohne Live-Verbindung zur Smarthome-Steuerung "
    "nicht verfügbar (EARNIE_OFFLINE oder unvollständiges Ist-Szenario). "
    "Bitte Ist-Szenario im Szenarienkonfigurator vervollständigen bzw. "
    "Offline-Modus deaktivieren."
)


@dataclass(frozen=True)
class PageSpec:
    """Beschreibt eine registrierbare Seite unabhängig von Streamlit."""

    render: Callable[[], None]
    title: str
    icon: str
    section: str
    url_path: str
    default: bool = False


def wrap_offline_stub(
    render: Callable[[], None],
    notice: str,
    *,
    is_offline: Callable[[], bool] | None = None,
) -> Callable[[], None]:
    """Keep the nav entry; show ``notice`` instead of ``render`` when offline."""

    def _wrapped() -> None:
        import streamlit as st

        from runtime_store.env_vars import is_effective_offline

        offline_fn = is_offline or is_effective_offline
        if offline_fn():
            st.warning(notice)
            return
        render()

    return _wrapped


def with_data_credit(spec: PageSpec) -> Callable[[], None]:
    """``spec.render`` plus the credit line of the page's data sources (``ui/data_credit.py``)."""

    def _render() -> None:
        from ui.data_credit import render_data_credit

        spec.render()
        render_data_credit(spec.url_path)

    return _render


def _konfiguration_core_specs(
    *, house_config_default: bool, setup_default: bool = False
) -> list[PageSpec]:
    from ui.pages import (
        page_house_config,
        page_scenario_editor,
        page_setup_assistant,
        page_tariffs,
    )

    specs = [
        PageSpec(
            page_setup_assistant.render,
            "Einrichtung",
            "🧭",
            SECTION_KONFIGURATION,
            "setup",
            default=setup_default,
        ),
        PageSpec(
            page_house_config.render,
            "Hauskonfigurator",
            "🏠",
            SECTION_KONFIGURATION,
            "house-config",
            default=house_config_default,
        ),
    ]
    if is_scenario_editor_unlocked():
        specs.append(
            PageSpec(
                page_scenario_editor.render,
                "Szenarienkonfigurator",
                "🧪",
                SECTION_KONFIGURATION,
                "scenario-editor",
            )
        )
        specs.append(
            PageSpec(
                page_tariffs.render,
                "Tarife",
                "💶",
                SECTION_KONFIGURATION,
                "tariffs",
            )
        )
    return specs


def _echtzeit_page_specs(
    *, include_daemon_pages: bool = True, smarthome_backend_default: bool = False
) -> list[PageSpec]:
    from ui.pages import page_daemon, page_loxone_debug, page_smarthome_backend

    specs = [
        PageSpec(
            page_smarthome_backend.render,
            "Smarthome-Backend",
            "📡",
            SECTION_ECHTZEIT,
            "smarthome-backend",
            default=smarthome_backend_default,
        ),
    ]
    if include_daemon_pages:
        specs.extend(
            [
                PageSpec(
                    page_loxone_debug.render,
                    "EHAL-Com",
                    "🔗",
                    SECTION_ECHTZEIT,
                    "ehal-com",
                ),
                PageSpec(
                    page_daemon.render,
                    "Optimierer-Dienst",
                    "🛠️",
                    SECTION_ECHTZEIT,
                    "optimizer-daemon",
                ),
            ]
        )
    return specs


def _append_konfiguration_and_echtzeit(
    specs: list[PageSpec],
    enabled_mode_keys: list[str],
    *,
    house_config_default: bool,
    setup_default: bool = False,
    force_echtzeit: bool = False,
    scenario_explorer: PageSpec | None = None,
    smarthome_backend_default: bool = False,
) -> None:
    specs.extend(
        _konfiguration_core_specs(
            house_config_default=house_config_default, setup_default=setup_default
        )
    )
    show_daemon = force_echtzeit or "live_environment" in enabled_mode_keys
    if scenario_explorer is not None:
        specs.append(scenario_explorer)
    if show_daemon:
        # Optimierer-Dienst/EHAL-Com stay hidden until a Smarthome-Backend is
        # chosen — Smarthome-Backend now owns that step (used to be EHAL-Com's
        # inline backend selector). Applied unconditionally, not just during
        # onboarding: the blocking first-run gate (setup_dotenv.render_ehal_setup_page)
        # intentionally stays deferred for a mature config that has never had a
        # backend configured (see runtime_store/dotenv_io.py::loxone_setup_deferred),
        # so it alone would leave these pages reachable without SB ever configured.
        from ui.setup_readiness import needs_sb_setup

        include_daemon_pages = not needs_sb_setup()
        specs.extend(
            _echtzeit_page_specs(
                include_daemon_pages=include_daemon_pages,
                smarthome_backend_default=smarthome_backend_default,
            )
        )


def _restricted_page_specs(enabled_mode_keys: list[str]) -> list[PageSpec]:
    # Onboarding always needs daemon / EHAL-Com pages, even when EARNIE_UI_MODES
    # is explorer-only (no live_environment key). Community Cloud demo stays
    # config-only (no forced Daemon).
    from runtime_store.cloud_demo import is_cloud_demo

    # live_environment: a real backend connection is the prerequisite for
    # everything else (house-profile appliance wiring benefits from having
    # entities available), so land on Smarthome-Backend first. Otherwise
    # (e.g. scenario_explorer-only planning/demo setups, no real hardware
    # expected) land on the setup assistant („Einrichtung“) while no house profile
    # exists, then on the Hauskonfigurator (Cloud demo: „Start in der Einrichtung“).
    live_environment_active = "live_environment" in enabled_mode_keys
    planning_start = not live_environment_active
    profile_exists = has_house_profile()
    specs: list[PageSpec] = []
    _append_konfiguration_and_echtzeit(
        specs,
        enabled_mode_keys,
        house_config_default=planning_start and profile_exists,
        setup_default=planning_start and not profile_exists,
        force_echtzeit=not is_cloud_demo(),
        smarthome_backend_default=live_environment_active,
    )
    return _ensure_one_default(specs)


def _user_test_page_specs() -> list[PageSpec]:
    """User test environment: only setting up the house; the costs are calculated later."""
    core = _konfiguration_core_specs(house_config_default=False, setup_default=True)
    return [spec for spec in core if spec.url_path in ("setup", "house-config")]


def _ensure_one_default(specs: list[PageSpec]) -> list[PageSpec]:
    """If no page is default, mark the first as default."""
    if not specs or any(s.default for s in specs):
        return specs
    first = specs[0]
    return [
        PageSpec(
            first.render,
            first.title,
            first.icon,
            first.section,
            first.url_path,
            default=True,
        ),
        *specs[1:],
    ]


def _betrieb_page_specs(enabled_mode_keys: list[str]) -> list[PageSpec]:
    import config
    from ui.pages import page_cockpit, page_consumer_analysis, page_devices, page_home

    start_page = config.get_ui_start_page()
    specs = [
        PageSpec(
            page_home.render,
            "Cockpit",
            "🏡",
            SECTION_BETRIEB,
            "cockpit",
            default=start_page == "cockpit",
        ),
        PageSpec(
            page_cockpit.render,
            "Monitor",
            "🔋",
            SECTION_BETRIEB,
            "monitor",
            default=start_page == "monitor",
        ),
        PageSpec(
            page_devices.render,
            "Manuelle Geräte",
            "🔌",
            SECTION_BETRIEB,
            "devices",
        ),
    ]
    if "live_environment" in enabled_mode_keys:
        specs.append(
            PageSpec(
                wrap_offline_stub(
                    page_consumer_analysis.render,
                    _VA_OFFLINE_NOTICE,
                ),
                "Analyse Verbrauch & Kosten",
                "📈",
                SECTION_BETRIEB,
                "consumer-analysis",
            )
        )
    return specs


def _price_forecast_spec(*, is_default: bool) -> PageSpec:
    from ui.pages import page_price_forecast

    return PageSpec(
        page_price_forecast.render,
        "Preis-Prognose (Dev)",
        "💹",
        SECTION_BETRIEB,
        "price-forecast",
        default=is_default,
    )


def _scenario_explorer_spec(*, is_default: bool) -> PageSpec:
    from ui.pages import page_backtesting

    return PageSpec(
        page_backtesting.render,
        "Szenario-Explorer",
        "📊",
        SECTION_KONFIGURATION,
        "scenario-explorer",
        default=is_default,
    )


def build_page_specs(enabled_mode_keys: list[str]) -> list[PageSpec]:
    """Liefert die zu registrierenden Seiten anhand des Modus-Gatings."""
    from runtime_store.user_test import is_user_test

    if is_user_test():
        return _user_test_page_specs()
    if is_setup_navigation_restricted():
        return _restricted_page_specs(enabled_mode_keys)

    specs: list[PageSpec] = []
    betrieb_shown = (
        is_betrieb_unlocked() and "sunset2sunset" in enabled_mode_keys
    )
    if betrieb_shown:
        specs.extend(_betrieb_page_specs(enabled_mode_keys))

    if "price_forecast" in enabled_mode_keys:
        specs.append(
            _price_forecast_spec(
                is_default=not betrieb_shown and not any(s.default for s in specs),
            )
        )

    scenario_explorer: PageSpec | None = None
    if "scenario_explorer" in enabled_mode_keys and is_planning_ready():
        scenario_explorer = _scenario_explorer_spec(
            is_default=not any(s.default for s in specs),
        )

    # Without another start page the house configurator is it (not the first page of the
    # section, which is the setup assistant).
    _append_konfiguration_and_echtzeit(
        specs,
        enabled_mode_keys,
        house_config_default=not any(s.default for s in specs) and scenario_explorer is None,
        scenario_explorer=scenario_explorer,
    )
    return _ensure_one_default(specs)


# Populated each script run by ``build_navigation`` (callable pages have no
# file path, so ``st.switch_page`` must receive the ``st.Page`` object). Kept in the
# session: sessions with other enabled pages must not see each other's map.
_NAV_PAGES_SESSION_KEY = "_nav_pages_by_url"

# ``url_path`` of the session's start page. Streamlit addresses the start page by the empty
# URL path (and derives the page hash from it), so moving the start page to another page
# would swap the page under every session that is on either of the two.
_NAV_SESSION_DEFAULT_KEY = "_nav_session_default_url"


def keep_session_default(specs: list[PageSpec], session_default: str | None) -> list[PageSpec]:
    """Keep the session's start page while it is still registered.

    Readiness can change the start page between two runs (house configurator while setup is
    incomplete, Szenario-Explorer once planning is ready). Without this the next rerun of a
    user editing on ``/`` would show the new start page, and a user who then opened the new
    start page from the sidebar would see its URL path change under them. A new session
    (``session_default`` None) gets the start page of ``build_page_specs``.
    """
    if not session_default or session_default not in {s.url_path for s in specs}:
        return specs
    return [replace(s, default=s.url_path == session_default) for s in specs]


def _nav_pages_by_url() -> dict[str, object]:
    import streamlit as st

    return st.session_state.setdefault(_NAV_PAGES_SESSION_KEY, {})


def nav_page(url_path: str):
    """The ``st.Page`` registered under the stable ``url_path`` (for ``st.page_link``)."""
    pages = _nav_pages_by_url()
    page = pages.get(url_path)
    if page is None:
        available = ", ".join(sorted(pages)) or "(none)"
        raise RuntimeError(
            f"Page {url_path!r} is not in the current navigation. "
            f"Available: {available}"
        )
    return page


def switch_to_page(url_path: str) -> None:
    """Switch to a registered nav page by stable ``url_path`` (not a file path)."""
    import streamlit as st

    st.switch_page(nav_page(url_path))


def _start_page_alias(spec: PageSpec, start_page):
    """Hidden page at the start page's own ``url_path`` that switches to the start page.

    Streamlit serves the start page only at ``/`` and ignores its ``url_path``; without the
    alias a bookmark such as ``/monitor`` shows „Page not found“ while the Monitor is the
    start page.
    """
    import streamlit as st

    def _redirect() -> None:
        st.switch_page(start_page)

    return st.Page(
        _redirect,
        title=spec.title,
        icon=spec.icon,
        url_path=spec.url_path,
        visibility="hidden",
    )


def build_navigation(enabled_mode_keys: list[str]):
    """Erzeugt die st.navigation-Struktur aus den aktiven Seiten-Specs."""
    import streamlit as st

    sections: dict[str, list] = {}
    pages_by_url: dict[str, object] = {}
    specs = keep_session_default(
        build_page_specs(enabled_mode_keys),
        st.session_state.get(_NAV_SESSION_DEFAULT_KEY),
    )
    for spec in specs:
        page = st.Page(
            with_data_credit(spec),
            title=spec.title,
            icon=spec.icon,
            url_path="" if spec.default else spec.url_path,
            default=spec.default,
        )
        sections.setdefault(spec.section, []).append(page)
        pages_by_url[spec.url_path] = page
        if spec.default:
            sections[spec.section].append(_start_page_alias(spec, page))
    st.session_state[_NAV_PAGES_SESSION_KEY] = pages_by_url
    st.session_state[_NAV_SESSION_DEFAULT_KEY] = next(s.url_path for s in specs if s.default)
    return st.navigation(sections)
