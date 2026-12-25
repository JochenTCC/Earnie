"""Debounced auto-persist helper for Streamlit editors."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from ui.frontend import st


SHADOW_READONLY_CAPTION = "Shadow-Modus: Konfiguration schreibgeschützt — nicht gespeichert."


class PersistRejected(Exception):
    """Raised by a ``save`` callback that refused the write.

    The callback has already shown why (``st.error``); ``auto_persist`` then
    neither records the payload as saved nor flashes ``Gespeichert``, and
    returns False so callers do not ``st.rerun()`` the message away.
    """


def require_saved(result: Any) -> Any:
    """Return ``result`` of a store save helper, or raise ``PersistRejected`` on ``None``."""
    if result is None:
        raise PersistRejected()
    return result


def warn_not_saved(subject: str, blockers: list[str]) -> None:
    """Tell the user why an incomplete form is not auto-saved (``ready`` is False)."""
    st.warning(
        f"{subject} noch nicht gespeichert: "
        + (", ".join(blockers) if blockers else "Formular unvollständig")
        + ". Beim Verlassen des Tabs geht der Entwurf verloren."
    )


def payload_fingerprint(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def persisted_state_known(state_key: str) -> bool:
    """True once ``auto_persist`` (or ``seed_persisted``) recorded a fingerprint for ``state_key``."""
    return f"_auto_persist_fp::{state_key}" in st.session_state


def seed_persisted(state_key: str, payload: Any) -> None:
    """Record ``payload`` as the saved state without writing.

    For a form whose widgets were just seeded from disk and whose file already
    holds what a save would write: the next ``auto_persist`` then writes only
    after a real edit. Callers must have checked the file (dry run) first — a
    seed from widget values alone would swallow an edit made during the first run.
    """
    st.session_state[f"_auto_persist_fp::{state_key}"] = payload_fingerprint(payload)


def new_draft_unchanged(state_key: str, payload: Any) -> bool:
    """True while a "— neu —" draft still equals its first render: nothing to create yet.

    The first call records ``payload`` as the draft baseline. Editors call
    ``forget_new_draft_baseline`` whenever they reseed the draft widgets, so the next
    draft (other default label, other template) gets its own baseline.
    """
    fingerprint = payload_fingerprint(payload)
    baseline = st.session_state.setdefault(f"_draft_baseline::{state_key}", fingerprint)
    return baseline == fingerprint


def forget_new_draft_baseline(state_key: str) -> None:
    st.session_state.pop(f"_draft_baseline::{state_key}", None)


def forget_persisted(state_key: str) -> None:
    """Drop the saved fingerprint of ``state_key`` (its entry was deleted from the file)."""
    st.session_state.pop(f"_auto_persist_fp::{state_key}", None)


def auto_persist(
    *,
    state_key: str,
    payload: Any,
    save: Callable[[], Any],
    ready: bool = True,
    success_caption: str = "Gespeichert",
    rerun_follows: bool = True,
) -> bool:
    """
    Persist ``payload`` when it differs from the last saved fingerprint.

    Returns True when a write was performed. Skips when ``ready`` is False
    (incomplete / invalid form). A ``save`` callback that raises
    ``PersistRejected`` leaves the fingerprint untouched and returns False. When Shadow shares Prod config (read-only),
    skips writes without crashing.

    Success captions survive one ``st.rerun()`` via a session flash key so
    callers that rerun after write still show ``Gespeichert``. A caller that does
    **not** rerun after the write passes ``rerun_follows=False``: the caption is
    shown in this run only, and no flash is left for the next run (which may be
    a different user action, e.g. a rejected edit).
    """
    flash_key = f"_auto_persist_flash::{state_key}"
    pending_flash = st.session_state.pop(flash_key, None)
    if pending_flash:
        st.caption(str(pending_flash))

    if not ready:
        return False
    fingerprint = payload_fingerprint(payload)
    last_key = f"_auto_persist_fp::{state_key}"
    if st.session_state.get(last_key) == fingerprint:
        return False
    from runtime_store.shadow.errors import ConfigReadOnlyError
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        st.session_state[last_key] = fingerprint
        st.caption(SHADOW_READONLY_CAPTION)
        return False
    try:
        save()
    except ConfigReadOnlyError:
        st.session_state[last_key] = fingerprint
        st.caption(SHADOW_READONLY_CAPTION)
        return False
    except PersistRejected:
        return False
    st.session_state[last_key] = fingerprint
    # Flash for post-rerun; caption now for callers that do not rerun.
    if rerun_follows:
        st.session_state[flash_key] = success_caption
    st.caption(success_caption)
    return True
