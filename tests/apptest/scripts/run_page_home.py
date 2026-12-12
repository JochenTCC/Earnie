import streamlit as st

from ui.navigation import _NAV_PAGES_SESSION_KEY
from ui.pages import page_home


def _cockpit() -> None:
    page_home.render()


# page_home links to the Monitor through the navigation map, so the script registers both pages.
monitor = st.Page(lambda: st.write("monitor"), title="Monitor", url_path="monitor")
cockpit = st.Page(_cockpit, title="Cockpit", url_path="cockpit", default=True)
st.session_state[_NAV_PAGES_SESSION_KEY] = {"cockpit": cockpit, "monitor": monitor}
st.navigation([cockpit, monitor]).run()
