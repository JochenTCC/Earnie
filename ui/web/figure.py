"""Plotly figures without the Plotly package: records what the chart modules build as Plotly.js JSON.

Implements the part of ``plotly.graph_objects`` the shared chart modules use (Scatter, Bar,
Sankey, layout and axis updates, lines, bands, annotations, one-column subplots).
``tests/test_web_ui_figure_parity.py`` builds the same charts with both and compares the JSON.
A trace type or a call that is not covered raises.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime
from typing import Any, Iterable

# Layout objects whose ``title`` may be given as text; Plotly.js 3 only reads ``title.text``.
_TITLE_KEY = "title"
# Attributes that contain an underscore themselves (never split into nested objects).
_WHOLE_KEYS = frozenset({"error_x", "error_y"})


class Node(dict):
    """A JSON object with attribute access; an attribute that is not set reads as ``None``."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return self.get(name)


def _node(value: Any) -> Any:
    if isinstance(value, dict):
        return Node({key: _node(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)) and any(isinstance(item, dict) for item in value):
        return [_node(item) for item in value]
    return value


def _child(target: Node, key: str) -> Node:
    child = target.get(key)
    return child if isinstance(child, Node) else Node()


def _merge(target: Node, updates: dict[str, Any]) -> Node:
    """Plotly's update: ``a_b=1`` means ``a={"b": 1}``, objects merge, ``None`` removes."""
    for key, value in updates.items():
        if "_" in key and key not in _WHOLE_KEYS:
            head, rest = key.split("_", 1)
            target[head] = _merge(_child(target, head), {rest: value})
        elif value is None:
            target.pop(key, None)
        elif key == _TITLE_KEY and isinstance(value, str):
            target[key] = Node(text=value)
        elif isinstance(value, dict):
            target[key] = _merge(_child(target, key), value)
        else:
            target[key] = _node(value)
    return target


def _trace(kind: str, attributes: dict[str, Any]) -> Node:
    return _merge(Node(type=kind), attributes)


def Scatter(**attributes: Any) -> Node:  # noqa: N802 - name of the Plotly class
    return _trace("scatter", attributes)


def Bar(**attributes: Any) -> Node:  # noqa: N802
    return _trace("bar", attributes)


def Sankey(**attributes: Any) -> Node:  # noqa: N802
    return _trace("sankey", attributes)


def _axis_id(letter: str, row: int) -> str:
    return letter if row == 1 else f"{letter}{row}"


def _layout_key(letter: str, row: int) -> str:
    return f"{letter}axis" if row == 1 else f"{letter}axis{row}"


class Figure:
    """One plot, or ``rows`` plots below each other (``make_subplots``)."""

    def __init__(self, data: Iterable[Node] | None = None) -> None:
        self.data: list[Node] = list(data or [])
        self.layout = Node()
        self.rows = 1
        self._is_grid = False

    # --- traces ---------------------------------------------------------------------------

    def add_trace(self, trace: Node, row: int | None = None, col: int | None = None) -> "Figure":
        self._check_cell(row, col)
        if row is not None:
            trace["xaxis"], trace["yaxis"] = _axis_id("x", row), _axis_id("y", row)
        self.data.append(trace)
        return self

    def add_scatter(self, *, row: int | None = None, col: int | None = None, **attributes: Any) -> "Figure":
        return self.add_trace(Scatter(**attributes), row=row, col=col)

    def add_bar(self, *, row: int | None = None, col: int | None = None, **attributes: Any) -> "Figure":
        return self.add_trace(Bar(**attributes), row=row, col=col)

    # --- layout ---------------------------------------------------------------------------

    def update_layout(self, **updates: Any) -> "Figure":
        _merge(self.layout, updates)
        return self

    def _update_axes(self, letter: str, row: int | None, col: int | None, updates: dict[str, Any]) -> "Figure":
        self._check_cell(row, col)
        for number in range(1, self.rows + 1) if row is None else (row,):
            key = _layout_key(letter, number)
            self.layout[key] = _merge(self.layout.get(key) or Node(), updates)
        return self

    def update_xaxes(self, *, row: int | None = None, col: int | None = None, **updates: Any) -> "Figure":
        return self._update_axes("x", row, col, updates)

    def update_yaxes(self, *, row: int | None = None, col: int | None = None, **updates: Any) -> "Figure":
        return self._update_axes("y", row, col, updates)

    def add_annotation(self, *, row: int | None = None, col: int | None = None, **attributes: Any) -> "Figure":
        self._check_cell(row, col)
        annotation = _merge(Node(), attributes)
        if row is not None:
            annotation["xref"], annotation["yref"] = _axis_id("x", row), _axis_id("y", row)
        self.layout.setdefault("annotations", []).append(annotation)
        return self

    # --- lines and bands across a plot ------------------------------------------------------

    def _span_rows(self, row: int | None) -> list[int]:
        """Plots a line or band goes into: the given one, else every plot that has a trace."""
        if row is not None:
            return [row]
        if not self._is_grid:
            return [1]
        used = {trace.get("yaxis") or "y" for trace in self.data}
        return [number for number in range(1, self.rows + 1) if _axis_id("y", number) in used]

    def _add_shape(self, shape: Node, letter: str, row: int) -> None:
        """``letter``: the axis the position is on; the shape spans the other one."""
        other = "y" if letter == "x" else "x"
        shape = Node(shape)
        shape[f"{letter}ref"] = _axis_id(letter, row)
        shape[f"{other}ref"] = f"{_axis_id(other, row)} domain"
        shape[f"{other}0"], shape[f"{other}1"] = 0, 1
        self.layout.setdefault("shapes", []).append(shape)

    def add_vline(
        self, x: Any, *, row: int | None = None, col: int | None = None,
        annotation_text: str | None = None, annotation_position: str | None = None, **style: Any,
    ) -> "Figure":
        self._check_cell(row, col)
        if annotation_text is not None and annotation_position != "top":
            raise NotImplementedError(f"add_vline annotation_position={annotation_position!r}")
        for number in self._span_rows(row):
            self._add_shape(_merge(Node(type="line", x0=x, x1=x), style), "x", number)
            if annotation_text is not None:
                self.layout.setdefault("annotations", []).append(Node(
                    text=annotation_text, x=x, y=1, showarrow=False, xanchor="center", yanchor="bottom",
                    xref=_axis_id("x", number), yref=f"{_axis_id('y', number)} domain",
                ))
        return self

    def add_hline(self, y: Any, *, row: int | None = None, col: int | None = None, **style: Any) -> "Figure":
        self._check_cell(row, col)
        for number in self._span_rows(row):
            self._add_shape(_merge(Node(type="line", y0=y, y1=y), style), "y", number)
        return self

    def add_vrect(self, x0: Any, x1: Any, **style: Any) -> "Figure":
        for number in self._span_rows(None):
            self._add_shape(_merge(Node(type="rect", x0=x0, x1=x1), style), "x", number)
        return self

    def _check_cell(self, row: int | None, col: int | None) -> None:
        if row is None and col is None:
            return
        if not self._is_grid or col != 1 or row not in range(1, self.rows + 1):
            raise ValueError(f"No plot at row={row}, col={col}.")

    # --- JSON -----------------------------------------------------------------------------

    def to_plotly_json(self) -> dict[str, Any]:
        return {"data": plain(self.data), "layout": plain(self.layout)}

    def to_json(self) -> str:
        return json.dumps(self.to_plotly_json())


def make_subplots(
    *, rows: int, cols: int, shared_xaxes: bool, row_heights: list[float], vertical_spacing: float
) -> Figure:
    if cols != 1 or not shared_xaxes or len(row_heights) != rows:
        raise NotImplementedError("Only one column with shared x axes and one height per row.")
    figure = Figure()
    figure.rows, figure._is_grid = rows, True
    usable = (1 - vertical_spacing * (rows - 1)) / sum(row_heights)
    top = 1.0
    for number, height in enumerate(row_heights, start=1):
        bottom = top - height * usable
        x_axis = Node(anchor=_axis_id("y", number), domain=[0.0, 1.0])
        if number < rows:
            x_axis.update(matches=_axis_id("x", rows), showticklabels=False)
        figure.layout[_layout_key("x", number)] = x_axis
        figure.layout[_layout_key("y", number)] = Node(
            anchor=_axis_id("x", number), domain=[max(0.0, bottom), min(1.0, top)]
        )
        top = bottom - vertical_spacing
    return figure


def plain(value: Any) -> Any:
    """JSON types only: numpy and pandas values resolved, NaN / NaT / infinity as ``None``."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (datetime, date)):
        return None if value != value else value.isoformat()
    if hasattr(value, "tolist"):  # numpy array or scalar, pandas Series / Index
        return plain(value.tolist())
    if value != value:  # pandas NA types
        return None
    raise TypeError(f"Not a JSON value for a chart: {type(value).__name__}")
