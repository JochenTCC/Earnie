"""Compact label|input rows for Streamlit form editors."""
from __future__ import annotations

from typing import Any, Sequence

import streamlit as st

DEFAULT_RATIOS: tuple[float, float] = (2.0, 3.0)
WIDE_LABEL_RATIOS: tuple[float, float] = (3.0, 5.0)


def form_row(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
) -> Any:
    """Side-by-side label|input row; returns the input column."""
    col_label, col_input = st.columns(list(ratios), vertical_alignment="center")
    col_label.markdown(label)
    return col_input


def _with_collapsed_label(kwargs: dict[str, Any]) -> dict[str, Any]:
    out = dict(kwargs)
    out["label_visibility"] = "collapsed"
    return out


def labeled_text_input(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
    **kwargs: Any,
) -> Any:
    col = form_row(label, ratios=ratios)
    return col.text_input(label, **_with_collapsed_label(kwargs))


def _float_number_input_needs_format(kwargs: dict[str, Any]) -> bool:
    if "format" in kwargs:
        return False
    for key in ("value", "step", "min_value", "max_value"):
        if isinstance(kwargs.get(key), float):
            return True
    return False


def labeled_number_input(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
    **kwargs: Any,
) -> Any:
    col = form_row(label, ratios=ratios)
    opts = _with_collapsed_label(kwargs)
    if _float_number_input_needs_format(opts):
        opts["format"] = "%.3f"
    return col.number_input(label, **opts)


def labeled_selectbox(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
    **kwargs: Any,
) -> Any:
    col = form_row(label, ratios=ratios)
    return col.selectbox(label, **_with_collapsed_label(kwargs))


def format_full_hour(hour: int) -> str:
    """``7`` → ``07:00``."""
    return f"{int(hour):02d}:00"


def hour_select(
    label: str, *, key: str, value: int | None, required: bool = False, container: Any = st, **kwargs: Any
) -> int | None:
    """Hour 0–23 from a HH:MM select, ``None`` if empty; ``required`` without ``value`` raises."""
    if required and value is None:
        raise ValueError(f"{label}: Uhrzeit fehlt.")
    if key not in st.session_state:
        st.session_state[key] = None if value is None else int(value)
    return container.selectbox(
        label,
        options=list(range(24)),
        index=0 if required else None,
        format_func=format_full_hour,
        placeholder="HH:MM",
        key=key,
        **kwargs,
    )


def labeled_hour_select(
    label: str, *, ratios: Sequence[float] = DEFAULT_RATIOS, **kwargs: Any
) -> int | None:
    col = form_row(label, ratios=ratios)
    return hour_select(label, container=col, **_with_collapsed_label(kwargs))


def labeled_multiselect(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
    **kwargs: Any,
) -> Any:
    col = form_row(label, ratios=ratios)
    return col.multiselect(label, **_with_collapsed_label(kwargs))


def labeled_checkbox(
    label: str,
    *,
    ratios: Sequence[float] = DEFAULT_RATIOS,
    **kwargs: Any,
) -> Any:
    """Checkbox with visible label; ``ratios`` is ignored."""
    del ratios
    return st.checkbox(label, **kwargs)


def form_group_label(title: str, *, status: str = "", required: bool = False) -> str:
    """Title of a :func:`form_group`: bold name, „Pflicht“ marker, status after a dash."""
    label = f"**{title}**"
    if required:
        label += " · Pflicht"
    if status:
        label += f" — {status}"
    return label


def form_group(
    title: str,
    *,
    key: str,
    expanded: bool = False,
    status: str = "",
    required: bool = False,
) -> Any:
    """Expander for one group of a long form; its widgets keep their values while collapsed."""
    return st.expander(
        form_group_label(title, status=status, required=required),
        expanded=expanded,
        key=key,
    )
