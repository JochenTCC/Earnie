"""Tarife: Benutzertarife mit dem eingebetteten Earnie-TarEd-Editor (epic Earnie-TarEd P7).

The editor writes ``user_tariffs.json`` next to ``tariffs.json``; the house context (land,
region, time zone, grid area) comes from a house profile and is shown read-only. Deleting a
user tariff that a scenario uses asks first and names the scenarios; after every write the
tariff plausibility check runs once (P7 D7). Sharing with the Earnie-TarEd tariff database needs
Earnie's own consent (``runtime_store.tariff_share_consent``); without it the editor gets no
exchange client and no contribution transport.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import fields
from functools import lru_cache
from pathlib import Path
from typing import Any

import streamlit as st

from ui.help_hint import render_page_title_with_help
from ui.label_select import label_select_choices, resolve_label_select

logger = logging.getLogger(__name__)

_HELP = (
    "Eigene Tarife (Benutzertarife) anlegen, bearbeiten, aus dem Katalog kopieren oder als "
    "JSON importieren. Die **Übersicht** listet eigene Tarife, Katalogtarife und Vorlagen mit "
    "ihren Parametern; dort wählst du Tarife aus, um sie zu öffnen, als Vorlage zu kopieren, "
    "zu löschen oder zu vergleichen. **Bearbeiten** zeigt das Formular des offenen Tarifs. "
    "Gespeichert wird in `user_tariffs.json` neben `tariffs.json`. "
    "Vorschau und Prüfungen rechnen mit Land, Region und Netzbereich des gewählten Hausprofils; "
    "diese Werte änderst du im Hauskonfigurator. Welcher Tarif in einem Szenario gilt, wählst du "
    "im Szenarienkonfigurator."
)

KEY_PREFIX = "earnie.tariffs."
_PROFILE_SELECT_KEY = "tariffs_page_profile"
# Set by other pages (Szenarienkonfigurator, P7 S3) before ``st.switch_page``:
# {"profile_id": str, "open": (direction, tariff_id) | None}.
REQUEST_KEY = "tariffs_page_request"
# Set by the editor's on_change; the next render runs the plausibility check once.
_CHECK_KEY = "tariffs_page_check_pending"
_SIDE_LABELS = {"import": "Bezugstarif", "export": "Einspeisetarif"}
SHARE_CONSENT_KEY = "tariffs_page_share_consent"

_SHARE_TEXT = (
    "Benutzertarife können freiwillig an die kostenlose Earnie-TarEd-Tarifdatenbank gesendet "
    "werden, damit andere Earnie- und Earnie-TarEd-Nutzer sie als Vorlage verwenden können. "
    "Gesendet wird nur der Tarif selbst (Typ, Produktname, Anbieter, Land, Preise, Gebühren, "
    "Regeln) — **keine** Installations-ID, keine Adresse, keine Verbrauchsdaten und keine "
    "Notizen. Welche Tarife gesendet werden, wählst du danach einzeln im Abschnitt *Teilen* "
    "des Editors; dort steht vor dem Senden das genaue Paket. Mit der Zustimmung fragt der "
    "Editor außerdem beim Server den Prüfstatus von Tarifen aus der Datenbank ab und kann "
    "Vorlagen laden. Die Zustimmung ist freiwillig, getrennt von der Nutzungsstatistik und "
    "jederzeit widerrufbar; ein Widerruf löscht bereits gesendete Tarife nicht."
)
_SHARE_OFF_TEXT = {
    "earnie_offline": "`EARNIE_OFFLINE=1` ist gesetzt — trotz Zustimmung wird nichts gesendet.",
    "tared_exchange_off": (
        "`TARED_EXCHANGE_OFF=1` ist gesetzt — trotz Zustimmung wird nichts gesendet."
    ),
}


def request_tariff_page(profile_id: str, open_tariff: tuple[str, str] | None = None) -> None:
    """Ask the Tarife page to show ``profile_id`` and open ``open_tariff`` (call before switch_page)."""
    st.session_state[REQUEST_KEY] = {"profile_id": profile_id, "open": open_tariff, "fresh": True}


def _reset_opened_tariff() -> None:
    """Forget which tariff the editor opened last, so a new request for it opens it again."""
    from tared.ui import state as tared_state

    with tared_state.scope(KEY_PREFIX):
        tared_state.set_opened(None)


def _select_profile(profiles: dict[str, dict], request: dict | None) -> str:
    from ui.house_config_entities_io import resolve_live_profile_id

    ids = list(profiles)
    displays, id_by_display = label_select_choices(profiles, ids, new_option=None)
    display_by_id = {entity_id: display for display, entity_id in id_by_display.items()}
    live_id = resolve_live_profile_id({"profiles": profiles})
    if not live_id:
        st.warning(
            "Das Ist-Szenario fehlt oder verweist auf ein Hausprofil, das es nicht "
            "gibt — bitte im Szenarienkonfigurator korrigieren. Bis dahin zeigt die "
            "Auswahl das erste Hausprofil."
        )
    wanted = (request or {}).get("profile_id")
    if wanted in profiles:
        st.session_state[_PROFILE_SELECT_KEY] = display_by_id[wanted]
    elif st.session_state.get(_PROFILE_SELECT_KEY) not in displays:
        st.session_state[_PROFILE_SELECT_KEY] = display_by_id[live_id or ids[0]]
    picked = st.selectbox(
        "Hausprofil",
        displays,
        key=_PROFILE_SELECT_KEY,
        help="Liefert Land, Region, Zeitzone und Netzbereich für Vorschau und Prüfungen.",
    )
    return resolve_label_select(picked, id_by_display)


def _delete_guard(direction: str, tariff_id: str) -> str | None:
    """Warning for the editor's delete confirmation: the scenarios that use the tariff."""
    from house_config.tariff_plausibility import scenarios_using_tariff
    from runtime_store.persist_paths import resolve_backtesting_scenarios_json_path

    users = scenarios_using_tariff(
        resolve_backtesting_scenarios_json_path(), direction, tariff_id
    )
    if not users:
        return None
    return (
        f"„{tariff_id}“ ist {_SIDE_LABELS[direction]} in "
        f"{'Szenario' if len(users) == 1 else 'den Szenarien'} {', '.join(users)}. "
        "Nach dem Löschen meldet die Tarif-Prüfung diese Szenarien, bis du dort im "
        "Szenarienkonfigurator einen anderen Tarif wählst."
    )


def _save_guard(direction: str, raw: Mapping[str, Any]) -> str | None:
    """Refuse a tariff that would make Earnie's tariff files unreadable."""
    from house_config.tariffs_store import user_tariff_refusal

    return user_tariff_refusal(f"{direction}_tariffs", dict(raw))


@lru_cache(maxsize=1)  # one warning per process, not per rerun
def _save_guard_option(config_class: type) -> dict[str, Any]:
    """``save_guard`` for the editor; the pinned Earnie-TarEd up to v0.1.20 has no such hook.

    Remove this once the pinned release has the hook and pass ``save_guard`` directly.
    """
    if "save_guard" in {field.name for field in fields(config_class)}:
        return {"save_guard": _save_guard}
    logger.warning(
        "Earnie-TarEd ohne save_guard: die Tarifseite prüft Tarife erst nach dem Speichern."
    )
    return {}


def _on_change(_action: str, _direction: str, _tariff_id: str) -> None:
    st.session_state[_CHECK_KEY] = True


def _render_pending_check() -> None:
    """Tariff plausibility (with Earnie-TarEd) once after the editor wrote ``user_tariffs.json``."""
    from house_config.tariff_plausibility import (
        collect_tariff_plausibility_errors,
        format_tariff_plausibility_errors,
    )
    from runtime_store.persist_paths import (
        resolve_backtesting_scenarios_json_path,
        resolve_grid_fees_json_path,
        resolve_house_profiles_json_path,
        resolve_tariffs_json_path,
    )

    if not st.session_state.pop(_CHECK_KEY, False):
        return
    errors = collect_tariff_plausibility_errors(
        tariffs_path=resolve_tariffs_json_path(),
        scenarios_path=resolve_backtesting_scenarios_json_path(),
        with_tared=True,
        grid_fees_path=resolve_grid_fees_json_path(),
        house_profiles_path=resolve_house_profiles_json_path(),
    )
    if errors:
        st.error(format_tariff_plausibility_errors(errors))


def _render_share_consent():
    """Consent toggle for the tariff database; returns the exchange the editor may use."""
    from runtime_store.tariff_share_consent import (
        OFF_NO_CONSENT,
        exchange_for_editor,
        load_consent,
        set_consent,
    )

    consent = load_consent()
    with st.expander("Teilen mit der Tarifdatenbank", expanded=consent == "unset"):
        st.markdown(_SHARE_TEXT)
        agreed = st.toggle(
            "Teilen mit der Earnie-TarEd-Tarifdatenbank erlauben",
            value=consent == "on",
            key=SHARE_CONSENT_KEY,
        )
        if agreed != (consent == "on"):
            set_consent("on" if agreed else "off")
            st.rerun()
        exchange = exchange_for_editor()
        if exchange.off_reason in _SHARE_OFF_TEXT:
            st.caption(_SHARE_OFF_TEXT[exchange.off_reason])
        elif exchange.off_reason == OFF_NO_CONSENT:
            st.caption("Ohne Zustimmung sendet und fragt der Editor nichts beim Server an.")
    return exchange


def render() -> None:
    from tared.contribution import ShareDefault
    from tared.ui.config import UiConfig
    from tared.ui.embed import render_editor

    from house_config.tared_tariffs import host_house_for_profile
    from runtime_store.persist_paths import (
        resolve_grid_fees_json_path,
        resolve_tariffs_json_path,
        user_tariffs_path_for,
    )
    from runtime_store.shadow.mode import is_shadow_config_readonly
    from ui.house_config_io import load_house_profiles

    render_page_title_with_help("💶 Tarife", _HELP, key="tariffs_page_help")
    if is_shadow_config_readonly():
        st.info(
            "Shadow-Modus: Konfiguration schreibgeschützt — Benutzertarife können hier "
            "nicht bearbeitet werden."
        )
        return
    profiles = load_house_profiles().get("profiles") or {}
    if not profiles:
        st.warning("Noch kein Hausprofil vorhanden. Bitte zuerst im Hauskonfigurator anlegen.")
        return
    # Kept across reruns: the editor opens a requested tariff only once per distinct request.
    request = st.session_state.get(REQUEST_KEY)
    profile_id = _select_profile(profiles, request)
    if request is not None and request.get("fresh"):
        # Earnie-TarEd adopts a request only when it differs from the last one; a new click on
        # "Benutzertarif bearbeiten" for the same tariff must open it again.
        _reset_opened_tariff()
    if request is not None and (request.get("profile_id") is not None or request.get("fresh")):
        st.session_state[REQUEST_KEY] = {**request, "profile_id": None, "fresh": False}
    try:
        host = host_house_for_profile(
            profile_id, profiles[profile_id], resolve_grid_fees_json_path()
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    _render_pending_check()
    exchange = _render_share_consent()
    tariffs_path = Path(resolve_tariffs_json_path())
    data_dir = Path(user_tariffs_path_for(str(tariffs_path))).parent
    render_editor(
        UiConfig(
            data_dir=data_dir,
            catalog=tariffs_path,
            language="de",
            key_prefix=KEY_PREFIX,
            host_house=host,
            delete_guard=_delete_guard,
            on_change=_on_change,
            contribution_transport=exchange.transport,
            exchange=exchange.client,
            **_save_guard_option(UiConfig),
        ),
        # Earnie: nothing is selected for sharing until the user ticks it, even with consent.
        share_default=ShareDefault.OPT_IN,
        open_tariff=(request or {}).get("open"),
    )
