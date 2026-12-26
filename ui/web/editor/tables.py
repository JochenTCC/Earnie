"""Tables of the editor pages: ``st.dataframe``, ``st.data_editor`` and ``st.column_config``.

The browser gets columns with their formats and plain rows (``table`` and ``grid`` in
``static/editor.js``). As in ``runtime``, what is not covered raises.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pandas as pd

from ui.web.editor.state import Widget


@dataclass(frozen=True)
class Column:
    """One entry of ``column_config``."""

    kind: str
    label: str | None = None
    help: str | None = None
    format: str | None = None
    step: float | None = None
    low: float | None = None
    high: float | None = None
    small: bool = False


def _number_column(
    label: str | None = None, *, width: Any = None, help: str | None = None, format: str | None = None,
    min_value: float | None = None, max_value: float | None = None, step: float | None = None,
) -> Column:
    del width
    return Column("number", label, help, format, step, min_value, max_value)


def _text_column(label: str | None = None, *, width: Any = None, help: str | None = None) -> Column:
    return Column("text", label, help, small=width == "small")


def _date_column(
    label: str | None = None, *, width: Any = None, help: str | None = None, format: str | None = None,
) -> Column:
    del width
    if format not in (None, "localized"):
        raise NotImplementedError(f"st.column_config.DateColumn: format={format!r}")
    return Column("date", label, help)


column_config = SimpleNamespace(NumberColumn=_number_column, TextColumn=_text_column, DateColumn=_date_column)


class _Attributes(dict):
    """The selection as Streamlit returns it: ``event.selection.rows`` and ``event["selection"]``."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _selection(rows: Iterable[int]) -> _Attributes:
    return _Attributes(selection=_Attributes(rows=list(rows), columns=[]))


def _kind(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "text"
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    return "date" if pd.api.types.is_datetime64_any_dtype(series) else "text"


def _column(name: str, series: pd.Series, config: Mapping[str, Any]) -> dict[str, Any]:
    given = config.get(name, name)
    if isinstance(given, str):
        given = Column(_kind(series), given)
    if not isinstance(given, Column):
        raise NotImplementedError(f"st.column_config: {given!r} for column {name}")
    whole = pd.api.types.is_integer_dtype(series) or given.format == "%d"
    described = {
        "id": name, "label": given.label or name, "kind": given.kind, "help": given.help, "format": given.format,
        "step": given.step, "min": given.low, "max": given.high, "whole": whole or None,
        "small": given.small or None,
    }
    return {key: value for key, value in described.items() if value is not None}


def _rows(frame: pd.DataFrame) -> list[list[Any]]:
    return [
        [None if value is None or value is pd.NaT or value != value else value for value in row]
        for row in frame.itertuples(index=False, name=None)
    ]


def _frame(call: str, data: Any, hide_index: bool | None) -> pd.DataFrame:
    if not hide_index:
        raise NotImplementedError(f"st.{call}: a visible index")
    if isinstance(data, pd.DataFrame):
        return data
    if isinstance(data, list):
        return pd.DataFrame(data)
    raise NotImplementedError(f"st.{call}: data of type {type(data).__name__}")


def _described(frame: pd.DataFrame, order: Iterable[str] | None, config: Mapping[str, Any] | None) -> list[dict]:
    names = [name for name in (frame.columns if order is None else order) if name in frame.columns]
    return [_column(name, frame[name], config or {}) for name in names]


def _read_cell(column: dict[str, Any], raw: Any) -> Any:
    label = column["label"]
    if raw is None:
        return None
    if column["kind"] == "text":
        if not isinstance(raw, str):
            raise ValueError(f"{label}: Text erwartet.")
        return raw
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{label}: Zahl erwartet.")
    if column.get("whole"):
        if raw != int(raw):
            raise ValueError(f"{label}: ganze Zahl erwartet.")
        return int(raw)
    return float(raw)


def _edited(frame: pd.DataFrame, rows: list[list[Any]]) -> pd.DataFrame:
    """The rows of the browser with the types of the given table; a column with a gap cannot be whole."""
    edited = pd.DataFrame(rows, columns=frame.columns, dtype=object)
    for name, dtype in frame.dtypes.items():
        gaps = bool(edited[name].isna().any())
        edited[name] = edited[name].astype("float64" if gaps and pd.api.types.is_integer_dtype(dtype) else dtype)
    return edited


class Tables:
    """Part of ``runtime.Elements``."""

    def dataframe(
        self, data: Any = None, *, width: Any = "stretch", hide_index: bool | None = None,
        column_order: Iterable[str] | None = None, column_config: Mapping[str, Any] | None = None, key: Any = None,
        on_select: str = "ignore", selection_mode: str = "multi-row", selection_default: Any = None,
        placeholder: str | None = None,
    ) -> _Attributes | None:
        """A table to read. With ``on_select="rerun"`` its rows can be ticked, and the ticks are returned."""
        del width
        if on_select not in ("ignore", "rerun") or selection_mode != "multi-row":
            raise NotImplementedError(f"st.dataframe: on_select={on_select!r}, selection_mode={selection_mode!r}")
        frame = _frame("dataframe", data, hide_index)
        columns = _described(frame, column_order, column_config)
        rows = _rows(frame[[column["id"] for column in columns]])
        node = {"t": "table", "columns": columns, "rows": rows, "gap": placeholder or None}
        if on_select == "ignore":
            self._children().append({**node, "id": self._identity("table", key, [columns])})
            return None
        count = len(rows)

        def read(raw: Any) -> _Attributes:
            if not isinstance(raw, list) or any(type(row) is not int for row in raw):
                raise ValueError("Tabelle: ungültige Auswahl.")
            return _selection(sorted({row for row in raw if 0 <= row < count}))

        start = _selection((selection_default or {}).get("selection", {}).get("rows", []))
        wid, current = self._widget("table", key, [columns, rows], start, Widget(read=read))
        ticked = [row for row in current["selection"]["rows"] if row < count]
        self._children().append({**node, "id": wid, "value": ticked, "selectable": True})
        return _selection(ticked)

    def data_editor(
        self, data: pd.DataFrame, *, width: Any = "stretch", hide_index: bool | None = None,
        column_config: Mapping[str, Any] | None = None, num_rows: str = "fixed", key: Any = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None,
    ) -> pd.DataFrame:
        """A table to edit. The value of the widget is all its rows, ``None`` until something was changed."""
        del width
        if num_rows != "dynamic":
            raise NotImplementedError(f"st.data_editor: num_rows={num_rows!r}")
        frame = _frame("data_editor", data, hide_index)
        columns = _described(frame, None, column_config)
        if any(column["kind"] == "date" for column in columns):
            raise NotImplementedError("st.data_editor: a date column")

        def read(raw: Any) -> list[list[Any]]:
            if not isinstance(raw, list) or any(not isinstance(row, list) or len(row) != len(columns) for row in raw):
                raise ValueError("Tabelle: ungültige Eingabe.")
            return [[_read_cell(column, cell) for column, cell in zip(columns, row, strict=True)] for row in raw]

        widget = Widget(read=read, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, rows = self._widget("grid", key, [columns, _rows(frame)], None, widget)
        self._children().append({
            "t": "grid", "id": wid, "columns": columns, "value": _rows(frame) if rows is None else rows,
        })
        return frame if rows is None else _edited(frame, rows)
