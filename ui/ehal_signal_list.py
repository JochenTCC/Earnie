"""EHAL-Com signal list: the signal contract table for all backends."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import streamlit as st

import config
from ehal.signal_catalog import set_binding_activation
from ehal.signal_export import build_export_zip, normalize_export_host
from ehal.signal_list import SignalRow, build_signal_rows
from runtime_store.ehal_setup import BACKEND_LOXONE, BACKEND_MQTT, active_ehal_backend
from runtime_store.shadow.errors import ConfigReadOnlyError
from runtime_store.shadow.mode import is_shadow_config_readonly
from scripts.pilot_vo_template_gen import TOKEN_RE as VO_TOKEN_RE
from scripts.pilot_vo_template_gen import TOKEN_PLACEHOLDER
from settings.mqtt_settings import MqttSettings, MqttSettingsError, load_mqtt_settings
from ui.auto_persist import SHADOW_READONLY_CAPTION
from ui.ehal_unit_display import units_for_field

_MATCH_SYMBOL = {
    "ok": "✅",
    "stale": "⚠️",
    "never": "⬜",
    "published": "✅",
    "awaiting_fetch": "⏳",
    "inactive": "·",
}
_MQTT_SYMBOL = {
    **_MATCH_SYMBOL,
    "published": "📤",
    "acknowledged": "✅",
    "paused": "⏸️",
    "error": "❌",
}
_MQTT_LEGEND = (
    "Match: Lesen = zuletzt empfangener Wert mit seinem Alter; Schreiben = zuletzt gesendeter Wert. "
    "📤 = der Broker hat den Wert, ob er im Smarthome ankam, ist offen; "
    "✅ = beim Lesen aktuell, beim Schreiben vom Smarthome zurückgemeldet."
)
_DASH = "—"


PLANT_DEVICE = "plant"
DEVICE_LABEL = "Gerät"
ALL_DEVICES = "alle"
ORDER_LABEL = "Sortierung"
_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})


def _alphabetic(text: str) -> str:
    return text.casefold().translate(_UMLAUTS)


SIGNAL_ORDERS: dict[str, Callable[[SignalRow], Any]] = {
    "Komponente": lambda row: (row.group, row.direction, row.ehal_id),
    "EHAL-ID (A–Z)": lambda row: _alphabetic(row.ehal_id),
    "Bedeutung (A–Z)": lambda row: (_alphabetic(row.meaning), _alphabetic(row.ehal_id)),
}


def signal_device(row: SignalRow) -> str:
    """Device part of the EHAL-ID (``ess``, ``evcs``, …), ``plant`` for an ID without one."""
    head, dot, _rest = row.ehal_id.partition(".")
    return head if dot else PLANT_DEVICE


def signal_devices(rows: list[SignalRow]) -> list[str]:
    return sorted({signal_device(row) for row in rows})


def sorted_signals(rows: list[SignalRow], order: str) -> list[SignalRow]:
    return sorted(rows, key=SIGNAL_ORDERS[order])


def render_ehal_signal_list_section() -> None:
    """Draw the signal table, the optional-signal switches and the export."""
    try:
        house, components = _load_docs()
    except (ValueError, OSError) as exc:
        st.error(
            "Signalliste nicht verfügbar: Konfiguration nicht lesbar — "
            f"{exc} Bitte die Datei im Konfigurationsverzeichnis prüfen."
        )
        return
    inbox = _load_inbox()
    published, fetched_at = _load_publish_state()
    backend = active_ehal_backend()
    rows = build_signal_rows(
        house,
        components,
        inbox=inbox,
        published=published,
        fetched_at=fetched_at,
        backend=backend,
    )
    if backend == BACKEND_MQTT:
        rows = _with_broker_state(rows, published, inbox)
        match_legend = _MQTT_LEGEND
    else:
        match_legend = (
            "Match-Status: Lesen = zuletzt empfangen (Push-Inbox); "
            "Schreiben = zuletzt vom Hub abgerufen (status.json-Callback)."
        )
    st.caption(f"Earnie definiert die Signale (qualifizierte EHAL-IDs). {match_legend}")
    if not rows:
        st.info("Keine konfigurierten Komponenten — Hauskonfigurator prüfen.")
        return
    st.dataframe(
        _table_records(rows, backend=backend),
        use_container_width=True,
        hide_index=True,
        column_config={"Match": st.column_config.TextColumn(width=600)} if backend == BACKEND_MQTT else None,
    )
    _render_optional_toggles(house, components, rows)
    if backend == BACKEND_MQTT:
        _render_mqtt_contract(house, components)
    else:
        _render_export(house, components, backend=backend)


def _with_broker_state(
    rows: list[SignalRow],
    published: dict[str, dict[str, Any]],
    inbox: dict[str, dict[str, Any]],
) -> list[SignalRow]:
    from integrations.ehal_transport import broker_connected
    from integrations.mqtt_setpoints import load_setpoint_state
    from integrations.mqtt_status import load_mqtt_status
    from ui.mqtt_setpoint_match import with_broker_state

    status, connected = load_mqtt_status(), broker_connected()
    return with_broker_state(
        rows,
        published,
        load_setpoint_state(),
        inbox=inbox,
        status=status,
        connected=connected,
        pause=_setpoint_pause(status, connected=connected),
    )


def _setpoint_pause(status: dict[str, Any], *, connected: bool) -> str | None:
    if config.awaits_mqtt_confirmation():
        return "noch nicht freigegeben"
    if not connected or status.get("sending") is not False:
        return None
    return "Silent-Modus" if config.is_silent_mode() else "erst ab dem nächsten Durchlauf"


def _render_mqtt_contract(house: dict, components: dict) -> None:
    try:
        settings = load_mqtt_settings(config.get("EHAL_MQTT"))
    except MqttSettingsError as exc:
        st.error(str(exc))
        return
    _render_mqtt_topic_note(settings)
    _render_mqtt_export(house, components, settings)


def _render_mqtt_export(house: dict, components: dict, settings: MqttSettings) -> None:
    from integrations.mqtt_contract_export import build_contract_zip
    from version import __version__

    st.subheader("Export")
    st.caption(
        "ZIP mit allen Topics der aktivierten Signale als Tabelle (CSV) und den Regeln für das "
        "Smarthome: Takt, Rückfall mit sicheren Werten, Rechte am Broker. Ohne Zugangsdaten. "
        "Nach einer Änderung an Geräten, Signalen oder Topic-Präfix neu herunterladen."
    )
    try:
        payload = build_contract_zip(
            house,
            components,
            base=settings.base_topic,
            version=__version__,
            publish_state=settings.publish_state,
            publish_prices=settings.publish_prices,
        )
    except ValueError as exc:
        st.error(f"Export nicht möglich: {exc}")
        return
    st.download_button(
        "Topic-Vertrag herunterladen (ZIP)",
        data=payload,
        file_name="earnie_mqtt_vertrag.zip",
        mime="application/zip",
        key="ehal_mqtt_contract_zip",
    )


def _render_mqtt_topic_note(settings: MqttSettings) -> None:
    base = settings.base_topic
    st.caption(
        f"Topic zum Lesen: `{base}/telemetry/` + EHAL-ID, Inhalt nur die Zahl in der "
        "EHAL-Einheit, ohne „retain“, mindestens alle 10 s. Lauf anfordern: `1` auf "
        f"`{base}/cmd/request_optimize`. Sollwerte sendet Earnie unter `{base}/set/` + EHAL-ID, "
        "sofort bei Änderung und alle 30 s. Optional meldet das Smarthome den übernommenen Wert "
        f"unter `{base}/ack/` + EHAL-ID zurück."
    )
    if settings.publish_state:
        st.caption(
            f"Zustand und Plan zum Anzeigen im Smarthome: `{base}/plan` und `{base}/state/`, "
            "JSON, gespeichert (retain). Der Export enthält die Schemas dazu."
        )
    if settings.publish_prices:
        st.caption(
            f"Preise des aktiven Tarifs: `{base}/price/import/active/` (Bezug) und "
            f"`{base}/price/export/active/` (Einspeisung), gespeichert (retain)."
        )


def _table_records(
    rows: list[SignalRow], *, backend: str | None = None
) -> list[dict[str, str]]:
    resolved = backend if backend is not None else active_ehal_backend()
    if resolved == BACKEND_MQTT:
        return [_mqtt_table_record(row) for row in rows]
    show_hub = resolved == BACKEND_LOXONE
    return [_table_record(row, show_hub=show_hub) for row in rows]


def _table_record(row: SignalRow, *, show_hub: bool) -> dict[str, str]:
    symbol = _MATCH_SYMBOL.get(row.match_kind, "·")
    req = ", ".join(row.required_by) if row.required_by else _DASH
    units = units_for_field(
        row.ehal_id, "loxone" if show_hub else "ha"
    )
    rec: dict[str, str] = {
        "Richtung": "Lesen" if row.direction == "read" else "Schreiben",
        "EHAL-ID": row.ehal_id,
        "Bedeutung": f"{row.entity_label} — {row.meaning}",
        "Pflicht": "Pflicht" if row.is_required else "optional",
        "aktiviert": "ja" if row.is_activated else "nein",
    }
    if show_hub:
        rec["Hub-Einheit"] = units.hub_unit or _DASH
    rec["EHAL-Einheit"] = units.ehal_unit or _DASH
    rec["Benötigt von"] = req
    rec["Match"] = f"{symbol} {row.match_text}"
    rec["Gruppe"] = row.group
    return rec


def _mqtt_table_record(row: SignalRow) -> dict[str, str]:
    from integrations.mqtt_signal_contract import field_contract

    record = _table_record(row, show_hub=False)
    return {
        "Richtung": record["Richtung"],
        "EHAL-ID": record["EHAL-ID"],
        "Match": f"{_MQTT_SYMBOL[row.match_kind]} {row.match_text}",
        **{name: text for name, text in record.items() if name != "Match"},
        "EHAL-Einheit": field_contract(row.ehal_id).unit or _DASH,
    }


_TOGGLE_ERROR_KEY = "ehal_sig_opt_error"


def _toggle_key(row: SignalRow) -> str:
    ident = row.ehal_id if row.component_kind == "consumer" else row.binding_key
    return f"ehal_sig_opt::{ident}"


def _on_toggle(key: str, row: SignalRow) -> None:
    activated = bool(st.session_state.get(key))
    try:
        house, components = _load_docs()
        house, components = set_binding_activation(
            house,
            components,
            component_kind=row.component_kind,  # type: ignore[arg-type]
            entity_id=row.entity_id,
            binding_key=row.binding_key,
            activated=activated,
            consumer_type=row.consumer_type,
            is_required=False,
        )
        _persist_docs(house, components)
    except ConfigReadOnlyError:
        st.session_state[_TOGGLE_ERROR_KEY] = ("caption", SHADOW_READONLY_CAPTION)
    except (ValueError, OSError) as exc:
        st.session_state[_TOGGLE_ERROR_KEY] = ("error", str(exc))


_DEVICE_KEY = "ehal_sig_device"
_ORDER_KEY = "ehal_sig_order"


def _select_shown(optional: list[SignalRow]) -> list[SignalRow]:
    devices = [ALL_DEVICES, *signal_devices(optional)]
    if st.session_state.get(_DEVICE_KEY) not in devices:
        st.session_state[_DEVICE_KEY] = ALL_DEVICES
    left, right = st.columns(2)
    device = left.selectbox(DEVICE_LABEL, devices, key=_DEVICE_KEY)
    order = right.selectbox(ORDER_LABEL, list(SIGNAL_ORDERS), key=_ORDER_KEY)
    return [row for row in sorted_signals(optional, order) if device in (ALL_DEVICES, signal_device(row))]


def _render_optional_toggles(
    house: dict, components: dict, rows: list[SignalRow]
) -> None:
    del house, components
    optional = [
        r
        for r in rows
        if r.binding_key and not r.is_required and r.component_kind
    ]
    if not optional:
        return
    with st.expander("Optionale Signale aktivieren / deaktivieren", expanded=False):
        st.caption(
            "Ein = Binding-Schlüssel mit leerem Wert anlegen; "
            "Aus = Schlüssel entfernen. Pflichtsignale sind nicht abschaltbar."
        )
        readonly = is_shadow_config_readonly()
        if readonly:
            st.caption(SHADOW_READONLY_CAPTION)
        notice = st.session_state.pop(_TOGGLE_ERROR_KEY, None)
        if notice:
            level, text = notice
            (st.caption if level == "caption" else st.error)(text)
        for row in _select_shown(optional):
            key = _toggle_key(row)
            st.session_state[key] = bool(row.is_activated)
            st.checkbox(
                f"{row.ehal_id} — {row.meaning}",
                key=key,
                disabled=readonly,
                on_change=_on_toggle,
                args=(key, row),
            )


def _persist_docs(house: dict, components: dict) -> None:
    from ui.house_config_io import (
        _save_components_document,
        save_house_profiles,
    )

    save_house_profiles(house)
    _save_components_document(components)


def _render_export(house: dict, components: dict, *, backend: str) -> None:
    st.subheader("Export")
    mode = st.radio(
        "Umfang",
        options=["needed", "all"],
        format_func=lambda m: (
            "nur aktivierte"
            if m == "needed"
            else "alle (Pflicht + optional)"
        ),
        horizontal=True,
        key="ehal_signal_export_mode",
    )
    if backend == BACKEND_LOXONE:
        st.caption("Loxone: ZIP mit VO-/VI-Vorlagen und Signallisten-CSV.")
    else:
        st.caption(
            "Home Assistant: das YAML-Paket (Push-Carrier) steht weiter oben im "
            "Abschnitt **HA Push-Carrier** zum Download bereit. Dieser Export "
            "liefert nur die Loxone-VO/VI-Vorlagen (ZIP)."
        )
    host = st.text_input(
        "IP-Adresse des Geräts, auf dem Earnie läuft",
        value=_default_host(),
        key="ehal_signal_export_host",
    )
    port = st.number_input(
        "HTTP-Port",
        min_value=1,
        max_value=65535,
        value=_default_port(),
        key="ehal_signal_export_port",
    )
    token = st.text_input(
        "Push-Token",
        value=_default_token(),
        key="ehal_signal_export_token",
        help="EARNIE_PUSH_TOKEN — steht dann schon in den VO-Befehlen. Ohne gesetztes "
        "Token bleibt der Platzhalter stehen; Earnie ignoriert ihn.",
    )
    export_token = str(token or "").strip() or TOKEN_PLACEHOLDER
    if not VO_TOKEN_RE.match(export_token):
        st.error(
            "Push-Token: nur Buchstaben, Ziffern, _ und -, mindestens 8 Zeichen "
            "(steht unkodiert in jedem VO-Befehl)."
        )
        return
    if not str(host or "").strip():
        st.caption("Host eingeben, um den ZIP-Download freizuschalten.")
        return
    try:
        export_host = normalize_export_host(host)
    except ValueError as exc:
        st.error(str(exc))
        return
    if export_host != str(host).strip():
        st.caption(f"Adresse ohne Schema übernommen: `{export_host}`")
    try:
        payload = build_export_zip(
            house,
            components,
            host=export_host,
            port=int(port),
            mode=mode,  # type: ignore[arg-type]
            token=export_token,
            backend=backend,
        )
    except Exception as exc:  # noqa: BLE001 — show in UI
        st.error(f"Export fehlgeschlagen: {exc}")
        return
    st.download_button(
        "ZIP herunterladen (VO + VI + README)",
        data=payload,
        file_name="earnie_signal_export.zip",
        mime="application/zip",
        key="ehal_signal_export_zip",
    )


def _load_docs() -> tuple[dict, dict]:
    from ui.house_config_io import _load_components_document, load_house_profiles

    return load_house_profiles(), _load_components_document()


def _load_inbox() -> dict[str, dict[str, Any]]:
    from runtime_store.loxone_push_inbox import load_inbox

    return load_inbox()


def _load_publish_state() -> tuple[dict[str, dict[str, Any]], str | None]:
    from integrations.ehal_write import load_published_records, published_fetched_at

    return load_published_records(), published_fetched_at()


def _default_token() -> str:
    from integrations.ehal_request_http import push_token

    return str(push_token() or TOKEN_PLACEHOLDER).strip()


def _default_host() -> str:
    import os

    from integrations.ha_supervisor import supervisor_host_lan_ipv4
    from integrations.integration_scanner import (
        is_docker_bridge_ipv4,
        local_ipv4_address,
    )

    from_env = str(
        os.environ.get("EARNIE_LAN_IP") or os.environ.get("EARNIE_HOST") or ""
    ).strip()
    if from_env:
        return from_env
    host_ip = supervisor_host_lan_ipv4()
    if host_ip and not is_docker_bridge_ipv4(host_ip):
        return host_ip
    local_ip = local_ipv4_address()
    if local_ip and not is_docker_bridge_ipv4(local_ip):
        return local_ip
    return ""


def _default_port() -> int:
    try:
        import config

        cfg = getattr(config, "CONFIG", None)
        if cfg is not None and hasattr(cfg, "get_ehal_http_port"):
            return int(cfg.get_ehal_http_port())
        raw = getattr(cfg, "ehal_http_port", None) if cfg else None
        if raw is None and cfg is not None:
            raw = getattr(cfg, "ehal_loxone_http_port", None)
        if raw is None and cfg is not None:
            system = getattr(cfg, "system", None) or {}
            if isinstance(system, dict):
                raw = system.get("ehal_http_port", system.get("ehal_loxone_http_port"))
        return int(raw or 8541)
    except Exception:  # noqa: BLE001
        return 8541
