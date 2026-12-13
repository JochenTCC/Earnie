"""Hausprofil group „Heizung“, block „Heizsystem“: the „Haus Wärme“ row (layout doc, Variant 1).

The heating system stays a ``thermal_annual`` row of the profile's consumers (data model
unchanged), but it is not shown in the group „Verbraucher“: its fields render here, below the
building fields. Switching „Heizung betrachten“ on creates the row when the profile has none;
a profile that is opened with the switch on and no row shows a warning and a button instead
(opening the page never writes the file).
"""
from __future__ import annotations

import streamlit as st

from ui.house_config_profile_session import (
    _SESSION_CONSUMERS_KEY,
    _default_consumer,
    _scoped_key,
)

HEATING_CONSUMER_TYPE = "thermal_annual"
SWITCH_KEY = "house_heating_enabled"
MISSING_TEXT = "Noch kein Heizsystem: Ohne Heizsystem kann Earnie die Heizung nicht planen."
CREATE_LABEL = "Heizsystem anlegen"
DUPLICATE_TEXT = (
    "Das Profil hat mehr als einen Verbraucher „Haus Wärme“. Earnie zeigt und plant nur den "
    "ersten ({label}); die weiteren bleiben unverändert gespeichert. Bitte die Datei bereinigen."
)


def heating_consumer_indices(consumers: list[dict]) -> list[int]:
    """Indices of the „Haus Wärme“ rows (normally none or one)."""
    return [
        index
        for index, consumer in enumerate(consumers)
        if str(consumer.get("type") or "") == HEATING_CONSUMER_TYPE
    ]


def heating_consumer_index(consumers: list[dict]) -> int | None:
    """Index of the „Haus Wärme“ row the form edits, ``None`` when there is none."""
    indices = heating_consumer_indices(consumers)
    return indices[0] if indices else None


def create_heating_consumer() -> None:
    """Append a „Haus Wärme“ row with the defaults when the form has none."""
    consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    if heating_consumer_index(consumers) is not None:
        return
    consumers.append(_default_consumer())
    st.session_state[_SESSION_CONSUMERS_KEY] = consumers


def on_heating_switch(session_scope: str) -> None:
    """Callback of „Heizung betrachten“: switching on creates the missing heating system."""
    if st.session_state.get(_scoped_key(session_scope, SWITCH_KEY)):
        create_heating_consumer()


def render_heating_system(
    *, session_scope: str, consumers: list[dict], location: dict
) -> tuple[int | None, dict | None]:
    """Block „Heizsystem“; returns the row's index and its edited item (``None`` without row)."""
    indices = heating_consumer_indices(consumers)
    if not indices:
        st.warning(MISSING_TEXT)
        st.button(
            CREATE_LABEL,
            key=_scoped_key(session_scope, "house_heating_create_system"),
            on_click=create_heating_consumer,
        )
        return None, None
    index = indices[0]
    consumer = consumers[index]
    if len(indices) > 1:
        st.error(DUPLICATE_TEXT.format(label=consumer.get("label") or consumer.get("id") or "?"))
    from ui.house_config_profile_consumers import _render_consumer_form_body
    from ui.house_config_profile_thermal_annual import _reference_system_heading

    st.markdown(_reference_system_heading(consumer, session_scope=session_scope))
    st.caption(
        "Die eingebaute Heizung. Weitere Heizsysteme für den Vergleich im Szenario-Explorer "
        "im Bereich „Heizsysteme“ oben anlegen."
    )
    item = _render_consumer_form_body(
        consumer,
        index,
        internal_gain_shown=False,
        latitude=location["latitude"],
        longitude=location["longitude"],
        session_scope=session_scope,
        horizon_fields=location,
    )
    return index, item
