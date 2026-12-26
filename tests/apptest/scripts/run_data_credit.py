"""One page as ``build_navigation`` registers it; the page's ``url_path`` comes from the session state."""
import streamlit as st

from tests.apptest.credit_pages import page_spec
from ui.navigation import _NAV_PAGES_SESSION_KEY, with_data_credit

url_path = st.session_state["credit_page"]
# The Cockpit links to the Monitor through the navigation map.
monitor = st.Page(lambda: None, title="Monitor", url_path="monitor-stub")
page = st.Page(with_data_credit(page_spec(url_path)), title="Seite", url_path="page", default=True)
st.session_state[_NAV_PAGES_SESSION_KEY] = {"monitor": monitor}
st.navigation([page, monitor]).run()
