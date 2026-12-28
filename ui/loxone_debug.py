"""EHAL-Com: Live-Lesen und Live-Schreiben.

The ``*_parts`` functions return what a section shows as ``(kind, content)`` for both UIs: a text
with the kind of its notice (``caption``, ``info``, ``success``, ``warning``, ``error``) or rows of a
table (``read_rows``, ``write_rows``).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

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
from ui.frontend import st
from ui.runtime_config import reload_runtime_config
from ui.sankey_produktiv import has_produktiv_run

Parts = list[tuple[str, Any]]

LOXONE_READS_CAPTION = (
    "Nur `sens_*` / `get_*`, qualifizierte IDs "
    "(`consumer.*` / `heatpump.*` / `pool.*` / `evcs.*` / `ev.*` / `ess.*`) "
    "und `request_optimize` (VO `Earnie_Request_Optimize`) · "
    "Tabelle aktualisiert sich automatisch (ca. alle 10 Sekunden)."
)
SNAPSHOT_TITLE = "Letzter Lauf — Lese-Snapshot aus run_state"


def _render_parts(parts: Parts) -> None:
    for kind, content in parts:
        if kind == "read_rows":
            from ui.ehal_live_read_style import style_live_read_rows

            st.dataframe(style_live_read_rows(content), width="stretch", hide_index=True)
        elif kind == "write_rows":
            _render_write_table(content)
        else:
            getattr(st, kind)(content)


def network_reads_caption() -> str:
    hub = ehal_live.network_backend_label()
    way = "über den Broker" if ehal_live.is_mqtt_backend() else "über REST"
    return f"Backend **{hub}/EHAL** — nur `sens_*` / `get_*` Telemetrie {way}."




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


def _network_write_mapping() -> dict[str, str]:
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




def ehal_write_error_text() -> str | None:
    """Last EHAL Write-Error-Telemetry from runtime/ehal_write_error.json."""
    from integrations.ehal_live import load_write_error

    error = load_write_error()
    if not error:
        return None
    fields = ", ".join(error.get("failed_fields") or [])
    hub = error.get("hub_status")
    hub_txt = f" (Hub-Status: {hub})" if hub else ""
    return (
        f"**EHAL Schreibfehler** — {error.get('message', 'unbekannt')} "
        f"| Felder: {fields or '—'}{hub_txt}"
    )


def loxone_read_parts() -> Parts:
    """Every configured Merker, read now from the Miniserver or the push inbox."""
    read_at = datetime.now().isoformat(timespec="seconds")

    if not loxone_env_configured():
        return [("caption", "Live-Lesen nicht möglich — Zugangsdaten fehlen.")]

    from runtime_store.loxone_auth_error import load_loxone_auth_error

    if load_loxone_auth_error():
        return [(
            "error",
            "Live-Lesen pausiert — Loxone-Zugang verweigert. "
            "Bitte Zugangsdaten unter **Smarthome-Backend → Anbindung** prüfen.",
        )]

    try:
        checks = run_read_checks()
    except Exception as exc:  # noqa: BLE001 — shown
        return [("error", f"Loxone-Lese-Prüfung fehlgeschlagen: {exc}")]

    ok = sum(1 for item in checks if item.passed)
    parts: Parts = [
        ("caption", f"{ok}/{len(checks)} Merker erfolgreich gelesen · Stand **{read_at}**")
    ]
    rows = build_read_rows(checks, read_at)
    if rows:
        parts.append(("read_rows", rows))
    return parts


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def _render_live_reads_fragment() -> None:
    reload_runtime_config()
    _render_parts(loxone_read_parts())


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


def telemetry_parts() -> Parts:
    """Telemetry of Home Assistant or OpenEMS, read now."""
    read_at = datetime.now().isoformat(timespec="seconds")
    from integrations.ehal_live import get_network_adapter, read_live_power_kw
    from integrations.ha_adapter import HaHttpError
    from integrations.openems_adapter import OpenemsHttpError

    try:
        adapter = get_network_adapter()
        telemetry = adapter.read_telemetry()
    except (OpenemsHttpError, HaHttpError, ValueError, OSError) as exc:
        return [("error", f"EHAL-Telemetrie fehlgeschlagen: {exc}")]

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
    rows = build_telemetry_rows(
        telemetry_payload,
        read_at,
        mapping=mapping,
        expected_fields=expected,
        push_info=push_info,
        push_details=push_details,
    )
    parts: Parts = [("caption", f"EHAL-Telemetrie · Stand **{read_at}**"), ("read_rows", rows)]
    power = read_live_power_kw()
    if power:
        parts.append((
            "caption",
            f"Live-Leistung (kW): PV {power['pv']} · Haus {power['house']} · "
            f"Batterie {power['battery']} · Netz {power['grid']}",
        ))
    return parts


@st.fragment(run_every=STATUS_FRAGMENT_RUN_EVERY)
def _render_ehal_telemetry_fragment() -> None:
    reload_runtime_config()
    _render_parts(telemetry_parts())


def render_live_reads_section() -> None:
    st.subheader("Live-Lesen")
    if ehal_live.is_ehal_network_backend():
        st.caption(network_reads_caption())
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

    st.caption(LOXONE_READS_CAPTION)
    if st.button("Jetzt aktualisieren", key="loxone_debug_refresh_reads"):
        st.rerun()
    _render_live_reads_fragment()


def _render_write_table(rows: list[dict[str, str]]) -> None:
    st.dataframe(
        rows_with_mapping_column_label(rows),
        width="stretch",
        hide_index=True,
    )


def write_summary_parts(rows: list[dict[str, str]], raw_count: int) -> Parts:
    """Success/error summary plus the omitted-Merker caption."""
    failed = any(row.get("Erfolg") == "Nein" for row in rows)
    parts: Parts = [("error" if failed else "success", write_summary_from_rows(rows))]
    omitted = _omitted_write_caption(raw_count, rows)
    if omitted:
        parts.append(("caption", omitted))
    return parts


def _render_write_summary(rows: list[dict[str, str]], raw_count: int) -> None:
    _render_parts(write_summary_parts(rows, raw_count))


def hub_write_failure_text() -> str | None:
    """Home Assistant reports (push ``hub_write_failed``) that a setpoint was not applied."""
    from runtime_store.ehal_push_inbox import hub_write_failure_age_s

    age = hub_write_failure_age_s()
    if age is None:
        return None
    return (
        f"Home Assistant meldet: mindestens ein Sollwert wurde nicht angewendet "
        f"(zuletzt vor {age:.0f} s). Ziel-Entity und HA-Log prüfen — „Erfolg“ unten "
        "heißt nur: veröffentlicht."
    )


def _render_hub_write_failure() -> None:
    text = hub_write_failure_text()
    if text:
        st.warning(text)


def ehal_write_parts(
    main_state: dict | None,
    *,
    silent_run: bool,
    completed_at: str,
    loxone_sent: dict,
    ehal_writes: list | None,
) -> Parts:
    if not has_produktiv_run(main_state):
        return [
            ("caption", "Noch kein Produktiv-Durchlauf — Sollwerte leer, Mapping aus Config."),
            ("write_rows", build_ehal_write_rows([])),
        ]
    if silent_run or ehal_writes is None:
        notice = (
            ("info", "Silent-Modus beim letzten Lauf — keine EHAL-Schreibvorgänge.")
            if silent_run
            else (
                "warning",
                "Der letzte Lauf war nicht im Silent-Modus, hat aber keine "
                "EHAL-Schreibdaten (`ehal_writes`) gespeichert. Unten stehen die "
                "geplanten Sollwerte, nicht die geschriebenen — Optimierer-Log prüfen.",
            )
        )
        rows = (
            build_intended_write_rows(loxone_sent, completed_at)
            if loxone_sent
            else build_ehal_write_rows([])
        )
        return [notice, ("write_rows", rows)]
    rows = build_ehal_write_rows(ehal_writes)
    summary = (
        write_summary_parts(rows, len(ehal_writes))
        if ehal_writes
        else [("caption", "Letzter Lauf ohne EHAL-Schreibdatensätze.")]
    )
    return [*summary, ("write_rows", rows)]


def _render_ehal_writes(main_state: dict | None, **run: Any) -> None:
    _render_hub_write_failure()
    _render_parts(ehal_write_parts(main_state, **run))


def loxone_write_parts(
    main_state: dict | None,
    *,
    silent_now: bool,
    silent_run: bool,
    completed_at: str,
    loxone_sent: dict,
) -> Parts:
    if not has_produktiv_run(main_state):
        return [
            ("caption", "Noch kein Produktiv-Durchlauf — Sollwerte leer, Mapping aus Config."),
            ("write_rows", build_write_rows_from_trace([])),
        ]

    loxone_writes = main_state.get("loxone_writes")

    if silent_run or loxone_writes is None:
        parts: Parts = [
            ("info", "Silent-Modus beim letzten Lauf — keine Schreibvorgänge ausgeführt."),
            ("write_rows", build_intended_write_rows(loxone_sent, completed_at)),
        ]
        if not loxone_sent and silent_now:
            parts.append(("caption", "Keine `loxone_sent`-Werte im letzten Lauf gespeichert."))
        return parts

    if not loxone_writes:
        rows = (
            build_intended_write_rows(loxone_sent, completed_at)
            if loxone_sent
            else build_write_rows_from_trace([])
        )
        return [
            (
                "warning",
                "Letzter Lauf ohne Silent-Modus, aber keine `loxone_writes` gespeichert "
                "(Lauf vor dem Debug-Update?).",
            ),
            ("write_rows", rows),
        ]

    rows = build_write_rows_from_trace(loxone_writes)
    return [*write_summary_parts(rows, len(loxone_writes)), ("write_rows", rows)]


def device_min_soc_part() -> tuple[str, str] | None:
    """Held device minimum SoC and today's writes (``set_ess_min_soc``, flash-limited)."""
    from integrations.ehal_live_ess_min_soc import status_text

    try:
        text = status_text()
    except (OSError, ValueError) as exc:
        return "warning", f"Geräte-Min-SoC: Status nicht lesbar ({exc})"
    return ("caption", text) if text else None


def last_run_facts(main_state: dict | None) -> dict[str, Any]:
    """What the last run stored, as the write sections take it."""
    state = main_state or {}
    return {
        "silent_run": bool(state.get("silent_mode", state.get("loxone_silent_mode"))),
        "completed_at": str(state.get("completed_at") or ""),
        "loxone_sent": state.get("loxone_sent") or {},
    }


def render_last_writes_section(main_state: dict | None) -> None:
    st.subheader("Live-Schreiben")
    min_soc = device_min_soc_part()
    if min_soc:
        _render_parts([min_soc])
    facts = last_run_facts(main_state)
    if ehal_live.is_ehal_network_backend():
        _render_ehal_writes(main_state, **facts, ehal_writes=(main_state or {}).get("ehal_writes"))
        return
    _render_parts(loxone_write_parts(main_state, **facts, silent_now=config.is_silent_mode()))


def last_run_snapshot(main_state: dict | None) -> dict[str, Any] | None:
    if not has_produktiv_run(main_state):
        return None
    keys = (
        "completed_at", "soc_percent", "flex_live_kw", "flex_measured_ids",
        "event_trigger_snapshot", "consumption_snapshot", "ehal_writes",
    )
    return {key: main_state.get(key) for key in keys}


def render_last_run_snapshot_expander(main_state: dict | None) -> None:
    snapshot = last_run_snapshot(main_state)
    if snapshot is None:
        return
    with st.expander(SNAPSHOT_TITLE):
        st.json(snapshot)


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
