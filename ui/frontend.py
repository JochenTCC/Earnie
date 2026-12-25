"""The one place chart and page modules take ``st``, ``go`` and ``make_subplots`` from.

Streamlit process: the real packages. Web UI in the daemon (``ui/web``, POC): neither
Streamlit nor Plotly may be loaded there, that is the memory the web UI saves. ``go`` is then
the recorder ``ui/web/figure.py`` and ``st`` the request view ``ui/web/request.py``, which
raises on every call that would render.

``select_web()`` has to run before the first module that imports from here; a later call
raises, because those modules already hold the real packages.
"""
from __future__ import annotations

_web = False
_handed_out: set[str] = set()


def select_web() -> None:
    """Use the web replacements in this process (daemon with ``EARNIE_WEB_UI_PORT``)."""
    global _web
    if _web:
        return
    if _handed_out:
        raise RuntimeError(f"ui.frontend already handed out {sorted(_handed_out)}: select_web() came too late.")
    _web = True


def _web_object(name: str):
    if name == "st":
        from ui.web.request import streamlit_view

        return streamlit_view
    from ui.web import figure

    return figure if name == "go" else figure.make_subplots


def _package_object(name: str):
    if name == "st":
        import streamlit

        return streamlit
    if name == "go":
        import plotly.graph_objects

        return plotly.graph_objects
    from plotly.subplots import make_subplots

    return make_subplots


def __getattr__(name: str):
    if name not in ("st", "go", "make_subplots"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    _handed_out.add(name)
    return _web_object(name) if _web else _package_object(name)
