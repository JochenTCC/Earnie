"""Hint in the group „Heizung“: the building data are entered once, the heating system is the
„Haus Wärme“ consumer in the group „Verbraucher“ (button: create it if missing, then open it
and scroll to it)."""
from __future__ import annotations

import json

import streamlit as st

from ui.house_config_profile_session import (
    _SESSION_CONSUMERS_KEY,
    _default_consumer,
    _scoped_key,
)

HEATING_CONSUMER_TYPE = "thermal_annual"
_JUMP_KEY = "house_heating_jump_index"
# ``GROUP_KEYS["consumers"]`` of ``ui.house_config_profile_groups`` (that module imports this one).
_CONSUMERS_GROUP_KEY = "house_profile_group_consumers"

HINT_TEXT = (
    "Die Angaben in diesem Abschnitt (Gebäude, Regelung, Wärmegewinne) beschreiben das Haus. "
    "Sie gelten für jedes Heizsystem und werden nur einmal eingegeben. Das Heizsystem selbst "
    "(Wärmequelle, Heizleistung, Speicher) ist der Verbraucher „Haus Wärme“ im Bereich "
    "„Verbraucher“; bei eingeschalteter Heizung muss es ihn geben."
)
MISSING_TEXT = "Noch kein Heizsystem: Lege im Bereich „Verbraucher“ den Verbraucher „Haus Wärme“ an."
CREATE_LABEL = "„Haus Wärme“ anlegen"
GOTO_LABEL = "Zu „Haus Wärme“"


def heating_consumer_index(consumers: list[dict]) -> int | None:
    """Index of the „Haus Wärme“ consumer, ``None`` when there is none."""
    for index, consumer in enumerate(consumers):
        if str(consumer.get("type") or "") == HEATING_CONSUMER_TYPE:
            return index
    return None


def _open_heating_consumer(session_scope: str) -> None:
    """Button callback: create „Haus Wärme“ when missing, open its form, mark the jump."""
    consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    index = heating_consumer_index(consumers)
    if index is None:
        consumers.append(_default_consumer())
        index = len(consumers) - 1
        st.session_state[_SESSION_CONSUMERS_KEY] = consumers
    # The form's expander key carries kWh/a and type; drop it so the open state is reseeded.
    expander_prefix = _scoped_key(session_scope, f"hc_consumer_expander_{index}_")
    for key in [k for k in st.session_state if isinstance(k, str) and k.startswith(expander_prefix)]:
        del st.session_state[key]
    st.session_state[_scoped_key(session_scope, f"hc_consumer_exp_open_{index}")] = True
    st.session_state[_scoped_key(session_scope, _JUMP_KEY)] = index


def render_heating_consumer_hint(session_scope: str) -> None:
    """Hint and button below the switch „Heizung betrachten“ (heating on only)."""
    st.info(HINT_TEXT)
    consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    missing = heating_consumer_index(consumers) is None
    if missing:
        st.warning(MISSING_TEXT)
    st.button(
        CREATE_LABEL if missing else GOTO_LABEL,
        key=_scoped_key(session_scope, "house_heating_goto_consumer"),
        on_click=_open_heating_consumer,
        args=(session_scope,),
    )


def render_pending_jump(session_scope: str) -> None:
    """After the consumer forms: scroll to the form the button opened (once)."""
    index = st.session_state.pop(_scoped_key(session_scope, _JUMP_KEY), None)
    if index is None:
        return
    group = json.dumps(f".st-key-{_CONSUMERS_GROUP_KEY} details")
    target = json.dumps(
        f'[class*="st-key-{_scoped_key(session_scope, f"hc_consumer_expander_{index}_")}"]'
    )
    # st.html is not iframed: the script runs in the app document.
    st.html(
        f"""
        <script>
        (function() {{
          let tries = 0;
          function jump() {{
            const group = document.querySelector({group});
            if (group && !group.open) {{
              const summary = group.querySelector('summary');
              if (summary) summary.click();
            }}
            const el = document.querySelector({target});
            if (el) {{
              // Keep the form's title clear of Streamlit's fixed top bar.
              el.style.scrollMarginTop = '4.5rem';
              el.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
            }} else if (tries++ < 20) {{
              setTimeout(jump, 100);
            }}
          }}
          jump();
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )
