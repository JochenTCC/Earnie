"""SE page with a fake run of this session in progress; configured by session key ``_fake_run_cfg``."""
import streamlit as st

from ui.pages import page_backtesting
from ui import backtesting_run as br


class _FakeRun:
    def __init__(self, cancel_requested: bool) -> None:
        self.cancel_requested = cancel_requested
        self.progress_file = None

    def running(self) -> bool:
        return False


cfg = st.session_state.setdefault("_fake_run_cfg", {"exit_code": 130, "cancel_requested": True})
if "_fake_run_seeded" not in st.session_state:
    st.session_state["_fake_run_seeded"] = True
    st.session_state[br._ACTIVE_RUN_KEY] = {
        "run": _FakeRun(cfg["cancel_requested"]),
        "ctx": {"workers": 1, "preferred_progress_ids": [], "labels_for_order": {}, "eta_tracker": None},
        "status_label": "Szenario-Explorer läuft…",
        "calendar_month": None,
    }
if cfg.get("running"):
    br.poll_backtesting_progress = lambda run, on_progress=None: st.stop()
else:
    br.poll_backtesting_progress = lambda run, on_progress=None: None
br.finish_backtesting_run = lambda run: (cfg["exit_code"], "Traceback: boom")

page_backtesting.render()
