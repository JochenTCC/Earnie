"""Page „EHAL-Com“ for the browser: live reads and writes, signal list, packages for the hub.

Texts, rows and rules come from the Streamlit page (``ui/pages/page_loxone_debug.py`` and the
views it uses). The write test is in ``ui/web/write_test.py``.
"""
from __future__ import annotations

import json
import math
import threading
import time
from typing import Any

import config
from ehal.signal_export import normalize_export_host
from integrations import ehal_live
from integrations.ha_carrier_yaml import ehal_base_unit, fail_safe_signals_from_docs
from integrations.ehal_request_http import push_token
from house_config.ha_fail_safe import fail_safe_choices, is_signed_fail_safe
from runtime_store import run_state
from runtime_store.ehal_setup import BACKEND_HA, BACKEND_LOXONE, BACKEND_MQTT, active_ehal_backend
from runtime_store.loxone_callback_status import format_loxone_callback_caption
from runtime_store.optimize_request import OptimizeRequestError, request_optimize
from runtime_store.shadow.errors import ConfigReadOnlyError
from runtime_store.shadow.mode import is_shadow_config_readonly, is_shadow_mode
from ui import doc_links, ehal_live_read_style, ha_carrier_download as carrier, loxone_debug as debug
from ui import ehal_signal_list as signals
from ui.auto_persist import SHADOW_READONLY_CAPTION
from ui.coarse_counter_warning import counter_warnings
from ui.fragment_refresh import status_fragment_interval_sec
from ui.loxone_debug_rows import rows_with_mapping_column_label, status_strip_parts
from ui.mqtt_connection import mqtt_status_notices
from ui.pages import page_loxone_debug as shared
from ui.web import write_test
from ui.web.panels import flag, text_field
from ui.web.service import mqtt_unconfirmed, silent_mode

_live_lock = threading.Lock()
_live_answer: tuple[float, dict[str, Any]] | None = None


def _table(rows: list[dict[str, Any]], colors: list[str] | None = None) -> dict[str, Any]:
    columns = list(rows[0]) if rows else []
    return {
        "columns": columns,
        "rows": [["" if row.get(name) is None else str(row[name]) for name in columns] for row in rows],
        "colors": colors,
    }


def _part(kind: str, content: Any) -> dict[str, Any]:
    if kind == "read_rows":
        rows = [ehal_live_read_style.apply_optional_fallback_hint(row) for row in content]
        return {"table": _table(rows, [ehal_live_read_style.row_color(row) for row in rows])}
    if kind == "write_rows":
        return {"table": _table(rows_with_mapping_column_label(content))}
    return {"kind": kind, "text": content}


def _parts(parts: debug.Parts) -> list[dict[str, Any]]:
    return [_part(kind, content) for kind, content in parts]


# --- live reads ----------------------------------------------------------------------------


def live() -> dict[str, Any]:
    """Read every signal now; windows that ask at the same time share one read."""
    global _live_answer
    with _live_lock:
        if _live_answer is None or time.monotonic() - _live_answer[0] > status_fragment_interval_sec() / 2:
            read = debug.telemetry_parts if ehal_live.is_ehal_network_backend() else debug.loxone_read_parts
            _live_answer = None
            answer = {"parts": _parts(read())}
            _live_answer = (time.monotonic(), answer)
        return _live_answer[1]


# --- live writes ---------------------------------------------------------------------------


def _writes(state: dict[str, Any] | None, silent: bool) -> list[dict[str, Any]]:
    facts, min_soc = debug.last_run_facts(state), debug.device_min_soc_part()
    if ehal_live.is_ehal_network_backend():
        failure = debug.hub_write_failure_text()
        found = [("warning", failure)] if failure else []
        found += debug.ehal_write_parts(state, **facts, ehal_writes=(state or {}).get("ehal_writes"))
    else:
        found = debug.loxone_write_parts(state, **facts, silent_now=silent)
    return _parts([*([min_soc] if min_soc else []), *found])


def _would_write() -> dict[str, Any] | None:
    if not is_shadow_mode():
        return None
    from ui import shadow_banner  # not part of the release image

    rows = shadow_banner.would_write_rows()
    return {
        "title": shadow_banner.WOULD_WRITE_TITLE,
        "part": {"table": _table(rows)} if rows else _part("caption", shadow_banner.WOULD_WRITE_NONE),
    }


# --- signal list and packages --------------------------------------------------------------


def _export(backend: str) -> dict[str, Any]:
    if backend != BACKEND_MQTT:
        return {
            "note": None,
            "caption": signals.export_caption(backend),
            "label": signals.EXPORT_LABEL,
            "modes": signals.EXPORT_MODES,
            "address": _address_form(
                signals.HOST_LABEL, signals._default_host(), signals._default_port(), signals.TOKEN_HELP
            ),
        }
    try:
        note = _part("caption", signals.mqtt_topic_note(signals.mqtt_base_topic()))
    except ValueError as exc:
        note = _part("error", str(exc))
    return {
        "note": note,
        "caption": signals.MQTT_EXPORT_CAPTION,
        "label": signals.MQTT_EXPORT_LABEL,
        "modes": None,
        "address": None,
    }


def _signals(backend: str, silent: bool) -> dict[str, Any]:
    try:
        house, components = signals._load_docs()
    except (ValueError, OSError) as exc:
        return {"error": signals.unreadable_text(exc)}
    rows = signals.signal_rows(house, components, backend=backend, silent=silent)
    optional = signals.optional_rows(rows)
    readonly = is_shadow_config_readonly()
    return {
        "error": None,
        "caption": signals.list_caption(backend),
        "empty": None if rows else signals.NO_COMPONENTS,
        "table": _table(signals._table_records(rows, backend=backend)),
        "optional": [
            {
                "id": signals._toggle_key(row),
                "label": f"{row.ehal_id} — {row.meaning}",
                "on": bool(row.is_activated),
                "device": signals.signal_device(row),
            }
            for row in optional
        ],
        "device_label": signals.DEVICE_LABEL,
        "all_devices": signals.ALL_DEVICES,
        "devices": signals.signal_devices(optional),
        "order_label": signals.ORDER_LABEL,
        "orders": {
            order: [signals._toggle_key(row) for row in signals.sorted_signals(optional, order)]
            for order in signals.SIGNAL_ORDERS
        },
        "optional_title": signals.OPTIONAL_TITLE,
        "optional_caption": signals.OPTIONAL_CAPTION,
        "readonly": SHADOW_READONLY_CAPTION if readonly else None,
        "export": _export(backend),
    }


def _address_form(host_label: str, host: str, port: int, token_help: str) -> dict[str, Any]:
    return {
        "host_label": host_label,
        "host": host,
        "port": port,
        "token_help": token_help,
        "token_hint": "gesetzt — leer lassen, um es zu verwenden" if push_token() else "nicht gesetzt",
    }


def _fail_safe_input(ehal_id: str, saved: float | None) -> dict[str, Any]:
    choices = fail_safe_choices(ehal_id)
    unit = "" if choices is not None else f" ({ehal_base_unit(ehal_id)})"
    return {
        "id": ehal_id,
        "label": f"{ehal_id}{unit}",
        "value": saved,
        "choices": None if choices is None else [[value, label] for value, label in choices.items()],
        "min": None if is_signed_fail_safe(ehal_id) else 0,
    }


def _carrier() -> dict[str, Any]:
    out = {
        "caption": carrier.PACKAGE_CAPTION,
        "fail_safe_caption": carrier.FAIL_SAFE_CAPTION,
        "readonly": SHADOW_READONLY_CAPTION if is_shadow_config_readonly() else None,
        "error": None,
        "signals": [],
        "note": None,
        **_address_form(carrier.HOST_LABEL, carrier._default_host(), carrier._default_port(), carrier.TOKEN_HELP),
    }
    try:
        house, components = carrier._load_docs()
    except (ValueError, OSError) as exc:
        return {**out, "error": carrier.unreadable_text(exc)}
    try:
        found = fail_safe_signals_from_docs(house, components)
    except ValueError as exc:
        return {**out, "error": str(exc)}
    saved = carrier.saved_fail_safe_values(house)
    out["signals"] = [_fail_safe_input(sig.ehal_id, saved.get(sig.ehal_id)) for sig in found]
    out["note"] = None if found else carrier.NO_FAIL_SAFE_SIGNAL
    return out


def _address(raw: bytes) -> tuple[dict[str, Any], str, int]:
    body = json.loads(raw)
    if not isinstance(body, dict) or not isinstance(body.get("token"), str):
        raise ValueError("Eingabe unvollständig: Adresse, Port und Token erwartet.")
    host, port = body.get("host"), body.get("port")
    if not isinstance(host, str) or not host.strip():
        raise ValueError("Bitte die Adresse des Geräts eingeben, auf dem Earnie läuft.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("HTTP-Port: ganze Zahl von 1 bis 65535 erwartet.")
    return body, normalize_export_host(host), port


def export_zip(raw: bytes) -> tuple[str, bytes]:
    """The package of the backend; an empty token field stands for the stored token."""
    if active_ehal_backend() == BACKEND_MQTT:
        return signals.MQTT_EXPORT_FILE_NAME, _mqtt_contract()
    body, host, port = _address(raw)
    if body.get("mode") not in signals.EXPORT_MODES:
        raise ValueError(f"Unbekannter Umfang: {body.get('mode')!r}.")
    house, components = signals._load_docs()
    data = signals.build_export_zip(
        house,
        components,
        host=host,
        port=port,
        mode=body["mode"],
        token=signals.checked_token(body["token"].strip() or push_token()),
        backend=active_ehal_backend(),
    )
    return signals.EXPORT_FILE_NAME, data


def _mqtt_contract() -> bytes:
    try:
        return signals.mqtt_contract_zip(*signals._load_docs())
    except ValueError as exc:
        raise ValueError(f"Export nicht möglich: {exc}") from exc


def carrier_package(raw: bytes) -> tuple[str, bytes]:
    body, host, port = _address(raw)
    if active_ehal_backend() != BACKEND_HA:
        raise ValueError("Das YAML-Paket gibt es nur mit Home Assistant als Backend.")
    token = body["token"].strip() or push_token()
    text = carrier.carrier_yaml(*carrier._load_docs(), host=host, port=port, token=token)
    return carrier.PACKAGE_FILE_NAME, text.encode("utf-8")


# --- page ----------------------------------------------------------------------------------


def _notices(backend: str) -> list[dict[str, str]]:
    broker = mqtt_status_notices(unconfirmed=mqtt_unconfirmed()) if backend == BACKEND_MQTT else []
    locked, topology = shared.cockpit_locked_notice(), shared.live_topology_notice()
    found = [*broker, *([("info", locked)] if locked else []), *([topology] if topology else [])]
    return _parts([*found, *(("warning", text) for text in counter_warnings())])


def page(message: str | None = None) -> dict[str, Any]:
    backend, state, silent = active_ehal_backend(), run_state.load_run_state(), silent_mode()
    docs = doc_links.get_page_docs("ehal-com")
    snapshot = debug.last_run_snapshot(state)
    network = ehal_live.is_ehal_network_backend()
    return {
        "title": shared.PAGE_TITLE,
        "help": f"{shared._EHAL_COM_HELP}\n\n{doc_links.markdown_doc_link(docs.primary)}",
        "message": message,
        "path": f"Konfiguration: `{config.CONFIG.config_path}`",
        "notices": _notices(backend),
        "callback": format_loxone_callback_caption() if backend == BACKEND_LOXONE else None,
        "status": _parts(status_strip_parts(state, silent=silent)),
        "reads_caption": debug.network_reads_caption() if network else debug.LOXONE_READS_CAPTION,
        "writes": _writes(state, silent),
        "would_write": _would_write(),
        "test": None if is_shadow_mode() else write_test.section(silent),
        "snapshot_title": debug.SNAPSHOT_TITLE,
        "snapshot": None if snapshot is None else json.dumps(snapshot, ensure_ascii=False, indent=2),
        "carrier": _carrier() if backend == BACKEND_HA else None,
        "signals": _signals(backend, silent),
    }


def _change_signal(body: dict[str, Any]) -> str:
    key, activated = text_field(body, "signal"), flag(body)
    rows = signals.signal_rows(*signals._load_docs(), backend=active_ehal_backend(), silent=silent_mode())
    row = next((row for row in signals.optional_rows(rows) if signals._toggle_key(row) == key), None)
    if row is None:
        raise ValueError("Dieses Signal lässt sich nicht schalten. Bitte die Seite neu laden.")
    try:
        signals.activate_signal(row, activated)
    except ConfigReadOnlyError as exc:
        raise ValueError(SHADOW_READONLY_CAPTION) from exc
    text = f"`{row.ehal_id}` {'aktiviert' if activated else 'deaktiviert'}."
    try:
        request_optimize()
    except OptimizeRequestError as exc:
        return f"{text} Das gilt erst ab dem nächsten Takt ({exc})."
    return text


def _change_fail_safe(body: dict[str, Any]) -> str:
    if active_ehal_backend() != BACKEND_HA:
        raise ValueError("Fail-safe-Werte gibt es nur mit Home Assistant als Backend.")
    values = body.get("values")
    offered = {sig.ehal_id for sig in fail_safe_signals_from_docs(*carrier._load_docs())}
    if not isinstance(values, dict) or values.keys() != offered:
        raise ValueError("Die Signale haben sich geändert. Bitte die Seite neu laden.")
    for key, value in values.items():
        if value is None:
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"{key}: Zahl erwartet.")
        if value < 0 and not is_signed_fail_safe(key):
            raise ValueError(f"{key}: Der Wert darf nicht negativ sein.")
    try:
        carrier.store_fail_safe_values({k: None if v is None else float(v) for k, v in values.items()})
    except ConfigReadOnlyError as exc:
        raise ValueError(SHADOW_READONLY_CAPTION) from exc
    return carrier.FAIL_SAFE_SAVED


INPUTS = {"signal": _change_signal, "ha_fail_safe": _change_fail_safe}


def change(body: dict[str, Any]) -> dict[str, Any]:
    return page(INPUTS[body["kind"]](body))
