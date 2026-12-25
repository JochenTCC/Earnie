"""Smarthome-Backend: Loxone → Hausprofil import (2.4.n / 2.4.o)."""
from __future__ import annotations

import hashlib
import time
from typing import Any

import config
from integrations.loxone_connectivity import (
    loxone_env_configured,
    probe_loxone_http_access,
)
from integrations.loxone_greenfield_import import (
    HeatingPowerRequiredError,
    run_greenfield_import,
)
from integrations.loxone_structure import LoxoneStructureError, fetch_loxapp3_json
from ui.doc_links import docs_blob_url
from ui.frontend import st
from ui.house_config_io import load_house_profiles, save_house_profiles

_SESSION_WIZARD = "greenfield_loxone_wizard"
_SESSION_DISMISSED = "greenfield_loxone_dismissed"
_SESSION_LAST_REPORT = "greenfield_loxone_last_report"
_SESSION_FLASH_OK = "greenfield_loxone_flash_ok"
_SESSION_ACCESS = "greenfield_loxone_access"
_GRID_AREA_KEY = "hk_loxone_import_grid_area"
_SESSION_NEEDS_HEATING_POWER = "greenfield_loxone_needs_heating_power"
_HEATING_POWER_KEY = "hk_loxone_import_heating_power"

_SIGNALE_URL = docs_blob_url(
    "docs/referenz/loxone-signals.md",
    fragment="multiple-flex-consumers-naming-convention",
)
_LIBRARY_URL = docs_blob_url(
    "docs/referenz/loxone-signals.md",
    fragment="library-setup",
)

_CREDENTIALS_HINT = (
    "Loxone-Zugangsdaten fehlen oder der Miniserver ist nicht erreichbar. "
    "Bitte zuerst oben unter **Smarthome-Backend** eintragen und prüfen."
)
_IMPORT_HINT = (
    "Earnie kann die Verbraucher aus der Loxone Config importieren, wenn die "
    "Earnie-Templates verwendet wurden und für jeden Verbraucher ein "
    f"Zählerbaustein eingefügt wurde — siehe [Anleitung]({_LIBRARY_URL})."
)
_IMPORT_SAVED_FLASH = (
    "Loxone-Import gespeichert. Entities/Bindings sind gesetzt — "
    "**Signalliste** auf **EHAL-Com** prüfen, angelegte Verbraucher "
    "im **Hauskonfigurator** prüfen und Parameter dort ergänzen."
)

IMPORT_CAPTION = (
    "Liest `LoxAPP3.json`, prüft `Earnie_*` gegen LoxAPP3-Control-Namen "
    "(inkl. Prefix+Slug, z. B. `Earnie_Verbraucher_Waschmaschine_Leistung`), "
    "legt typisierte Verbraucher an und merged EFM-Zähler. "
    f"[Namenskonvention]({_SIGNALE_URL})."
)
GRID_AREA_LABEL = "Netzbereich (Netznutzung) für das neue Hausprofil"
GRID_AREA_HELP = (
    "Der Import legt ein neues Hausprofil an; der Netzbereich ist Pflicht. "
    "Einen eigenen Arbeitspreis danach im Hauskonfigurator unter Standort eintragen."
)
HEATING_POWER_LABEL = "Heizleistung der neuen Wärmepumpe (kW, thermisch)"
HEATING_POWER_MIN_KW = 0.1
HEATING_POWER_HELP = (
    "Wärmeleistung laut Typenschild / Auslegung, nicht die elektrische Leistung. "
    "Loxone kennt den Wert nicht. Wärmepumpentyp und Heizflächen danach im "
    "Hauskonfigurator prüfen."
)
HEATING_POWER_MISSING = (
    "Der Import legt eine neue Wärmepumpe an — noch nichts gespeichert. "
    "Heizleistung eintragen und den Loxone-Import erneut starten."
)


def wizard_active() -> bool:
    return bool(st.session_state.get(_SESSION_WIZARD))


def clear_wizard_flag() -> None:
    st.session_state.pop(_SESSION_WIZARD, None)


def set_wizard_flag() -> None:
    st.session_state[_SESSION_WIZARD] = True
    st.session_state.pop(_SESSION_DISMISSED, None)


def dismiss_onboarding() -> None:
    st.session_state[_SESSION_DISMISSED] = True
    st.session_state.pop(_SESSION_WIZARD, None)


def onboarding_dismissed() -> bool:
    return bool(st.session_state.get(_SESSION_DISMISSED))


def _show_onboarding_prompt() -> bool:
    """True when Erstsetup hint + dismiss button should appear next to Import."""
    from ui.setup_readiness import needs_planning_onboarding

    if not needs_planning_onboarding() or onboarding_dismissed():
        return False
    set_wizard_flag()
    return True


_FAILED_ACCESS_TTL_S = 30.0


def _access_fingerprint(host: str, user: str, password: str) -> str:
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest()[:16]
    return f"{host}|{user}|{digest}"


def resolve_loxone_import_access(
    *,
    host: str,
    user: str,
    password: str,
    credentials_ok: bool,
    probe_fn=probe_loxone_http_access,
) -> tuple[bool, str | None]:
    """Return ``(button_enabled, hint_if_disabled)`` for Loxone-Import."""
    if not credentials_ok or not host or not user:
        return False, _CREDENTIALS_HINT
    ok, _detail = probe_fn(host=host, username=user, password=password)
    if ok:
        return True, None
    return False, _CREDENTIALS_HINT


def _cached_access(
    cached: object, fp: str, now: float
) -> tuple[bool, str | None] | None:
    """Session cache hit: success until the credentials change, failure for a short TTL.

    A failed probe must not stick for the whole session, otherwise the button stays
    disabled after the Miniserver is back online.
    """
    if not (isinstance(cached, tuple) and len(cached) == 3 and cached[0] == fp):
        return None
    enabled, checked_at = cached[1], cached[2]
    if not isinstance(enabled, bool) or not isinstance(checked_at, (int, float)):
        return None
    if enabled:
        return True, None
    if now - checked_at < _FAILED_ACCESS_TTL_S:
        return False, _CREDENTIALS_HINT
    return None


def _loxone_import_access() -> tuple[bool, str | None]:
    """Cached Miniserver access check for the Import button."""
    host = str(config.get("LOXONE_IP") or "").strip()
    user = str(config.get("LOXONE_USER") or "").strip()
    password = str(config.get("LOXONE_PASS") or "")
    credentials_ok = loxone_env_configured()
    fp = _access_fingerprint(host, user, password)
    now = time.monotonic()
    hit = _cached_access(st.session_state.get(_SESSION_ACCESS), fp, now)
    if hit is not None:
        return hit
    enabled, hint = resolve_loxone_import_access(
        host=host,
        user=user,
        password=password,
        credentials_ok=credentials_ok,
    )
    st.session_state[_SESSION_ACCESS] = (fp, enabled, now)
    return enabled, hint


def render_greenfield_import_section() -> None:
    """Loxone-Import control on Smarthome-Backend (after a successful connection)."""
    show_onboarding = _show_onboarding_prompt()
    wizard = wizard_active()
    access_ok, access_hint = _loxone_import_access()

    st.subheader("Loxone-Import")
    st.caption(IMPORT_CAPTION)
    st.info(_IMPORT_HINT)
    if not access_ok and access_hint:
        st.warning(access_hint)
    grid_area_id, area_ok = _render_new_profile_grid_area()
    access_ok = access_ok and area_ok
    heating_power_kw = _render_new_heat_pump_power()

    clicked = _render_import_buttons(show_onboarding, wizard=wizard, access_ok=access_ok)
    if not clicked:
        _render_last_import_result()
        return
    _run_import(grid_area_id, heating_power_kw)


def _render_import_buttons(show_onboarding: bool, *, wizard: bool, access_ok: bool) -> bool:
    if show_onboarding:
        import_col, dismiss_col = st.columns(2)
        with import_col:
            clicked = st.button(
                "Loxone-Import",
                key="hk_loxone_import_btn",
                type="primary" if wizard else "secondary",
                disabled=not access_ok,
            )
        with dismiss_col:
            if st.button("Nein — manuell fortfahren", key="hk_greenfield_no"):
                dismiss_onboarding()
                st.rerun()
    else:
        clicked = st.button(
            "Loxone-Import",
            key="hk_loxone_import_btn",
            type="primary" if wizard else "secondary",
            disabled=not access_ok,
        )
    return clicked


def _render_last_import_result() -> None:
    if st.session_state.pop(_SESSION_FLASH_OK, None):
        st.success(_IMPORT_SAVED_FLASH)
    report = st.session_state.get(_SESSION_LAST_REPORT)
    if isinstance(report, dict):
        _show_report(report)


def new_profile_grid_areas() -> dict[str, dict] | None:
    """Grid areas to choose from; None when a house profile exists and none is needed."""
    if (load_house_profiles().get("profiles") or {}):
        return None
    from house_config.tared_tariffs import grid_area_view
    from runtime_store.persist_paths import resolve_grid_fees_json_path

    return grid_area_view(resolve_grid_fees_json_path())["areas"]


def _render_new_profile_grid_area() -> tuple[str | None, bool]:
    """No house profile yet: the import creates one and needs its grid area (no default)."""
    areas = new_profile_grid_areas()
    if areas is None:
        return None, True
    area_id = st.selectbox(
        GRID_AREA_LABEL,
        options=list(areas),
        index=None,
        placeholder="Netzbereich wählen …",
        format_func=lambda key: areas[key]["label"],
        help=GRID_AREA_HELP,
        key=_GRID_AREA_KEY,
    )
    if area_id is None:
        st.warning("Netzbereich wählen — erst dann ist der Import möglich.")
        return None, False
    return str(area_id), True


def _render_new_heat_pump_power() -> float | None:
    """Heating power of the heat pump the last import attempt would have created (no default).

    Shown only after such an attempt: whether a heat pump is new is known once LoxAPP3 is read.
    """
    if not st.session_state.get(_SESSION_NEEDS_HEATING_POWER):
        return None
    power = st.number_input(
        HEATING_POWER_LABEL,
        min_value=HEATING_POWER_MIN_KW,
        value=None,
        step=0.5,
        placeholder="Heizleistung eintragen …",
        help=HEATING_POWER_HELP,
        key=_HEATING_POWER_KEY,
    )
    if power is None:
        st.warning(HEATING_POWER_MISSING)
        return None
    return float(power)


def import_from_miniserver(
    grid_area_id: str | None, heating_power_kw: float | None
) -> dict[str, Any]:
    """Read the Miniserver, write house profiles and backend; returns the report.

    ``ValueError`` with the text for the user when it failed; ``HeatingPowerRequiredError``
    when it would create a heat pump and ``heating_power_kw`` is ``None`` (nothing saved).
    """
    from runtime_store.ehal_setup import BACKEND_LOXONE
    from ui.ehal_connection import persist_ehal_backend

    host = str(config.get("LOXONE_IP") or "").strip()
    user = str(config.get("LOXONE_USER") or "").strip()
    password = str(config.get("LOXONE_PASS") or "")
    if not host or not user:
        raise ValueError("Loxone-Zugangsdaten fehlen (LOXONE_IP / LOXONE_USER in .env).")
    try:
        doc = fetch_loxapp3_json(host=host, username=user, password=password)
    except LoxoneStructureError as exc:
        raise ValueError(f"LoxAPP3 konnte nicht geladen werden: {exc}") from exc
    house = load_house_profiles()
    try:
        result = run_greenfield_import(
            doc,
            house,
            probe_host=host,
            probe_username=user,
            probe_password=password,
            grid_area_id=grid_area_id,
            heating_power_kw=heating_power_kw,
        )
    except HeatingPowerRequiredError:
        raise
    except (ValueError, OSError) as exc:
        raise ValueError(f"Loxone-Import fehlgeschlagen — nichts gespeichert: {exc}") from exc
    # Only after a successful import: house document and backend are written together.
    try:
        save_house_profiles(result["house_doc"])
        persist_ehal_backend(BACKEND_LOXONE)
    except (ValueError, OSError) as exc:
        raise ValueError(f"Loxone-Import konnte nicht gespeichert werden: {exc}") from exc
    return result.get("report") or {}


def _run_import(grid_area_id: str | None, heating_power_kw: float | None) -> None:
    try:
        with st.spinner("Loxone-Import (Probe + Merker + EFM)…"):
            report = import_from_miniserver(grid_area_id, heating_power_kw)
    except HeatingPowerRequiredError:
        # The field for it sits above the button: shown on the next run.
        st.session_state[_SESSION_NEEDS_HEATING_POWER] = True
        st.rerun()
    except ValueError as exc:
        st.error(str(exc))
        return
    st.session_state.pop(_SESSION_NEEDS_HEATING_POWER, None)
    st.session_state[_SESSION_LAST_REPORT] = report
    st.session_state[_SESSION_FLASH_OK] = True
    profile_id = str(report.get("profile_id") or "").strip()
    if profile_id:
        from ui.house_config_profile_session import (
            _SESSION_SELECT_PENDING_KEY,
            _SESSION_SYNC_KEY,
        )

        st.session_state[_SESSION_SELECT_PENDING_KEY] = profile_id
        st.session_state[_SESSION_SYNC_KEY] = None
    clear_wizard_flag()
    dismiss_onboarding()
    st.rerun()


def _show_report(report: dict[str, Any]) -> None:
    st.caption(report_text(report))


def report_text(report: dict[str, Any]) -> str:
    matched = len(report.get("matched_markers") or [])
    created = len(report.get("created_consumers") or [])
    plant = len(report.get("plant_fields") or [])
    efm = len(report.get("efm_created") or [])
    clocks = len(report.get("alarm_clock_bound") or [])
    missing = len(report.get("probed_missing") or [])
    return (
        f"Treffer: {matched} Merker · {created} Verbraucher angelegt · "
        f"{plant} Plant-Felder · {efm} EFM-Verbraucher · "
        f"{clocks} AlarmClock→FertigUm · {missing} Probe-404"
    )
