"""Streamlit component that shows the hexagon field „Energie gerade“ (``ui/cockpit_hexfield.py``).

``st.html`` and ``st.markdown`` strip SVG elements, so the picture needs a component. It gets
finished markup in which every name is escaped; an unchanged picture is left alone, so its
animation runs on when the page reruns.
"""
from __future__ import annotations

import streamlit as st

_JS = """
export default function (component) {
  const { data, parentElement } = component;
  const field = parentElement.querySelector('.chx-field');
  if (field.__markup === data.markup) return;
  field.__markup = data.markup;
  field.innerHTML = data.markup;
}
"""

_hexfield = st.components.v2.component("earnie_hexfield", html='<div class="chx-field"></div>', js=_JS)


def hexfield(markup: str, *, key: str) -> None:
    _hexfield(key=key, data={"markup": markup})
