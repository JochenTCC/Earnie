"""Registration of this installation at the Earnie project (``docs/workflow/support-upload.md``)."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from runtime_store.install_identity import ensure_install_key, install_id
from runtime_store.migration.io_util import write_json_atomic
from runtime_store.persist_paths import runtime_path
from runtime_store.registry_entitlement import check_entitlement, default_registry_path, registry_status
from runtime_store.server_endpoints import url_for
from runtime_store.support_upload import SupportUploadError, post_signed

PATH_REGISTER = "/support/v1/registration"
PATH_STATUS = "/support/v1/registration/status"
REGISTRATION_TEXT_VERSION = 1
STATE_FILENAME = "earnie_registration.json"
SET_ASIDE_SUFFIX = ".invalid"
CHECK_INTERVAL = timedelta(minutes=15)

NONE = "none"
REQUESTED = "requested"
APPROVED = "approved"
REVOKED = "revoked"

logger = logging.getLogger(__name__)
_poll_lock = threading.Lock()


def _state_path() -> Path:
    return Path(runtime_path(STATE_FILENAME))


def _read_state() -> dict[str, Any]:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return state if state.get("install_id") == install_id() else {}


def _write_state(status: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json_atomic(_state_path(), {"install_id": install_id(), "status": status, "checked_at": now})


def registration_state() -> str:
    """``none``, ``requested``, ``approved`` or ``revoked``."""
    if registry_status().status == "valid":
        return APPROVED
    status = _read_state().get("status", NONE)
    return NONE if status == APPROVED else status


def _set_aside_entitlement() -> None:
    if registry_status().status == "valid":
        path = Path(default_registry_path())
        os.replace(path, path.with_name(path.name + SET_ASIDE_SUFFIX))


def apply_refusal(code: str) -> None:
    """Take over that the server no longer knows this installation or has revoked it."""
    status = {"install_unknown": NONE, "install_revoked": REVOKED}.get(code)
    if status is not None:
        _set_aside_entitlement()
        _write_state(status)


def _apply(answer: dict[str, object]) -> str:
    status = str(answer.get("status"))
    if status == APPROVED:
        entitlement = answer.get("entitlement")
        if not isinstance(entitlement, dict) or check_entitlement(entitlement).status != "valid":
            raise SupportUploadError("entitlement")
        write_json_atomic(Path(default_registry_path()), entitlement)
    elif status == REVOKED:
        _set_aside_entitlement()
    elif status != REQUESTED:
        raise SupportUploadError("unexpected_answer")
    _write_state(status)
    return status


def register(*, code: str = "", base_url: str | None = None) -> str:
    """Ask for the registration of this installation; returns its state. Raises ``SupportUploadError``."""
    ensure_install_key()
    headers = {"X-Earnie-Consent-Version": str(REGISTRATION_TEXT_VERSION)}
    if code.strip():
        headers["X-Earnie-Upload-Code"] = code.strip()
    return _apply(post_signed(_url(PATH_REGISTER, base_url), PATH_REGISTER, headers))


def refresh(*, base_url: str | None = None) -> str:
    """Ask for the state of the registration and store it; raises ``SupportUploadError``."""
    try:
        return _apply(post_signed(_url(PATH_STATUS, base_url), PATH_STATUS, {}))
    except SupportUploadError as exc:
        apply_refusal(exc.code)
        raise


def _url(path: str, base_url: str | None) -> str:
    return url_for(path) if base_url is None else base_url + path


def _poll() -> None:
    try:
        refresh()
    except SupportUploadError as exc:
        logger.info("Registrierung: Status nicht abgefragt (%s)", exc.code)
    except (OSError, ValueError) as exc:
        logger.warning("Registrierung: Status nicht abgefragt: %s", exc)


def poll_if_due() -> bool:
    """Ask in the background for the answer to an open request, at most every 15 minutes."""
    with _poll_lock:
        state = _read_state()
        if state.get("status") != REQUESTED:
            return False
        if datetime.now(timezone.utc) - datetime.fromisoformat(state["checked_at"]) < CHECK_INTERVAL:
            return False
        _write_state(REQUESTED)
    threading.Thread(target=_poll, name="install-registration", daemon=True).start()
    return True
