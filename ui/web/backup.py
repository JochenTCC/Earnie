"""Page „Sichern & Übertragen“ for the browser: config pack, support package, contact.

In Streamlit this is in the sidebar (``ui/config_pack.py``, ``ui/support_package.py``,
``ui/info_sidebar.py``). An upload arrives as raw bytes; a support request as one line of JSON
followed by the attached files, so no file is held in memory twice as text.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import config
from integrations import ehal_live
from runtime_store.config_pack import build_config_pack_bytes, default_pack_filename
from runtime_store.debug_dump_archive import resolve_output_dir
from runtime_store.live_display_loader import load_live_display_snapshot
from runtime_store.main_daemon import project_root
from runtime_store.sponsoring import is_opted_out, set_opt_out
from ui import config_pack as pack
from ui import info_sidebar, sponsor_button
from ui import support_package as support
from ui.chart_context import live_now
from ui.frontend import st
from ui.github_issue_url import ISSUE_KIND_LABELS, build_github_issue_url
from ui.s2_viewport import resolve_s2_span
from ui.simulation_results import SESSION_LIVE_DISPLAY_BUNDLE
from ui.web.panels import flag
from ui.web.restart import restart_soon
from ui.web.service import RESTARTING
from version import __version__

logger = logging.getLogger(__name__)

_IMPORT_TIMEOUT_SEC = 120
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
        "history": {"label": support.FULL_HISTORY_LABEL, "help": support.FULL_HISTORY_HELP},
        "contact": info_sidebar.CONTACT_CAPTION,
        "private": info_sidebar.PRIVATE_CAPTION,
        "kinds": list(ISSUE_KIND_LABELS),
        "sponsor": {"label": sponsor_button.OPT_OUT_LABEL, "on": is_opted_out()},
    }


# --- config pack ---------------------------------------------------------------------------


def config_zip() -> tuple[str, bytes]:
    return default_pack_filename(), build_config_pack_bytes()


def import_config(payload: bytes) -> dict[str, Any]:
    """Import in a process of its own (``scripts/import_config_pack.py``), then restart."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", "scripts.import_config_pack"],
            input=payload, capture_output=True, cwd=project_root(), timeout=_IMPORT_TIMEOUT_SEC, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Der Import hat nach {_IMPORT_TIMEOUT_SEC} s nicht geantwortet.") from exc
    lines = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if done.returncode != 0 or not lines:
        logger.error("config pack import failed: %s", done.stderr.decode("utf-8", errors="replace")[-4000:])
        raise ValueError("Der Import ist abgebrochen, Details stehen im Log.")
    answer = json.loads(lines[-1])
    if "error" in answer:
        raise ValueError(answer["error"])
    restart_soon()
    return {"message": f"Importiert: {len(answer['written'])} Datei(en). {RESTARTING}", "restarting": True}


# --- support package -----------------------------------------------------------------------


def _parse_request(payload: bytes) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """First line: JSON with the texts and ``files`` as [name, size]; then the files."""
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
    """Hand the charts of the running window to ``save_full_support_package``; says why not."""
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


# --- contact and sponsoring ----------------------------------------------------------------


def _contact(body: dict[str, Any]) -> dict[str, Any]:
    """Links for the filled form; Earnie sends nothing."""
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


INPUTS = {"contact": _contact, "sponsor_opt_out": _sponsor}


def change(body: dict[str, Any]) -> dict[str, Any]:
    return INPUTS[body["kind"]](body)
