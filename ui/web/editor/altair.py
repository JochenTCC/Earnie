"""The part of Altair the tariff editor (Earnie-TarEd) uses, drawn with Plotly like every other chart.

``worker`` puts this module in place of ``altair``: line charts with one line per category. Altair
itself would add its package to the memory of the process and Vega to the browser.
``tests/test_web_editor_tables.py`` compares the lines with those of the real package.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pandas as pd

from ui.web.figure import Figure, Scatter

_TYPES = ("Q", "N")
_NOT_GIVEN: Any = object()
_SCHEMES = {
    "tableau10": (
        "#4c78a8", "#f58518", "#e45756", "#72b7b2", "#54a24b", "#eeca3b", "#b279a2", "#ff9da6", "#9d755d", "#bab0ac",
    ),
}
_SHAPES = {None: "linear", "step-after": "hv"}


class Scale:
    def __init__(self, *, domain: list[float] | None = None, scheme: str | None = None) -> None:
        if scheme is not None and scheme not in _SCHEMES:
            raise NotImplementedError(f"altair.Scale: scheme={scheme!r}")
        self.domain, self.scheme = domain, scheme


class _Channel:
    def __init__(
        self, shorthand: str, *, title: str | None = _NOT_GIVEN, scale: Scale | None = None,
        sort: list[str] | None = None,
    ) -> None:
        self.field, _colon, kind = shorthand.partition(":")
        if kind not in _TYPES:
            raise NotImplementedError(f"altair: {shorthand!r}, expected one of the types {_TYPES}")
        self.title = self.field if title is _NOT_GIVEN else title
        self.scale, self.sort = scale or Scale(), sort


class X(_Channel):
    pass


class Y(_Channel):
    pass


class Color(_Channel):
    pass


class Chart:
    def __init__(self, data: pd.DataFrame) -> None:
        self._data = data
        self._shape: str | None = None
        self._channels: tuple[X, Y, Color] | None = None

    def mark_line(self, *, interpolate: str | None = None) -> "Chart":
        if interpolate not in _SHAPES:
            raise NotImplementedError(f"altair.mark_line: interpolate={interpolate!r}")
        self._shape = _SHAPES[interpolate]
        return self

    def encode(self, *, x: X, y: Y, color: Color, tooltip: Iterable[str]) -> "Chart":
        if set(tooltip) != {x.field, y.field, color.field}:
            raise NotImplementedError(f"altair.encode: tooltip={list(tooltip)}")  # Plotly shows these three
        self._channels = (x, y, color)
        return self

    def figure(self) -> Figure:
        from ui.number_format import plotly_separators  # takes `st`: only after the worker has put it in place

        if self._shape is None or self._channels is None:
            raise NotImplementedError("altair: a chart without mark_line() and encode()")
        x, y, color = self._channels
        found = list(dict.fromkeys(self._data[color.field]))
        unknown = [name for name in found if color.sort is not None and name not in color.sort]
        if unknown:
            raise ValueError(f"altair: {unknown} missing in sort")
        names = color.sort if color.sort is not None else sorted(found)
        colors = _SCHEMES[color.scale.scheme or "tableau10"]
        figure = Figure()
        for number, name in enumerate(names):
            points = self._data[self._data[color.field] == name].sort_values(x.field, kind="stable")
            if points.empty:
                continue
            figure.add_trace(Scatter(
                x=points[x.field].tolist(), y=points[y.field].tolist(), name=str(name), mode="lines",
                line={"shape": self._shape, "color": colors[number % len(colors)], "width": 2},
            ))
        figure.update_layout(
            height=340, margin={"l": 10, "r": 10, "t": 10, "b": 10}, hovermode="x unified", separators=plotly_separators(),
            showlegend=True, legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
        )
        figure.update_xaxes(title=x.title, range=x.scale.domain)
        figure.update_yaxes(title=y.title, range=y.scale.domain)
        return figure
