"""Smarthome-Backend (SB): discover, select, and configure the live-environment hub.

Runs both as a normal nav page (Daemon Control → Smarthome-Backend) and as the
blocking first-run screen (``ui.setup_dotenv.render_ehal_setup_page``) once
planning is complete and no backend is configured yet — same implementation,
one place to pick/verify a backend. See docs/dev/done/smarthome-backend-page.md.
"""
from __future__ import annotations

import os

from integrations.ha_supervisor import is_homeassistant_addon_context
from integrations.integration_scanner import (
    DiscoveredBackend,
    is_bridge_network_without_lan_subnet,
    parse_lan_subnet_cidr,
    resolve_scan_hosts,
    scan_for_backends,
)
from runtime_store.ehal_setup import (
    BACKEND_HA,
    BACKEND_LOXONE,
    BACKEND_OPENEMS,
    active_ehal_backend,
    backend_label,
)
from runtime_store.install_context import install_context_target_kinds
from runtime_store.loxone_callback_status import format_loxone_callback_caption
from ui.ehal_connection import (
    render_anbindung_section,
    render_ha_connection_form,
    render_openems_connection_form,
)
from ui.flash import flash
from ui.frontend import st
from ui.help_hint import render_page_title_with_help
from ui.setup_dotenv import (
    LOXONE_IP_PENDING_KEY,
    render_loxone_credentials_form,
    render_loxone_verify_results,
)
from ui.setup_readiness import is_sb_configured

_SB_HELP = (
    "Wählt und verbindet die Smarthome-Steuerung (Loxone, Home Assistant oder "
    "OpenEMS) für den Live-Betrieb. Ohne Backend bleiben EHAL-Com, "
    "Optimierer-Dienst und der automatische Verbraucher-/EHAL-Import deaktiviert."
)

PAGE_TITLE = "📡 Smarthome-Backend"
RELEASED_CAPTION = "EHAL-Com und Optimierer-Dienst sind freigeschaltet."
NOTHING_FOUND = (
    "Kein Smarthome-Backend gefunden. Bis zur Auswahl bleiben der "
    "automatische Verbraucher-/EHAL-Import sowie EHAL-Com und "
    "Optimierer-Dienst deaktiviert."
)
LAN_SUBNET_HINT = (
    "Die Container-IP liegt im Docker-Bereich (`172.16.0.0/12`). "
    "Ohne Heimnetz-Angabe würde eine erweiterte Suche das Docker-Netz "
    "scannen. Bitte LAN-CIDR eintragen (z. B. `192.168.178.0/24`) — "
    "siehe Dokumentation *Einrichtung → Container-Betrieb*."
)
LAN_SUBNET_INVALID = "Ungültig — erwartet wird z. B. `192.168.178.0/24`."
BRIDGE_HA_HINT = (
    "Im Docker-Bridge-Netz erreicht mDNS oft kein Home Assistant. Das ist für Earnie "
    "unkritisch: Home Assistant ruft Earnie auf, es braucht keine URL und kein Token. "
    "Home Assistant direkt wählen "
    "(Hinweis in der Doku: *Einrichtung → Container-Betrieb*)."
)
ACTIVE_SCAN_HINT = (
    "Zusätzlich per aktivem Portscan nach OpenEMS suchen? Kann im "
    "Heimnetz Firewall-/IDS-Warnungen auslösen (z. B. UniFi)."
)


def no_import_text(backend: str) -> str:
    return (
        "Automatischer Verbraucher-/EHAL-Import ist für "
        f"{backend_label(backend)} noch nicht verfügbar."
    )


def shadow_caption(config_readonly: bool) -> str:
    if config_readonly:
        return (
            "Struktur-Scan, Greenfield-Import und Backend-Wechsel sind im "
            "Shadow-Modus deaktiviert (Konfiguration schreibgeschützt)."
        )
    return (
        "Struktur-Scan, Greenfield-Import und Backend-Wechsel sind im "
        "Shadow-Modus deaktiviert (Feed-Replay, kein Backend-Zugriff); "
        "die lokale Config ist schreibbar."
    )


_KIND_TO_BACKEND = {
    "loxone": BACKEND_LOXONE,
    "home_assistant": BACKEND_HA,
    "openems": BACKEND_OPENEMS,
}

_SESSION_RESULTS = "sb_scan_results"
_SESSION_RAN_ACTIVE = "sb_ran_active_scan"
_SESSION_CHOSEN_BACKEND = "sb_chosen_backend"
_SESSION_DISCOVERED_LOXONE_HOST = "sb_discovered_loxone_host"


def _run_scan(*, active: bool) -> list[DiscoveredBackend]:
    """Targeted scan first (install context); widen to full passive if empty."""
    if active:
        return scan_for_backends("full_active")
    kinds = install_context_target_kinds()
    mode = "targeted" if kinds else "full_passive"
    results = scan_for_backends(mode, only_kinds=kinds)
    if not results and mode == "targeted":
        results = scan_for_backends("full_passive")
    return results


def _describe_hit(hit: DiscoveredBackend) -> str:
    detail = f"`{hit.host}`"
    if hit.port:
        detail += f":{hit.port}"
    if hit.name:
        detail += f" — {hit.name}"
    return detail


def _render_miniserver_callback_caption() -> None:
    st.caption(format_loxone_callback_caption())


def _persist_lan_subnet(cidr: str) -> None:
    from runtime_store.dotenv_io import upsert_dotenv_keys

    cleaned = cidr.strip()
    upsert_dotenv_keys({"EARNIE_LAN_SUBNET": cleaned})
    os.environ["EARNIE_LAN_SUBNET"] = cleaned


def _render_lan_subnet_prompt() -> None:
    """H9: ask for LAN CIDR when active scan would hit a Docker subnet."""
    if resolve_scan_hosts() is not None:
        return
    st.warning(LAN_SUBNET_HINT)
    cidr = st.text_input(
        "Heimnetz (CIDR /24)",
        value=os.environ.get("EARNIE_LAN_SUBNET", ""),
        key="sb_lan_subnet_input",
        placeholder="192.168.178.0/24",
        help="Wird als EARNIE_LAN_SUBNET in config/.env gespeichert.",
    )
    if st.button("LAN-Subnet übernehmen", key="sb_lan_subnet_save"):
        if parse_lan_subnet_cidr(cidr) is None:
            st.error(LAN_SUBNET_INVALID)
            return
        try:
            _persist_lan_subnet(cidr)
        except OSError as exc:
            st.error(f"Speichern fehlgeschlagen: {exc}")
            return
        st.session_state.pop(_SESSION_RESULTS, None)
        st.session_state.pop(_SESSION_RAN_ACTIVE, None)
        flash("success", f"EARNIE_LAN_SUBNET={cidr.strip()} gespeichert.")
        st.rerun()


def _offer_ha_on_bridge() -> bool:
    """H8: Docker bridge + not HA add-on → offer Home Assistant without manual pick."""
    if is_homeassistant_addon_context():
        return False
    return is_bridge_network_without_lan_subnet()


def _render_backend_import_section(backend: str) -> None:
    """Automated consumer/EHAL import for the connected backend (Loxone today)."""
    if backend == BACKEND_LOXONE:
        from ui.ehal_greenfield_import import render_greenfield_import_section

        render_greenfield_import_section()
    else:
        st.caption(no_import_text(backend))


def _credentials_expander_expanded(backend: str) -> bool:
    """Open Zugangsdaten when Loxone auth recovery needs a credential fix."""
    if backend != BACKEND_LOXONE:
        return False
    from runtime_store.loxone_auth_error import needs_loxone_auth_recovery

    return needs_loxone_auth_recovery()


def _render_configured_summary(*, allow_change: bool = True) -> None:
    """Show connected backend. When ``allow_change`` is False (Shadow), skip
    discovery / greenfield — those probe the live hub and raise
    ``ShadowBackendAccessError`` (spec shadow-mode §6.3).
    """
    backend = active_ehal_backend()
    st.success(f"Smarthome-Backend verbunden: **{backend_label(backend)}**")
    st.caption(RELEASED_CAPTION)
    if backend == BACKEND_LOXONE:
        _render_miniserver_callback_caption()
    # Top-level Anbindung is only for first-run credentials; after connect, keep
    # re-entry under a collapsed expander so the chapter does not stay open.
    with st.expander(
        "Zugangsdaten",
        expanded=_credentials_expander_expanded(backend),
    ):
        render_anbindung_section(
            backend,
            form_key_prefix="sb_anbindung",
            show_heading=False,
        )
    if not allow_change:
        return
    with st.expander("Backend ändern", expanded=False):
        _render_discovery_flow(auto_scan=False)
    _render_backend_import_section(backend)


def _loxone_host_for_credentials(hit: DiscoveredBackend) -> str:
    """IP (and non-default HTTP port) for the Loxone credentials form."""
    host = str(hit.host or "").strip()
    if not host:
        return ""
    port = hit.port
    try:
        port_i = int(port) if port is not None else 80
    except (TypeError, ValueError):
        port_i = 80
    if port_i not in (0, 80):
        return f"{host}:{port_i}"
    return host


def _apply_discovered_loxone_host(hit: DiscoveredBackend) -> str:
    """Persist discovered Miniserver address into session + credential form widgets."""
    host = _loxone_host_for_credentials(hit)
    if not host:
        st.session_state.pop(_SESSION_DISCOVERED_LOXONE_HOST, None)
        return ""
    st.session_state[_SESSION_DISCOVERED_LOXONE_HOST] = host
    # The Zugangsdaten expander may already have created its IP widget in this
    # run; writing that key now would raise StreamlitWidgetAlreadyInstantiatedError.
    # Queue the value; render_loxone_credentials_form applies it before the widget.
    st.session_state[LOXONE_IP_PENDING_KEY] = dict.fromkeys(
        ("sb_loxone_form", "sb_anbindung_loxone_form", "loxone_setup_form"), host
    )
    return host


def _select_hit(hit: DiscoveredBackend) -> None:
    st.session_state[_SESSION_CHOSEN_BACKEND] = _KIND_TO_BACKEND[hit.kind]
    if hit.kind == "loxone":
        _apply_discovered_loxone_host(hit)
    st.rerun()


def _render_scan_results(results: list[DiscoveredBackend]) -> None:
    if not results:
        st.warning(NOTHING_FOUND)
        return
    if len(results) == 1:
        hit = results[0]
        st.info(f"Gefunden: **{backend_label(_KIND_TO_BACKEND[hit.kind])}** ({_describe_hit(hit)})")
        if st.button("Dieses Backend verwenden", key="sb_use_single_hit"):
            _select_hit(hit)
        return

    st.info(f"{len(results)} mögliche Backends gefunden — bitte auswählen:")
    labels = [f"{backend_label(_KIND_TO_BACKEND[h.kind])} ({_describe_hit(h)})" for h in results]
    choice = st.radio(
        "Gefundene Backends",
        labels,
        key="sb_multi_hit_choice",
        label_visibility="collapsed",
    )
    if st.button("Ausgewähltes Backend verwenden", key="sb_use_multi_hit"):
        _select_hit(results[labels.index(choice)])


def _render_manual_selection() -> None:
    st.markdown("**Manuelle Auswahl**")
    options = (BACKEND_LOXONE, BACKEND_HA, BACKEND_OPENEMS)
    labels = [backend_label(b) for b in options]
    choice = st.selectbox(
        "Smarthome-Backend",
        labels,
        key="sb_manual_backend_select",
        label_visibility="collapsed",
    )
    if st.button("Weiter", key="sb_manual_backend_confirm"):
        st.session_state[_SESSION_CHOSEN_BACKEND] = options[labels.index(choice)]
        st.rerun()


def _render_credentials_step(backend: str) -> None:
    st.markdown(f"**Zugangsdaten: {backend_label(backend)}**")
    if backend == BACKEND_LOXONE:
        # ehal.backend switches to Loxone only on a successful save, so picking
        # Loxone and then "Andere Auswahl" leaves an HA/OpenEMS setup untouched.
        render_loxone_credentials_form(form_key="sb_loxone_form", select_loxone_backend=True)
        render_loxone_verify_results(button_key="sb_loxone_verify_button")
        _render_miniserver_callback_caption()
    elif backend == BACKEND_HA:
        render_ha_connection_form(form_key="sb_ha_form")
    elif backend == BACKEND_OPENEMS:
        render_openems_connection_form(form_key="sb_openems_form")
    if st.button("Andere Auswahl", key="sb_credentials_back"):
        st.session_state.pop(_SESSION_CHOSEN_BACKEND, None)
        st.session_state.pop(_SESSION_DISCOVERED_LOXONE_HOST, None)
        st.session_state.pop(LOXONE_IP_PENDING_KEY, None)
        st.rerun()


def _render_bridge_ha_shortcut() -> None:
    """H8: empty mDNS on Docker bridge → offer Home Assistant without Manuelle Auswahl."""
    st.info(BRIDGE_HA_HINT)
    render_ha_connection_form(form_key="sb_ha_bridge_form")


def _initial_scan(*, auto_scan: bool) -> bool:
    """First passive scan; False when the page waits for the scan button instead."""
    if not auto_scan:
        if st.button("Im Netzwerk nach Backends suchen", key="sb_start_scan_button"):
            with st.spinner("Suche nach Loxone / Home Assistant im Netzwerk…"):
                st.session_state[_SESSION_RESULTS] = _run_scan(active=False)
            st.rerun()
        _render_manual_selection()
        return False
    with st.spinner("Suche nach Loxone / Home Assistant im Netzwerk…"):
        st.session_state[_SESSION_RESULTS] = _run_scan(active=False)
    return True


def _render_active_scan_offer() -> None:
    """Empty passive scan: offer the active OpenEMS port scan (needs a LAN subnet)."""
    can_active = resolve_scan_hosts() is not None
    st.caption(ACTIVE_SCAN_HINT)
    if can_active and st.button(
        "Erweiterte Suche (inkl. OpenEMS-Portscan)", key="sb_active_scan_button"
    ):
        with st.spinner("Erweiterte Suche inkl. OpenEMS-Portscan…"):
            st.session_state[_SESSION_RESULTS] = _run_scan(active=True)
        st.session_state[_SESSION_RAN_ACTIVE] = True
        st.rerun()
    elif not can_active:
        st.caption(
            "Erweiterte Suche erst nach Angabe von `EARNIE_LAN_SUBNET` möglich."
        )


def _render_discovery_flow(*, auto_scan: bool = True) -> None:
    """Scan + pick a backend.

    ``auto_scan=False`` (configured page, inside the collapsed "Backend ändern"):
    Streamlit renders expander bodies even when collapsed, so the network scan
    waits for an explicit button instead of running on every first page visit.
    """
    chosen = st.session_state.get(_SESSION_CHOSEN_BACKEND)
    if chosen:
        _render_credentials_step(chosen)
        return

    if _SESSION_RESULTS not in st.session_state and not _initial_scan(auto_scan=auto_scan):
        return

    results = st.session_state[_SESSION_RESULTS]
    _render_scan_results(results)
    _render_lan_subnet_prompt()

    if not results and _offer_ha_on_bridge():
        _render_bridge_ha_shortcut()

    if not results and not st.session_state.get(_SESSION_RAN_ACTIVE):
        _render_active_scan_offer()

    if st.button("Neu scannen", key="sb_rescan_button"):
        st.session_state.pop(_SESSION_RESULTS, None)
        st.session_state.pop(_SESSION_RAN_ACTIVE, None)
        st.rerun()

    _render_manual_selection()


def render() -> None:
    render_page_title_with_help(
        PAGE_TITLE,
        _SB_HELP,
        key="smarthome_backend_help",
        page_docs_key="smarthome-backend",
    )
    from runtime_store.shadow.mode import is_shadow_config_readonly, is_shadow_mode

    if is_shadow_mode():
        from ui.shadow_banner import render_shadow_feed_connection_note

        render_shadow_feed_connection_note()
        st.caption(shadow_caption(is_shadow_config_readonly()))
        if is_sb_configured():
            _render_configured_summary(allow_change=False)
        return
    if is_sb_configured():
        _render_configured_summary(allow_change=True)
        return
    _render_discovery_flow()
