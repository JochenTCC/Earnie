"""„Jetzt rechnen“ from the setup assistant: one request, carried out by the Szenario-Explorer."""
from __future__ import annotations

import streamlit as st

FIRST_RESULT_KEY = "setup_assistant_first_result"
FIRST_RESULT_STATUS = "Erstes Ergebnis aus der Einrichtung wird gerechnet …"


def request_first_result() -> None:
    st.session_state[FIRST_RESULT_KEY] = True


def first_result_requested() -> bool:
    return bool(st.session_state.get(FIRST_RESULT_KEY))


def clear_first_result_request() -> None:
    st.session_state.pop(FIRST_RESULT_KEY, None)
