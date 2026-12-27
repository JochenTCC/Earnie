"""Send section of the support package for the AppTest."""
import streamlit as st

from ui.support_upload import render_send_support_package

render_send_support_package(st.session_state["zip_path"])
