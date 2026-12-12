import streamlit as st

from ui.navigation import _NAV_PAGES_SESSION_KEY
from ui.pages import page_home_day

def _day() -> None:
    page_home_day.render()


# page_home_day links to the Cockpit through the navigation map, so the script registers both.
cockpit = st.Page(lambda: st.write("cockpit"), title="Cockpit", url_path="cockpit")
day = st.Page(_day, title="Mein Tag", url_path="mein-tag", default=True)
st.session_state[_NAV_PAGES_SESSION_KEY] = {"cockpit": cockpit, "mein-tag": day}
st.navigation([day, cockpit]).run()
