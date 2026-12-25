"""Choose the start page (Cockpit or Monitor) from the page itself (Cockpit P1).

The choice is stored as ``ui.start_page`` in config.json. It applies from the next time
Earnie is opened: the running session keeps its start page (``navigation.keep_session_default``),
so the page under the user's URL does not change.
"""
from __future__ import annotations
from ui.frontend import st


_TITLES = {"cockpit": "Cockpit", "monitor": "Monitor"}
_SUBJECTS = {"cockpit": "Das Cockpit", "monitor": "Der Monitor"}
_SAVED_KEY = "_start_page_saved"
_ERROR_KEY = "_start_page_error"


def _on_choose(page: str) -> None:
    import config
    from runtime_store.shadow.errors import ConfigReadOnlyError

    try:
        config.set_ui_start_page(page)
    except (ConfigReadOnlyError, OSError, ValueError) as exc:
        st.session_state[_ERROR_KEY] = (page, f"Startseite nicht gespeichert: {exc}")
        return
    st.session_state.pop(_ERROR_KEY, None)
    st.session_state[_SAVED_KEY] = page


def render_start_page_control(page: str) -> None:
    """One line at the bottom of ``page``: its start page state, or a button to make it one."""
    import config

    if page not in _TITLES:
        raise ValueError(f"Unknown start page {page!r}")
    error = st.session_state.get(_ERROR_KEY)
    if error and error[0] == page:  # only on the page where the choice failed
        st.error(error[1])
    if config.get_ui_start_page() == page:
        if st.session_state.get(_SAVED_KEY) == page:
            st.caption(
                f"{_SUBJECTS[page]} ist ab dem nächsten Öffnen von Earnie deine Startseite."
            )
        else:
            st.caption(f"{_SUBJECTS[page]} ist deine Startseite.")
        return
    st.button(
        "Als Startseite verwenden",
        key=f"start_page_choose_{page}",
        on_click=_on_choose,
        args=(page,),
        help=f"Earnie öffnet künftig mit dem {_TITLES[page]}.",
    )
