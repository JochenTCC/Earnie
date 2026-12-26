"""Show an unreadable production log on a page."""
from __future__ import annotations

import streamlit as st

from runtime_store.optimization_history import HistoryReadError


def show_history_read_error(exc: HistoryReadError, *, what: str) -> None:
    st.error(f"{what}: {exc}")
