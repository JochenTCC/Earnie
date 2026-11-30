"""Show an unreadable Produktiv-Log on a page instead of a traceback (review 2026-11-30)."""
from __future__ import annotations

import streamlit as st

from runtime_store.optimization_history import HistoryReadError


def show_history_read_error(exc: HistoryReadError, *, what: str) -> None:
    st.error(f"{what}: Produktiv-Log nicht lesbar. {exc}")
