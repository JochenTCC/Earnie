"""Numbers in the viewer's browser language, on top of ``tared.i18n.numbers``."""
from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st
from tared.i18n import numbers

UI_LANGUAGE = "de"


def _request_accept_language() -> str | None:
    try:
        headers = getattr(st.context, "headers", None)
    except Exception:
        return None
    if headers is None or not hasattr(headers, "get"):
        return None
    value = headers.get("Accept-Language") or headers.get("accept-language")
    return str(value) if value else None


def viewer_language() -> str:
    """``en`` or ``de`` for the current viewer; ``de`` when the browser names neither."""
    return numbers.language_from_accept_language(_request_accept_language()) or UI_LANGUAGE


def decimal_separator() -> str:
    return numbers.decimal_separator(viewer_language())


def format_decimal(value: float, digits: int = 2, *, signed: bool = False) -> str:
    """``value`` with ``digits`` decimals and the viewer's separator; ``signed`` adds ``+``."""
    return numbers.format_fixed(value, digits, viewer_language(), signed=signed)


def format_general(value: float) -> str:
    """``value`` as ``:g`` writes it (no trailing zeros), with the viewer's separator."""
    return numbers.format_general(value, viewer_language())


def format_euro(euro: float, digits: int = 2, *, signed: bool = False) -> str:
    return f"{format_decimal(euro, digits, signed=signed)} €"


def format_cent_kwh(cent: float, digits: int = 2, *, signed: bool = False) -> str:
    return f"{format_decimal(cent, digits, signed=signed)} Cent/kWh"


def plotly_separators() -> str:
    """Plotly ``layout.separators`` for the viewer."""
    return numbers.plotly_separators(viewer_language())


def localized_figure(fig: go.Figure) -> go.Figure:
    """``fig`` with the viewer's separators, for hovers, axes and text templates."""
    fig.update_layout(separators=plotly_separators())
    return fig
