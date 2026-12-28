"""Page „Sichern & Übertragen“ for the browser: support package, contact (config pack: ``pack.py``).

In Streamlit this is in the sidebar (``ui/config_pack.py``, ``ui/support_package.py``,
``ui/info_sidebar.py``). An upload arrives as raw bytes; a support request as one line of JSON
followed by the attached files, so no file is held in memory twice as text.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import config
from integrations import ehal_live
from runtime_store.config_pack import build_config_pack_bytes
from runtime_store.debug_dump_archive import resolve_output_dir
from runtime_store.live_display_loader import load_live_display_snapshot
from runtime_store.sponsoring import is_opted_out, set_opt_out
from runtime_store.support_upload import UploadJob, start_upload, upload_available
from ui import config_pack as pack
from ui import info_sidebar, sponsor_button
from ui import support_package as support
from ui import support_upload as sending
from ui.chart_context import live_now
from ui.frontend import st
from ui.github_issue_url import ISSUE_KIND_LABELS, build_github_issue_url
from ui.s2_viewport import resolve_s2_span
from ui.simulation_results import SESSION_LIVE_DISPLAY_BUNDLE
from ui.web.panels import flag, text_field
from version import __version__

logger = logging.getLogger(__name__)

_uploads: list[UploadJob] = []
_PACKAGE_NAME = re.compile(r"debug_dump_\d{8}_\d{6}\.zip")


def page() -> dict[str, Any]:
    return {
        "pack": pack.PACK_CAPTION,
        "config_only": support.CONFIG_ONLY_CAPTION,
        "full": (
            "Zusätzlich Optimierer-Historie und Cycle-Recorder "
            f"(bis zu {config.get_recorder_retention_days()} Tage Lastprofile), Logs und die Chart-Daten "
            "des laufenden Fensters. Nur an den Maintainer weitergeben, nicht öffentlich teilen."
        ),
        "upload": upload_state(),
        "history": {"label": support.FULL_HISTORY_LABEL, "help": support.FULL_HISTORY_HELP},
        "contact": info_sidebar.CONTACT_CAPTION,
        "private": info_sidebar.PRIVATE_CAPTION,
        "kinds": list(ISSUE_KIND_LABELS),
        "sponsor": {"label": sponsor_button.OPT_OUT_LABEL, "on": is_opted_out()},
    }


# --- support package -----------------------------------------------------------------------


def _parse_request(payload: bytes) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    head, _, rest = payload.partition(b"\n")
    fields = json.loads(head)
    if not isinstance(fields, dict) or not isinstance(fields.get("files"), list):
        raise ValueError("Support-Paket: Kopfzeile unvollständig.")
    files, position = [], 0
    for entry in fields["files"]:
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError("Support-Paket: Anhang ohne Name oder Größe.")
        name, size = entry
        if type(size) is not int or size < 0 or position + size > len(rest):
            raise ValueError("Support-Paket: Anhänge unvollständig übertragen.")
        files.append((re.split(r"[/\\]", str(name))[-1] or "anhang.bin", rest[position:position + size]))
        position += size
    if position != len(rest):
        raise ValueError("Support-Paket: Anhänge unvollständig übertragen.")
    return fields, files


def config_only_zip(payload: bytes) -> tuple[str, bytes]:
    _fields, files = _parse_request(payload)
    data = support.build_config_only_bundle_bytes(files, config_pack=build_config_pack_bytes(for_support=True))
    return support._timestamped_name(support.CONFIG_ONLY_ZIP_PREFIX), data


def _add_chart_data() -> str | None:
    from ui.web.payload import _bundle

    try:
        bundle = _bundle(load_live_display_snapshot(), 0, 0, resolve_s2_span(), live_now())
        soc = ehal_live.read_ess_soc()
    except Exception as exc:  # noqa: BLE001 — a broken plant is why someone sends the package
        logger.warning("support package without chart data: %s", exc, exc_info=True)
        return f"Ohne Chart-Daten: {exc}"
    if bundle is None:
        return "Ohne Chart-Daten: Es gibt keinen aktuellen Plan."
    st.session_state[SESSION_LIVE_DISPLAY_BUNDLE] = bundle
    support.remember_live_soc(soc)
    return None


def full_package(payload: bytes) -> dict[str, Any]:
    fields, files = _parse_request(payload)
    note = _add_chart_data()
    path = support.save_full_support_package(
        title=str(fields.get("title") or ""),
        symptom=str(fields.get("symptom") or ""),
        attachments=files,
        full_history=fields.get("full_history") is True,
    )
    name = support._zip_file_name(path)
    return {"name": name, "size": Path(path).stat().st_size, "message": f"Gespeichert: `{name}`", "note": note}


def package_path(name: str) -> Path:
    path = Path(resolve_output_dir()) / name
    if not _PACKAGE_NAME.fullmatch(name) or not path.is_file():
        raise ValueError("Dieses Support-Paket gibt es nicht.")
    return path


# --- sending the package -------------------------------------------------------------------


def _upload_texts() -> dict[str, str]:
    return {
        "title": sending.TITLE,
        "intro": sending.INTRO,
        "code_label": sending.CODE_LABEL,
        "code_placeholder": sending.CODE_PLACEHOLDER,
        "consent": sending.CONSENT_TEXT,
        "send": sending.SEND_LABEL,
    }


def _is_sent(path: str) -> bool:
    return any(job.zip_path == path and job.receipt is not None for job in _uploads)


def upload_state() -> dict[str, Any]:
    """Form texts, the running or last upload and the last stored ID."""
    job, last = _uploads[-1] if _uploads else None, sending.last_sent_notice(resolve_output_dir())
    running = job is not None and not job.done.is_set()
    percent = int(job.share * 100) if running else 0
    finished = sending.result_notices(job) if job is not None and not running else []
    return {
        "form": _upload_texts() if upload_available() else None,
        "name": None if job is None else Path(job.zip_path).name,
        "running": running,
        "percent": percent,
        "progress": sending.progress_text(percent) if running else None,
        "sent": sorted({Path(job.zip_path).name for job in _uploads if job.receipt is not None}),
        "notices": [{"kind": kind, "text": text} for kind, text in finished],
        "last": None if last is None else {"kind": last[0], "text": last[1]},
    }


def _send(body: dict[str, Any]) -> dict[str, Any]:
    if not upload_available():
        raise ValueError("Diese Earnie-Version kann keine Support-Pakete senden.")
    code = body.get("code")
    if not isinstance(code, str):
        raise ValueError("Upload-Code fehlt.")
    if error := sending.input_error(code, body.get("consent") is True):
        raise ValueError(error)
    path = str(package_path(text_field(body, "name")))
    if _uploads and not _uploads[-1].done.is_set():
        raise ValueError("Es wird gerade schon ein Paket gesendet.")
    if _is_sent(path):
        raise ValueError("Dieses Paket ist schon gesendet.")
    _uploads.append(start_upload(path, code=code))
    return upload_state()


# --- contact and sponsoring ----------------------------------------------------------------


def _contact(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("type") not in ISSUE_KIND_LABELS:
        raise ValueError(f"Unbekannte Art: {body.get('type')!r}.")
    topic, text = str(body.get("topic") or ""), str(body.get("text") or "")
    return {
        "issue": build_github_issue_url(body["type"], topic, text, version=__version__),
        "mail": info_sidebar.build_mailto_url(topic, text),
    }


def _sponsor(body: dict[str, Any]) -> dict[str, Any]:
    set_opt_out(flag(body))
    return page()


INPUTS = {"support_send": _send, "contact": _contact, "sponsor_opt_out": _sponsor}


def change(body: dict[str, Any]) -> dict[str, Any]:
    return INPUTS[body["kind"]](body)
