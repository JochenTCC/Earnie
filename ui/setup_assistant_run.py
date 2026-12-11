"""„Jetzt rechnen“ from the setup assistant: one request, carried out by the Szenario-Explorer.

The assistant page sets the request and switches to the Explorer. There, the cons data block
generates the consumption data when they are missing or stale, and the run controls start the
run with the page's defaults (period, horizon, references) — the same run as its own button.
The request is consumed once; an error leaves it with the message on the Explorer page.
"""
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
