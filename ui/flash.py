"""One-shot notices that survive ``st.rerun()``."""
from __future__ import annotations

from ui.frontend import st

_SESSION_KEY = "_flash_notices"
_KINDS = ("success", "info", "warning", "error")


def flash(kind: str, text: str) -> None:
    """Queue ``text`` to be shown (as ``st.<kind>``) on the next run."""
    if kind not in _KINDS:
        raise ValueError(f"Unknown flash kind {kind!r}; expected one of {_KINDS}")
    queue = st.session_state.setdefault(_SESSION_KEY, [])
    queue.append((kind, str(text)))


def render_flash_notices() -> None:
    """Show and clear the notices queued by ``flash``."""
    for kind, text in st.session_state.pop(_SESSION_KEY, []):
        getattr(st, kind)(text)
