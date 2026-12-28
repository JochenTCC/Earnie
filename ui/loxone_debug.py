"""EHAL-Com: Live-Lese- und Schreib-Debug für die Streamlit-UI."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import streamlit as st

import config
from integrations import ehal_live
from integrations.ehal_debug_mapping import (
    build_loxone_setpoint_io_index,
    expected_live_read_fields,
    expected_live_write_fields,
    is_live_read_field,
    is_live_write_field,
    loxone_write_field_to_io,
    mapping_or_dash,
    openems_setpoint_mapping,
    openems_telemetry_mapping,
    ordered_union,
    parse_check_wert,
    resolve_loxone_write_field,
)
from integrations.loxone_connectivity import LoxoneCheck, loxone_env_configured, run_read_checks
from runtime_store import run_state
from runtime_store.main_daemon import status as daemon_status
from ui.fragment_refresh import STATUS_FRAGMENT_RUN_EVERY
from ui.runtime_config import reload_runtime_config
from ui.sankey_produktiv import has_produktiv_run




def _format_age_text(age_sec: float | None) -> str:
    if age_sec is None:
        return "?"
    if age_sec < 120:
        return f"{int(age_sec)} s"
    return f"{int(age_sec // 60)} min"




def mapping_column_label() -> str:
    """Live-table column title for the backend address (Merker / entity / channel)."""
    if ehal_live.is_ha_backend():
        return "Mapping auf Home Assistant"
    if ehal_live.is_openems_backend():
        return "Mapping auf OpenEMS"
    if ehal_live.is_mqtt_backend():
        return "MQTT-Topic"
    ehal_live.require_loxone_backend()
    return "Mapping auf Loxone"








def _mqtt_read_topics() -> dict[str, str]:
    from ehal.loxone_push_source import get_ehal_index
    from integrations.mqtt_contract import telemetry_topic
    from settings.mqtt_settings import MqttSettingsError, load_mqtt_settings

    try:
        base = load_mqtt_settings(config.get("EHAL_MQTT")).base_topic
    except MqttSettingsError:
        return {}
    return {ehal_id: telemetry_topic(base, ehal_id) for ehal_id in get_ehal_index()}


def _mqtt_write_topics() -> dict[str, str]:
    from ehal.signal_list import build_signal_rows
    from integrations.mqtt_contract import signal_topic
    from settings.mqtt_settings import MqttSettingsError, load_mqtt_settings
    from ui.house_config_io import _load_components_document, load_house_profiles

    try:
        base = load_mqtt_settings(config.get("EHAL_MQTT")).base_topic
    except MqttSettingsError:
        return {}
    rows = build_signal_rows(load_house_profiles(), _load_components_document(), backend="mqtt")
    return {
        row.ehal_id: signal_topic(base, row.ehal_id, row.direction)
        for row in rows
        if row.direction == "write" and row.is_activated
    }


def _network_write_mapping() -> dict[str, str]:
    if ehal_live.is_mqtt_backend():
        return _mqtt_write_topics()
    if ehal_live.is_ehal_push_backend():
        from integrations.ehal_debug_mapping import ha_entity_scoped_live_mapping

        return ha_entity_scoped_live_mapping()
    if ehal_live.is_openems_backend():
        return openems_setpoint_mapping(
            ess_component=str(config.get("EHAL_OPENEMS_ESS_COMPONENT") or "ess0"),
            evcs_channels=ehal_live.get_openems_adapter().cfg.evcs_channels,
        )
    ehal_live.require_loxone_backend()
    return {}












def _omitted_write_caption(raw_count: int, rows: list[dict[str, str]]) -> str | None:
    shown = sum(1 for row in rows if row.get("Erfolg") in ("Ja", "Nein"))
    omitted = raw_count - shown
    if omitted <= 0:
        return None
    return (
        f"{omitted} weitere Schreibvorgänge (nicht gemappte Legacy-Merker) "
        "sind nicht in der Tabelle."
    )


def _telemetry_mapping_for_adapter(adapter: Any) -> dict[str, str]:
    if ehal_live.is_ehal_push_backend():
        from integrations.ehal_debug_mapping import ha_entity_scoped_live_mapping

        mapping = (
            _mqtt_read_topics() if ehal_live.is_mqtt_backend() else ha_entity_scoped_live_mapping()
        )
        if "sens_power_consumers" not in mapping:
            mapping = dict(mapping)
            mapping["sens_power_consumers"] = "—(abgeleitet)"
        return mapping
    cfg = getattr(adapter, "cfg", None)
    return openems_telemetry_mapping(
        ess_component=str(getattr(cfg, "ess_component", None) or "ess0"),
        evcs_channels=tuple(getattr(cfg, "evcs_channels", None) or ()),
    )




def render_ehal_write_error_banner() -> None:
    """Show last EHAL Write-Error-Telemetry from runtime/ehal_write_error.json."""
    from integrations.ehal_live import load_write_error

    error = load_write_error()
    if not error:
        return
    fields = ", ".join(error.get("failed_fields") or [])
    hub = error.get("hub_status")
    hub_txt = f" (Hub-Status: {hub})" if hub else ""
    st.error(
        f"**EHAL Schreibfehler** — {error.get('message', 'unbekannt')} "
        f"| Felder: {fields or '—'}{hub_txt}"
    )


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def _render_live_reads_fragment() -> None:
    reload_runtime_config()
    read_at = datetime.now().isoformat(timespec="seconds")

    if not loxone_env_configured():
        st.caption("Live-Lesen nicht möglich — Zugangsdaten fehlen.")
        return

    from runtime_store.loxone_auth_error import load_loxone_auth_error

    if load_loxone_auth_error():
        st.error(
            "Live-Lesen pausiert — Loxone-Zugang verweigert. "
            "Bitte Zugangsdaten unter **Smarthome-Backend → Anbindung** prüfen."
        )
        return

    try:
        checks = run_read_checks()
    except Exception as exc:
        st.error(f"Loxone-Lese-Prüfung fehlgeschlagen: {exc}")
        return

    ok = sum(1 for item in checks if item.passed)
    st.caption(f"{ok}/{len(checks)} Merker erfolgreich gelesen · Stand **{read_at}**")
    rows = build_read_rows(checks, read_at)
    if rows:
        from ui.ehal_live_read_style import style_live_read_rows

        st.dataframe(
            style_live_read_rows(rows),
            width="stretch",
            hide_index=True,
        )


def _local_receipt_time(raw: object) -> str:
    try:
        stamp = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return ""
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone().replace(tzinfo=None)
    return stamp.isoformat(timespec="seconds")


def _ha_push_read_info(
    sign: dict[str, str],
) -> tuple[dict[str, tuple[str, str, float | None]], dict[str, str]]:
    from integrations.ha_push_read import (
        apply_push_sign,
        load_house_components_for_ha,
        push_read_qualified_ids,
        push_sign_mode,
    )
    from runtime_store.ehal_push_inbox import memory_snapshot, read_push_value

    house, components = load_house_components_for_ha()
    inbox = memory_snapshot()
    info: dict[str, tuple[str, str, float | None]] = {}
    details: dict[str, str] = {}
    for field, qid in sorted(push_read_qualified_ids(house, components).items()):
        if qid in info:
            continue
        value, state = read_push_value(qid)
        mode = push_sign_mode(sign, field)
        if mode == "negate":
            details[qid] = "Vorzeichen gedreht (ehal.ha.sign: negate)"
        if value is not None:
            value = apply_push_sign(value, sign=sign, adapter_field=field)
        row = inbox.get(qid)
        info[qid] = (
            state,
            _local_receipt_time(row.get("last_ts")) if isinstance(row, dict) else "",
            value,
        )
    return info, details


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def _render_ehal_telemetry_fragment() -> None:
    reload_runtime_config()
    read_at = datetime.now().isoformat(timespec="seconds")
    from integrations.ehal_live import get_network_adapter, read_live_power_kw
    from integrations.ha_adapter import HaHttpError
    from integrations.openems_adapter import OpenemsHttpError

    try:
        adapter = get_network_adapter()
        telemetry = adapter.read_telemetry()
    except (OpenemsHttpError, HaHttpError, ValueError, OSError) as exc:
        st.error(f"EHAL-Telemetrie fehlgeschlagen: {exc}")
        return

    st.caption(f"EHAL-Telemetrie · Stand **{read_at}**")
    mapping = _telemetry_mapping_for_adapter(adapter)
    telemetry_payload = dict(telemetry)
    expected = None
    if ehal_live.is_ehal_push_backend():
        from integrations.ehal_debug_mapping import (
            expand_ha_telemetry_for_live,
            expected_live_read_fields,
        )
        from ui.house_config_io import load_house_profiles

        house = load_house_profiles()
        telemetry_payload = expand_ha_telemetry_for_live(telemetry_payload, house)
        expected = expected_live_read_fields(network_backend=False)
        push_info, push_details = _ha_push_read_info(dict(adapter.cfg.sign))
    else:
        push_info = None
        push_details = None
    from ui.ehal_live_read_style import style_live_read_rows

    st.dataframe(
        style_live_read_rows(
            build_telemetry_rows(
                telemetry_payload,
                read_at,
                mapping=mapping,
                expected_fields=expected,
                push_info=push_info,
                push_details=push_details,
            )
        ),
        width="stretch",
        hide_index=True,
    )
    power = read_live_power_kw()
    if power:
        st.caption(
            f"Live-Leistung (kW): PV {power['pv']} · Haus {power['house']} · "
            f"Batterie {power['battery']} · Netz {power['grid']}"
        )


def render_live_reads_section() -> None:
    st.subheader("Live-Lesen")
    if ehal_live.is_ehal_network_backend():
        hub = ehal_live.network_backend_label()
        way = "über den Broker" if ehal_live.is_mqtt_backend() else "über REST"
        st.caption(f"Backend **{hub}/EHAL** — nur `sens_*` / `get_*` Telemetrie {way}.")
        if st.button("Verbindung testen", key="ehal_debug_test_connection"):
            from integrations.ehal_live import get_network_adapter
            from integrations.ha_adapter import HaHttpError
            from integrations.openems_adapter import OpenemsHttpError

            try:
                telemetry = get_network_adapter().read_telemetry()
                st.success(f"Verbindung OK — {len(dict(telemetry))} Felder gelesen.")
                st.json(dict(telemetry))
            except (OpenemsHttpError, HaHttpError, ValueError, OSError) as exc:
                st.error(f"Verbindungstest fehlgeschlagen: {exc}")
        st.caption("Tabelle unten aktualisiert sich automatisch (ca. alle 10 Sekunden).")
        if st.button("Jetzt aktualisieren", key="ehal_debug_refresh_reads"):
            st.rerun()
        _render_ehal_telemetry_fragment()
        return

    st.caption(
        "Nur `sens_*` / `get_*`, qualifizierte IDs "
        "(`consumer.*` / `heatpump.*` / `pool.*` / `evcs.*` / `ev.*` / `ess.*`) "
        "und `request_optimize` (VO `Earnie_Request_Optimize`) · "
        "Tabelle aktualisiert sich automatisch (ca. alle 10 Sekunden)."
    )
    if st.button("Jetzt aktualisieren", key="loxone_debug_refresh_reads"):
        st.rerun()
    _render_live_reads_fragment()


def _render_write_table(rows: list[dict[str, str]]) -> None:
    st.dataframe(
        rows_with_mapping_column_label(rows),
        width="stretch",
        hide_index=True,
    )


def _render_write_summary(rows: list[dict[str, str]], raw_count: int) -> None:
    failed = [row for row in rows if row.get("Erfolg") == "Nein"]
    summary = write_summary_from_rows(rows)
    if failed:
        st.error(summary)
    else:
        st.success(summary)
    omitted = _omitted_write_caption(raw_count, rows)
    if omitted:
        st.caption(omitted)


def _render_hub_write_failure() -> None:
    from runtime_store.ehal_push_inbox import hub_write_failure_age_s

    age = hub_write_failure_age_s()
    if age is None:
        return
    if config.get("EHAL_BACKEND") == "mqtt":
        source, advice, meaning = "Das Smarthome", "Log des Smarthomes", "vom Broker bestätigt"
    else:
        source, advice, meaning = "Home Assistant", "Ziel-Entity und HA-Log", "veröffentlicht"
    st.warning(
        f"{source} meldet: mindestens ein Sollwert wurde nicht angewendet "
        f"(zuletzt vor {age:.0f} s). {advice} prüfen — „Erfolg“ unten heißt nur: {meaning}."
    )


def _render_ehal_writes(
    main_state: dict | None,
    *,
    silent_run: bool,
    completed_at: str,
    loxone_sent: dict,
    ehal_writes: list | None,
) -> None:
    _render_hub_write_failure()
    if not has_produktiv_run(main_state):
        st.caption("Noch kein Produktiv-Durchlauf — Sollwerte leer, Mapping aus Config.")
        _render_write_table(build_ehal_write_rows([]))
        return
    if silent_run or ehal_writes is None:
        if silent_run:
            st.info("Silent-Modus beim letzten Lauf — keine EHAL-Schreibvorgänge.")
        else:
            st.warning(
                "Der letzte Lauf war nicht im Silent-Modus, hat aber keine "
                "EHAL-Schreibdaten (`ehal_writes`) gespeichert. Unten stehen die "
                "geplanten Sollwerte, nicht die geschriebenen — Optimierer-Log prüfen."
            )
        _render_write_table(
            build_intended_write_rows(loxone_sent, completed_at)
            if loxone_sent
            else build_ehal_write_rows([])
        )
        return
    write_rows = build_ehal_write_rows(ehal_writes or [])
    if ehal_writes:
        _render_write_summary(write_rows, len(ehal_writes))
    else:
        st.caption("Letzter Lauf ohne EHAL-Schreibdatensätze.")
    _render_write_table(write_rows)


def _render_loxone_writes(
    main_state: dict | None,
    *,
    silent_now: bool,
    silent_run: bool,
    completed_at: str,
    loxone_sent: dict,
) -> None:
    if not has_produktiv_run(main_state):
        st.caption("Noch kein Produktiv-Durchlauf — Sollwerte leer, Mapping aus Config.")
        _render_write_table(build_write_rows_from_trace([]))
        return

    loxone_writes = main_state.get("loxone_writes")

    if silent_run or loxone_writes is None:
        st.info("Silent-Modus beim letzten Lauf — keine Schreibvorgänge ausgeführt.")
        _render_write_table(build_intended_write_rows(loxone_sent, completed_at))
        if not loxone_sent and silent_now:
            st.caption("Keine `loxone_sent`-Werte im letzten Lauf gespeichert.")
        return

    if not loxone_writes:
        st.warning(
            "Letzter Lauf ohne Silent-Modus, aber keine `loxone_writes` gespeichert "
            "(Lauf vor dem Debug-Update?)."
        )
        _render_write_table(
            build_intended_write_rows(loxone_sent, completed_at)
            if loxone_sent
            else build_write_rows_from_trace([])
        )
        return

    write_rows = build_write_rows_from_trace(loxone_writes)
    _render_write_summary(write_rows, len(loxone_writes))
    _render_write_table(write_rows)


def _render_device_min_soc_status() -> None:
    from integrations.ehal_live_ess_min_soc import status_text

    try:
        text = status_text()
    except (OSError, ValueError) as exc:
        st.warning(f"Geräte-Min-SoC: Status nicht lesbar ({exc})")
        return
    if text:
        st.caption(text)


def render_last_writes_section(main_state: dict | None) -> None:
    st.subheader("Live-Schreiben")
    _render_device_min_soc_status()

    silent_now = config.is_silent_mode()
    silent_run = bool(
        (main_state or {}).get("silent_mode", (main_state or {}).get("loxone_silent_mode"))
    )
    completed_at = str((main_state or {}).get("completed_at") or "")
    loxone_sent = (main_state or {}).get("loxone_sent") or {}

    if ehal_live.is_ehal_network_backend():
        _render_ehal_writes(
            main_state,
            silent_run=silent_run,
            completed_at=completed_at,
            loxone_sent=loxone_sent,
            ehal_writes=(main_state or {}).get("ehal_writes"),
        )
        return

    _render_loxone_writes(
        main_state,
        silent_now=silent_now,
        silent_run=silent_run,
        completed_at=completed_at,
        loxone_sent=loxone_sent,
    )


def render_last_run_snapshot_expander(main_state: dict | None) -> None:
    if not has_produktiv_run(main_state):
        return
    with st.expander("Letzter Lauf — Lese-Snapshot aus run_state"):
        st.json(
            {
                "completed_at": main_state.get("completed_at"),
                "soc_percent": main_state.get("soc_percent"),
                "flex_live_kw": main_state.get("flex_live_kw"),
                "flex_measured_ids": main_state.get("flex_measured_ids"),
                "event_trigger_snapshot": main_state.get("event_trigger_snapshot"),
                "consumption_snapshot": main_state.get("consumption_snapshot"),
                "ehal_writes": main_state.get("ehal_writes"),
            }
        )


def render_loxone_debug_block() -> None:
    reload_runtime_config()
    main_state = run_state.load_run_state()
    render_status_strip(main_state)
    render_live_reads_section()
    render_last_writes_section(main_state)
    from runtime_store.shadow.mode import is_shadow_mode

    if is_shadow_mode():
        from ui.shadow_banner import render_shadow_would_write_table

        render_shadow_would_write_table()
    else:
        from ui.ehal_write_test import render_write_test_section

        render_write_test_section()
    render_last_run_snapshot_expander(main_state)

from ui.loxone_debug_rows import (  # noqa: E402
    _write_row,
    build_ehal_write_rows,
    build_intended_write_rows,
    build_read_rows,
    build_telemetry_rows,
    build_write_rows_from_trace,
    read_check_status_label,
    render_status_strip,
    rows_with_mapping_column_label,
    status_strip_banner,
    write_summary_from_rows,
)
