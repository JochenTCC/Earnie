"""Smarthome-Zugangsdaten: Loxone (.env) oder EHAL-Hub (config.json)."""
from __future__ import annotations

import config
from integrations.loxone_connectivity import (
    LoxoneCheck,
    loxone_env_configured,
    verify_loxone_setup,
)
from runtime_store.dotenv_io import (
    import_loxone_dotenv_from,
    loxone_dotenv_conflict,
    read_loxone_credentials,
    validate_loxone_credentials,
    write_loxone_dotenv,
)
from runtime_store.dotenv_loader import load_app_dotenv
from runtime_store.persist_paths import resolve_dotenv_path
from ui.flash import flash
from ui.frontend import st
from version import display_version

# {form_key: ip} queued by the Smarthome-Backend scan ("Dieses Backend verwenden");
# applied by render_loxone_credentials_form before its IP widget is created.
LOXONE_IP_PENDING_KEY = "sb_loxone_ip_pending"

LOXONE_IP_HELP = (
    "IPv4-Adresse des Miniservers. Optionaler HTTP-Port mit Doppelpunkt, "
    "z. B. 192.168.178.1:85 (Standard ohne Angabe: Port 80)."
)


def _save_loxone_credentials(
    ip: str, user: str, password: str, *, select_loxone_backend: bool = False
) -> str | None:
    """Speichert .env und lädt Config neu. Liefert Fehlermeldung oder None.

    ``select_loxone_backend``: also set ``ehal.backend=loxone`` — only once the
    credentials are valid and written, so picking Loxone under "Backend ändern"
    does not switch away from HA/OpenEMS before anything is saved.
    """
    validation_error = validate_loxone_credentials(ip, user, password)
    if validation_error:
        return validation_error
    try:
        path = write_loxone_dotenv(ip, user, password)
    except ValueError as exc:
        return str(exc)
    except OSError as exc:
        return (
            f"{exc} "
            "Bitte Schreibrechte auf die .env-Datei bzw. das Config-Verzeichnis prüfen."
        )

    load_app_dotenv(override=True)
    if select_loxone_backend:
        from runtime_store.ehal_setup import BACKEND_LOXONE
        from ui.ehal_connection import persist_ehal_backend

        try:
            persist_ehal_backend(BACKEND_LOXONE)
        except (OSError, ValueError) as exc:
            return (
                f"Zugangsdaten in `{path}` gespeichert, aber der Wechsel auf "
                f"Loxone ist fehlgeschlagen: {exc}"
            )
    config.reinit_config(require_loxone_credentials=True)
    flash("success", f"Zugangsdaten gespeichert in `{path}`.")
    return None


def loxone_conflict_text(path: str, canonical: str) -> str:
    return (
        f"Die Datei `{path}` enthält andere Loxone-Zugangsdaten als die "
        f"aktive Datei `{canonical}`. Earnie verwendet **nur** `{canonical}`. "
        "Wenn Sie die Zugangsdaten aus der anderen Datei meinen, übernehmen Sie sie "
        "mit dem Button unten oder speichern Sie sie erneut im Formular."
    )


def take_over_loxone_dotenv(path: str, canonical: str) -> str:
    """Copy the credentials of another .env into the active one; returns the success text."""
    import_loxone_dotenv_from(path)
    load_app_dotenv(override=True)
    config.reinit_config(require_loxone_credentials=True)
    from runtime_store.loxone_auth_error import clear_loxone_auth_error

    clear_loxone_auth_error()
    return f"Zugangsdaten aus `{path}` nach `{canonical}` übernommen."


def _render_loxone_dotenv_conflict_hint() -> None:
    conflict = loxone_dotenv_conflict()
    if not conflict:
        return
    canonical = conflict["canonical_path"]
    for item in conflict["conflicts"]:
        st.warning(loxone_conflict_text(item["path"], canonical))
        if st.button(
            f"Zugangsdaten aus `{item['path']}` übernehmen",
            key=f"import_loxone_dotenv_{item['label']}",
        ):
            try:
                text = take_over_loxone_dotenv(item["path"], canonical)
            except (ValueError, OSError) as exc:
                st.error(str(exc))
                return
            flash("success", text)
            st.rerun()


def render_loxone_credentials_form(
    *, form_key: str = "loxone_setup_form", select_loxone_backend: bool = False
) -> None:
    """Formular für Miniserver-IP, Benutzer und Passwort.

    ``select_loxone_backend``: on a successful save also switch ``ehal.backend``
    to Loxone (Smarthome-Backend credentials step).
    """
    dotenv_path = resolve_dotenv_path()
    env_ip, env_user, env_pass = read_loxone_credentials()
    ip_key = f"{form_key}_ip"
    discovered = str(st.session_state.get("sb_discovered_loxone_host") or "").strip()
    pending = st.session_state.get(LOXONE_IP_PENDING_KEY)
    if isinstance(pending, dict) and form_key in pending:
        # Set before the widget exists in this run (Streamlit widget-key rule).
        st.session_state[ip_key] = pending.pop(form_key)
    elif ip_key not in st.session_state:
        st.session_state[ip_key] = discovered or env_ip
    st.caption(f"Zieldatei: `{dotenv_path}`")
    _render_loxone_dotenv_conflict_hint()
    with st.form(form_key):
        ip = st.text_input(
            "Miniserver-IP",
            key=ip_key,
            placeholder="192.168.178.1",
            help=LOXONE_IP_HELP,
        )
        st.caption(
            "HTTP-Port weicht vom Standard ab? IP mit Port eingeben "
            "(z. B. `192.168.178.1:85`)."
        )
        user = st.text_input("Benutzername", value=env_user, key=f"{form_key}_user")
        password = st.text_input(
            "Passwort", value=env_pass, type="password", key=f"{form_key}_password"
        )
        submitted = st.form_submit_button(
            "Speichern", type="primary", key=f"{form_key}_submit"
        )

    if not submitted:
        return

    error = _save_loxone_credentials(
        ip, user, password, select_loxone_backend=select_loxone_backend
    )
    if error:
        st.error(error)
        return
    # First-run wizard choice must not stick after connect (would reopen the
    # credentials step inside Backend ändern on the configured SB page).
    st.session_state.pop("sb_chosen_backend", None)
    st.session_state.pop("sb_discovered_loxone_host", None)
    st.rerun()


def run_loxone_setup_verify() -> tuple[bool, list[LoxoneCheck]]:
    """Liest alle konfigurierten Loxone-Merker (wie scripts.verify_loxone_setup)."""
    if not loxone_env_configured():
        raise ValueError("Loxone-Zugangsdaten fehlen.")
    return verify_loxone_setup()


def loxone_verify_lines(ok: bool, results: list[LoxoneCheck]) -> list[tuple[str, str]]:
    """(kind, text) per check and the summary; a success clears the stored auth error."""
    lines = []
    for item in results:
        target = f" ({item.io_name})" if item.io_name else ""
        failed_kind = "warning" if item.severity == "warning" else "error"
        lines.append((
            "success" if item.passed else failed_kind,
            f"**{item.label}**{target}: {item.detail}",
        ))
    if ok:
        lines.append(("success", "Alle Loxone-Prüfungen erfolgreich."))
        from runtime_store.loxone_auth_error import clear_loxone_auth_error

        clear_loxone_auth_error()
    else:
        failed = sum(
            1 for item in results if not item.passed and item.severity != "warning"
        )
        lines.append(("error", f"{failed} von {len(results)} Prüfungen fehlgeschlagen."))
    return lines


def display_loxone_verify_results(ok: bool, results: list[LoxoneCheck]) -> None:
    """Zeigt Ergebnisse von run_loxone_setup_verify in Streamlit."""
    for kind, text in loxone_verify_lines(ok, results):
        {"success": st.success, "warning": st.warning, "error": st.error}[kind](text)


def render_loxone_verify_results(*, button_key: str = "loxone_verify_button") -> None:
    """Button + Anzeige für run_loxone_setup_verify."""
    if not loxone_env_configured():
        st.caption(
            "Zuerst Miniserver-Zugang speichern (Abschnitt **Zugangsdaten** "
            "oder Ersteinrichtung)."
        )
        return
    if not st.button("Smarthome-Verbindung testen", key=button_key):
        return

    with st.spinner("Lese konfigurierte Merker vom Miniserver …"):
        try:
            ok, results = run_loxone_setup_verify()
        except (FileNotFoundError, ValueError, KeyError) as exc:
            st.error(f"Prüfung abgebrochen: {exc}")
            return

    display_loxone_verify_results(ok, results)


def render_ehal_setup_page() -> None:
    """Blocking first-run: same Smarthome-Backend (SB) flow as the nav page.

    One implementation for "pick + configure a backend" — see
    ui/pages/page_smarthome_backend.py and docs/dev/done/smarthome-backend-page.md.
    """
    from ui.pages.page_smarthome_backend import render as render_smarthome_backend_page

    st.caption(f"Version {display_version()}")
    render_smarthome_backend_page()

