"""The part of Streamlit the editor pages use, recorded as a tree for the browser.

``worker`` puts the module built here in place of ``streamlit``. Every call adds a node (a plain
``dict``) that ``static/editor.js`` draws. Names and parameters are Streamlit's; a call or a
parameter that is not covered raises, so that a page never loses something silently.
"""
from __future__ import annotations

import functools
import hashlib
import io
import logging
import pickle
import traceback
from collections import OrderedDict
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from numbers import Integral, Real
from types import ModuleType, SimpleNamespace
from typing import Any

from ui.web.editor import altair
from ui.web.editor.state import SessionState, Widget, widget_id
from ui.web.editor.tables import Tables, column_config
from ui.web.figure import plain

logger = logging.getLogger(__name__)

MAX_RERUNS = 25
_LABELS = ("visible", "hidden", "collapsed")
_BUTTON_TYPES = ("primary", "secondary", "tertiary")


class RerunRequest(BaseException):
    """``st.rerun()``; no ``Exception``, so that no page catches it by accident."""


class StopRequest(BaseException):
    """``st.stop()``."""


class SwitchRequest(BaseException):
    """``st.switch_page()``."""

    def __init__(self, page: str) -> None:
        super().__init__(page)
        self.page = page


class UploadedFile(io.BytesIO):
    def __init__(self, name: str, data: bytes) -> None:
        super().__init__(data)
        self.name = name
        self.size = len(data)
        self.type = "application/octet-stream"
        self.file_id = hashlib.sha256(name.encode("utf-8") + b"\0" + data).hexdigest()

    def __deepcopy__(self, _memo: dict) -> "UploadedFile":
        return self  # the widget value is copied on every run, the file is not

    def __eq__(self, other: object) -> bool:
        return isinstance(other, UploadedFile) and other.file_id == self.file_id

    __hash__ = object.__hash__


@dataclass
class Session:
    """One browser window."""

    state: SessionState = field(default_factory=SessionState)
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, str] = field(default_factory=dict)
    files: OrderedDict[str, UploadedFile] = field(default_factory=OrderedDict)
    go: str | None = None  # the page the browser opens next


class _Run:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.root: list[dict[str, Any]] = []
        self.stack: list[list[dict[str, Any]]] = [self.root]


_run: _Run | None = None


def _active() -> _Run:
    if _run is None:
        raise RuntimeError("No editor page is running.")
    return _run


def _refuse(call: str, **given: Any) -> None:
    """Parameters that would change the behaviour and are not covered."""
    unknown = sorted(name for name, value in given.items() if value is not None)
    if unknown:
        raise NotImplementedError(f"st.{call}: {', '.join(unknown)} is not covered by the web UI.")


def _text(value: Any) -> str:
    return str(value)


def _one_of(value: str, allowed: tuple[str, ...], name: str) -> str:
    if value not in allowed:
        raise ValueError(f"{name}={value!r}: expected one of {allowed}")
    return value


def _identity(kind: str, key: Any, parts: Iterable[Any]) -> str:
    """With a key the key alone; else the parameters, as in Streamlit."""
    if key is not None:
        return widget_id(kind, f"key:{key}")
    digest = hashlib.sha256(repr(list(parts)).encode("utf-8")).hexdigest()[:20]
    return widget_id(kind, digest)


def _starts_empty(key: Any) -> bool:
    return key is not None and _active().session.state.is_empty(str(key))


def _start_number(key: Any, value: Any, low: Real | None, whole: bool) -> Real | None:
    if _starts_empty(key):
        return None
    if value != "min":
        return value
    if low is not None:
        return low
    return 0 if whole else 0.0


def _option_at(label: str, choices: list[Any], index: int | None) -> Any:
    if index is None or not choices:
        return None
    if not 0 <= index < len(choices):
        raise ValueError(f"{label}: index {index} is outside the {len(choices)} options")
    return choices[index]


def _is_whole(label: str, given: list[Any]) -> bool:
    """Streamlit's rule for ``number_input``: all int or all float; nothing given means float."""
    numbers = [item for item in given if item is not None and not isinstance(item, str)]
    whole = [isinstance(item, Integral) for item in numbers]
    if any(whole) and not all(whole):
        raise TypeError(f"{label}: int and float mixed: {given}")
    return any(whole)


@dataclass(frozen=True)
class _Limits:
    label: str
    low: Real | None
    high: Real | None
    whole: bool

    def exclude(self, number: Real | None) -> bool:
        if number is None:
            return False
        return (self.low is not None and number < self.low) or (self.high is not None and number > self.high)

    def read(self, raw: Any, default: Real | None) -> Real | None:
        """Input of the browser; outside the limits it counts as the default."""
        if raw is None:
            return default
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"{self.label}: Zahl erwartet.")
        number = int(raw) if self.whole else float(raw)
        return default if self.exclude(number) else number


class Elements(Tables):
    """The calls that ``st`` and every container share."""

    _identity = staticmethod(_identity)

    def _children(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _add(self, element: str, /, **attributes: Any) -> dict[str, Any]:
        node = {"t": element, **{name: value for name, value in attributes.items() if value is not None}}
        self._children().append(node)
        return node

    def _container(self, element: str, /, **attributes: Any) -> "Container":
        node = self._add(element, **attributes)
        node["c"] = []
        return Container(node)

    # --- texts ------------------------------------------------------------------------------

    def markdown(self, body: Any, *, help: str | None = None) -> None:
        self._add("markdown", text=_text(body), help=help)

    def write(self, body: Any) -> None:
        if not isinstance(body, str):
            raise NotImplementedError(f"st.write: {type(body).__name__}")
        self.markdown(body)

    def caption(self, body: Any, *, help: str | None = None) -> None:
        self._add("caption", text=_text(body), help=help)

    def title(self, body: Any) -> None:
        self._add("title", text=_text(body))

    def header(self, body: Any) -> None:
        self._add("header", text=_text(body))

    def subheader(self, body: Any) -> None:
        self._add("subheader", text=_text(body))

    def code(self, body: Any, language: str | None = "python") -> None:
        del language  # no highlighting
        self._add("code", text=_text(body))

    def divider(self) -> None:
        self._add("divider")

    def _notice(self, kind: str, body: Any) -> None:
        self._add("notice", kind=kind, text=_text(body))

    def info(self, body: Any) -> None:
        self._notice("info", body)

    def success(self, body: Any) -> None:
        self._notice("success", body)

    def warning(self, body: Any) -> None:
        self._notice("warning", body)

    def error(self, body: Any) -> None:
        self._notice("error", body)

    def metric(self, label: str, value: Any, delta: Any = None, *, help: str | None = None) -> None:
        self._add(
            "metric", label=_text(label), value="—" if value is None else _text(value),
            delta=None if delta is None else _text(delta), help=help,
        )

    def link_button(
        self, label: str, url: str, *, help: str | None = None, icon: str | None = None,
        type: str = "secondary", key: Any = None, width: Any = None,
    ) -> None:
        del key, width
        self._add("link", label=_text(label), url=url, help=help, icon=icon, look=_one_of(type, _BUTTON_TYPES, "type"))

    def plotly_chart(self, figure: Any, *, width: Any = None, key: Any = None) -> None:
        del key
        if width not in (None, "stretch"):
            raise NotImplementedError(f"st.plotly_chart: width={width!r}")
        self._add("chart", chart={"data": figure.data, "layout": figure.layout})

    def chart_legend(self, entries: list[tuple[str, str]]) -> None:
        """Not in Streamlit: ``ui/chart_legend_mobile.py`` draws HTML there, which is not accepted here."""
        self._add("legend", entries=[list(entry) for entry in entries])

    def altair_chart(self, chart: Any, *, width: Any = None) -> None:
        from ui.number_format import localized_figure  # takes `st`: only after the worker has put it in place

        if not isinstance(chart, altair.Chart):
            raise NotImplementedError(f"st.altair_chart: {type(chart).__name__}")
        self.plotly_chart(localized_figure(chart.figure()), width=width)

    # --- containers -------------------------------------------------------------------------

    def tabs(self, tabs: Iterable[str]) -> list["Container"]:
        """All tabs are drawn; the browser shows one of them."""
        row = self._container("tabs")
        return [row._container("tab", label=_text(label)) for label in tabs]

    def container(
        self, *, border: bool | None = None, horizontal: bool = False, vertical_alignment: str = "top",
        horizontal_alignment: str = "left", gap: str | None = "small", key: Any = None,
    ) -> "Container":
        del gap, key
        return self._container(
            "box", border=border or None, horizontal=horizontal or None,
            align=vertical_alignment if horizontal else None,
            justify=horizontal_alignment if horizontal and horizontal_alignment != "left" else None,
        )

    def columns(
        self, spec: int | Iterable[float], *, gap: str | None = "small", vertical_alignment: str = "top",
    ) -> list["Container"]:
        del gap
        weights = [1.0] * spec if isinstance(spec, int) else [float(weight) for weight in spec]
        row = self._container("columns", align=vertical_alignment)
        return [row._container("column", weight=weight) for weight in weights]

    def expander(
        self, label: str, expanded: bool = False, *, key: Any = None, icon: str | None = None, on_change: Any = None,
    ) -> "Container":
        """``on_change="rerun"``: open or closed is a widget value, and ``.open`` tells it."""
        if on_change not in (None, "ignore", "rerun"):
            raise NotImplementedError("st.expander: on_change as a function")
        if on_change != "rerun":
            identity = _identity("expander", key, [label])
            return self._container("expander", label=_text(label), icon=icon, open=bool(expanded), id=identity)
        wid, value = self._widget("expander", key, [label], bool(expanded), Widget(read=bool))
        box = self._container("expander", label=_text(label), icon=icon, open=bool(value), id=wid, live=True)
        box.open = bool(value)
        return box

    def popover(
        self, label: str, *, type: str = "secondary", help: str | None = None, icon: str | None = None,
        key: Any = None, width: Any = None,
    ) -> "Container":
        del width
        return self._container(
            "popover", label=_text(label), look=_one_of(type, _BUTTON_TYPES, "type"), help=help, icon=icon,
            id=_identity("popover", key, [label]),
        )

    @contextmanager
    def spinner(self, _text: str = ""):
        """The browser shows that a run takes time; the text is known only after it."""
        yield

    # --- widgets ----------------------------------------------------------------------------

    @staticmethod
    def _widget(kind: str, key: Any, parts: Iterable[Any], default: Any, widget: Widget) -> tuple[str, Any]:
        wid = _identity(kind, key, parts)
        name = None if key is None else str(key)
        return wid, _active().session.state.register(wid, name, widget, default)

    @staticmethod
    def _correct(wid: str, key: Any, value: Any) -> Any:
        _active().session.state.correct(wid, None if key is None else str(key), value)
        return value

    def _field(
        self, kind: str, wid: str, label: str, value: Any, *, help: str | None, disabled: bool,
        label_visibility: str, **attributes: Any,
    ) -> None:
        shown = _one_of(label_visibility, _LABELS, "label_visibility")
        self._children().append({
            "t": kind, "id": wid, "label": _text(label), "value": value,
            **({} if shown == "visible" else {"label_shown": shown}),
            **({"help": help} if help else {}), **({"disabled": True} if disabled else {}),
            **{name: item for name, item in attributes.items() if item is not None},
        })

    def button(
        self, label: str, key: Any = None, help: str | None = None, on_click: Callable | None = None,
        args: tuple | None = None, kwargs: dict | None = None, *, type: str = "secondary",
        icon: str | None = None, disabled: bool = False, width: Any = None,
    ) -> bool:
        widget = Widget(
            read=bool, is_trigger=True, disabled=disabled, on_change=on_click, args=tuple(args or ()), kwargs=kwargs,
        )
        wid, value = self._widget("button", key, [label, help, type, icon], False, widget)
        self._field(
            "button", wid, label, None, help=help, disabled=disabled, label_visibility="visible",
            look=_one_of(type, _BUTTON_TYPES, "type"), icon=icon, wide=width == "stretch" or None,
        )
        return bool(value)

    def _switch(
        self, kind: str, label: str, value: bool, key: Any, help: str | None, on_change: Callable | None,
        args: tuple | None, kwargs: dict | None, disabled: bool, label_visibility: str,
    ) -> bool:
        widget = Widget(read=bool, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget(kind, key, [label, value, help], bool(value), widget)
        self._field(
            kind, wid, label, bool(current), help=help, disabled=disabled, label_visibility=label_visibility,
        )
        return bool(current)

    def checkbox(
        self, label: str, value: bool = False, key: Any = None, help: str | None = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None, *,
        disabled: bool = False, label_visibility: str = "visible",
    ) -> bool:
        return self._switch(
            "checkbox", label, value, key, help, on_change, args, kwargs, disabled, label_visibility
        )

    def toggle(
        self, label: str, value: bool = False, key: Any = None, help: str | None = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None, *,
        disabled: bool = False, label_visibility: str = "visible",
    ) -> bool:
        return self._switch("toggle", label, value, key, help, on_change, args, kwargs, disabled, label_visibility)

    def text_input(
        self, label: str, value: str | None = "", max_chars: int | None = None, key: Any = None,
        type: str = "default", help: str | None = None, on_change: Callable | None = None,
        args: tuple | None = None, kwargs: dict | None = None, *, placeholder: str | None = None,
        disabled: bool = False, label_visibility: str = "visible",
    ) -> str | None:
        if type != "default":
            raise NotImplementedError("st.text_input: a password must not go to the browser")
        if _starts_empty(key):
            value = None

        def read(raw: Any) -> str | None:
            if raw is None:
                return None
            if not isinstance(raw, str) or (max_chars is not None and len(raw) > max_chars):
                raise ValueError(f"{label}: ungültige Eingabe.")
            return raw

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        default = None if value is None else str(value)
        wid, current = self._widget("text", key, [label, value, max_chars, help, placeholder], default, widget)
        self._field(
            "text", wid, label, current, help=help, disabled=disabled, label_visibility=label_visibility,
            placeholder=placeholder, max_chars=max_chars,
        )
        return current

    def text_area(
        self, label: str, value: str = "", *, key: Any = None, help: str | None = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None,
        placeholder: str | None = None, disabled: bool = False, label_visibility: str = "visible",
    ) -> str:
        def read(raw: Any) -> str:
            if not isinstance(raw, str):
                raise ValueError(f"{label}: ungültige Eingabe.")
            return raw

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget("textarea", key, [label, value, help, placeholder], str(value), widget)
        self._field(
            "textarea", wid, label, current, help=help, disabled=disabled, label_visibility=label_visibility,
            placeholder=placeholder,
        )
        return current

    def date_input(
        self, label: str, value: date, min_value: date | None = None, max_value: date | None = None,
        key: Any = None, help: str | None = None, on_change: Callable | None = None, args: tuple | None = None,
        kwargs: dict | None = None, *, disabled: bool = False, label_visibility: str = "visible",
    ) -> date:
        """One day; an empty field counts as the default."""
        return self._moment(
            "date", label, value, _Limits(label, min_value, max_value, False), None, key, help, on_change, args,
            kwargs, disabled, label_visibility,
        )

    def time_input(
        self, label: str, value: time, key: Any = None, help: str | None = None, on_change: Callable | None = None,
        args: tuple | None = None, kwargs: dict | None = None, *, step: int | timedelta = 900,
        disabled: bool = False, label_visibility: str = "visible",
    ) -> time:
        """A time of day; the browser offers only full steps, an empty field counts as the default."""
        seconds = int(step.total_seconds()) if isinstance(step, timedelta) else step
        return self._moment(
            "time", label, value, _Limits(label, None, None, False), seconds, key, help, on_change, args, kwargs,
            disabled, label_visibility,
        )

    def _moment(
        self, kind: str, label: str, value: Any, limits: "_Limits", step: int | None, key: Any, help: str | None,
        on_change: Callable | None, args: tuple | None, kwargs: dict | None, disabled: bool, label_visibility: str,
    ) -> Any:
        """A date or a time: ISO text in the browser."""
        cls = {"date": date, "time": time}[kind]
        if type(value) is not cls:
            raise NotImplementedError(f"st.{kind}_input: value={value!r}")

        def read(raw: Any) -> Any:
            if raw is None:
                return value
            try:
                given = cls.fromisoformat(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{label}: {'Datum' if kind == 'date' else 'Uhrzeit'} erwartet.") from None
            return value if limits.exclude(given) else given

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget(kind, key, [label, value, limits.low, limits.high, step, help], value, widget)
        self._field(
            kind, wid, label, self._iso(current), help=help, disabled=disabled, label_visibility=label_visibility,
            min=self._iso(limits.low), max=self._iso(limits.high), step=step,
        )
        return current

    @staticmethod
    def _iso(moment: date | time | None) -> str | None:
        if moment is None:
            return None
        return moment.strftime("%H:%M") if isinstance(moment, time) else moment.isoformat()

    def number_input(
        self, label: str, min_value: Real | None = None, max_value: Real | None = None, value: Any = "min",
        step: Real | None = None, format: str | None = None, key: Any = None, help: str | None = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None, *,
        placeholder: str | None = None, disabled: bool = False, label_visibility: str = "visible",
    ) -> Real | None:
        given = [min_value, max_value, value, step]
        whole = _is_whole(label, given)
        value = _start_number(key, value, min_value, whole)
        limits = _Limits(label, min_value, max_value, whole)
        if limits.exclude(value):
            raise ValueError(f"{label}: value {value} is outside {min_value} … {max_value}")
        widget = Widget(
            read=lambda raw: limits.read(raw, value), disabled=disabled, on_change=on_change, args=tuple(args or ()),
            kwargs=kwargs,
        )
        parts = [label, *given, format, help, placeholder]
        wid, current = self._widget("number", key, parts, value, widget)
        if limits.exclude(current):
            current = self._correct(wid, key, value)
        self._field(
            "number", wid, label, current, help=help, disabled=disabled, label_visibility=label_visibility,
            min=min_value, max=max_value, step=step if step is not None else (1 if whole else 0.01),
            format=format or ("%d" if whole else "%0.2f"), whole=whole or None, placeholder=placeholder,
            clearable=value is None or None,
        )
        return current

    def _choice(
        self, kind: str, label: str, options: Iterable[Any], index: int | None, format_func: Callable[[Any], Any],
        key: Any, help: str | None, on_change: Callable | None, args: tuple | None, kwargs: dict | None,
        disabled: bool, label_visibility: str, **attributes: Any,
    ) -> Any:
        """One of the options. The browser sends the text of an option, as Streamlit's does."""
        choices = list(options)
        shown = [_text(format_func(option)) for option in choices]
        if _starts_empty(key):
            index = None
        default = _option_at(label, choices, index)

        def read(raw: Any) -> Any:
            if raw is None:
                return None
            return choices[shown.index(raw)] if raw in shown else default

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget(kind, key, [label, shown, index, help], default, widget)
        text = None if current is None else self._shown(current, format_func)
        if current is not None and text not in shown:
            current = self._correct(wid, key, default)
            text = None if current is None else _text(format_func(current))
        self._field(
            kind, wid, label, text, help=help, disabled=disabled, label_visibility=label_visibility,
            options=shown, **attributes,
        )
        return current

    @staticmethod
    def _shown(value: Any, format_func: Callable[[Any], Any]) -> str | None:
        """Text of a stored value; ``None`` when the function no longer knows the value."""
        try:
            return _text(format_func(value))
        except Exception:  # noqa: BLE001 - Streamlit's rule: such a value is reset
            return None

    def selectbox(
        self, label: str, options: Iterable[Any], index: int | None = 0, format_func: Callable[[Any], Any] = str,
        key: Any = None, help: str | None = None, on_change: Callable | None = None, args: tuple | None = None,
        kwargs: dict | None = None, *, placeholder: str | None = None, disabled: bool = False,
        label_visibility: str = "visible",
    ) -> Any:
        return self._choice(
            "select", label, options, index, format_func, key, help, on_change, args, kwargs, disabled,
            label_visibility, placeholder=placeholder, clearable=index is None or None,
        )

    def radio(
        self, label: str, options: Iterable[Any], index: int | None = 0, format_func: Callable[[Any], Any] = str,
        key: Any = None, help: str | None = None, on_change: Callable | None = None, args: tuple | None = None,
        kwargs: dict | None = None, *, disabled: bool = False, horizontal: bool = False,
        label_visibility: str = "visible",
    ) -> Any:
        return self._choice(
            "radio", label, options, index, format_func, key, help, on_change, args, kwargs, disabled,
            label_visibility, horizontal=horizontal or None,
        )

    def segmented_control(
        self, label: str, options: Iterable[Any], *, selection_mode: str = "single", default: Any = None,
        format_func: Callable[[Any], Any] = str, key: Any = None, help: str | None = None,
        on_change: Callable | None = None, args: tuple | None = None, kwargs: dict | None = None,
        disabled: bool = False, label_visibility: str = "visible", required: bool = False,
    ) -> Any:
        del required  # the browser never takes the choice back
        if selection_mode != "single":
            raise NotImplementedError("st.segmented_control: several choices")
        choices = list(options)
        return self._choice(
            "segments", label, choices, None if default is None else choices.index(default), format_func, key, help,
            on_change, args, kwargs, disabled, label_visibility,
        )

    def multiselect(
        self, label: str, options: Iterable[Any], default: Any = None, format_func: Callable[[Any], Any] = str,
        key: Any = None, help: str | None = None, on_change: Callable | None = None, args: tuple | None = None,
        kwargs: dict | None = None, *, placeholder: str | None = None, disabled: bool = False,
        label_visibility: str = "visible",
    ) -> list[Any]:
        choices = list(options)
        shown = [_text(format_func(option)) for option in choices]
        if default is None:
            start = []
        else:
            start = list(default) if isinstance(default, (list, tuple, set)) else [default]
        unknown = [item for item in start if item not in choices]
        if unknown:
            raise ValueError(f"{label}: default values {unknown} are no options")

        def read(raw: Any) -> list[Any]:
            if not isinstance(raw, list):
                raise ValueError(f"{label}: Liste erwartet.")
            return [choices[shown.index(text)] for text in raw if text in shown]

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget("multi", key, [label, shown, start, help], start, widget)
        kept = [item for item in current or [] if self._shown(item, format_func) in shown]
        if len(kept) != len(current or []):
            self._correct(wid, key, kept)
        self._field(
            "multi", wid, label, [_text(format_func(item)) for item in kept], help=help, disabled=disabled,
            label_visibility=label_visibility, options=shown, placeholder=placeholder,
        )
        return kept

    def file_uploader(
        self, label: str, type: str | list[str] | None = None, accept_multiple_files: bool = False,
        key: Any = None, help: str | None = None, on_change: Callable | None = None, args: tuple | None = None,
        kwargs: dict | None = None, *, disabled: bool = False, label_visibility: str = "visible",
    ) -> UploadedFile | None:
        if accept_multiple_files:
            raise NotImplementedError("st.file_uploader: several files")
        endings = [type] if isinstance(type, str) else list(type or [])
        files = _active().session.files

        def read(raw: Any) -> UploadedFile | None:
            if raw is None:
                return None
            if raw not in files:
                raise ValueError(f"{label}: Die Datei ist nicht mehr da, bitte neu auswählen.")
            file = files[raw]
            if endings and not file.name.lower().endswith(tuple(f".{end.lower().lstrip('.')}" for end in endings)):
                raise ValueError(f"{label}: Nur Dateien vom Typ {', '.join(endings)}.")
            return file

        widget = Widget(read=read, disabled=disabled, on_change=on_change, args=tuple(args or ()), kwargs=kwargs)
        wid, current = self._widget("file", key, [label, endings, help], None, widget)
        if current is not None:
            current.seek(0)
        self._field(
            "file", wid, label, None if current is None else current.name, help=help, disabled=disabled,
            label_visibility=label_visibility, accept=[f".{end.lstrip('.')}" for end in endings] or None,
        )
        return current

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        raise NotImplementedError(f"st.{name} is not covered by the web UI (ui/web/editor/runtime.py).")


class Container(Elements):
    """A place in the tree, usable with ``with`` or directly."""

    open: bool | None = None

    def __init__(self, node: dict[str, Any]) -> None:
        self._node = node

    def _children(self) -> list[dict[str, Any]]:
        return self._node["c"]

    def __enter__(self) -> "Container":
        _active().stack.append(self._children())
        return self

    def __exit__(self, *_error: object) -> None:
        _active().stack.pop()


class _Main(Elements):
    """The calls on ``st`` itself: they go into the innermost ``with``."""

    def _children(self) -> list[dict[str, Any]]:
        return _active().stack[-1]


# --- components ------------------------------------------------------------------------------

_components: dict[str, dict[str, str]] = {}


def _component(name: str, *, html: str = "", css: str = "", js: str = "", **unknown: Any) -> Callable[..., Any]:
    """``st.components.v2.component``: the browser gets the same HTML, CSS and JS module."""
    _refuse("components.v2.component", **unknown)
    _components[name] = {"html": html, "css": css, "js": js}

    def mount(*, key: str, data: Any = None, default: dict[str, Any] | None = None, **callbacks: Any) -> Any:
        on_change = {_state_name(name): call for name, call in callbacks.items()}
        start = {**dict.fromkeys(on_change), **(default or {})}
        stored = _active().session.state.get(key) or {}
        sent: list[str] = []

        def read(raw: Any) -> dict[str, Any]:
            if not isinstance(raw, dict) or not set(raw) <= set(start):
                raise ValueError(f"{name}: ungültige Eingabe.")
            sent.extend(raw)
            return {**start, **stored, **raw}

        def changed() -> None:
            for state_name in sent:
                if state_name in on_change:
                    on_change[state_name]()

        wid, current = Elements._widget("component", key, [], start, Widget(read=read, on_change=changed))
        main._add("component", id=wid, name=name, data=data)
        return SimpleNamespace(**{**start, **(current or {})})

    return mount


def _state_name(callback: str) -> str:
    """``on_<name>_change`` -> ``<name>``, the value of the component it belongs to."""
    if not (callback.startswith("on_") and callback.endswith("_change")):
        raise NotImplementedError(f"st.components.v2: {callback} is not covered by the web UI.")
    return callback[len("on_"):-len("_change")]


def component_file(name: str, part: str) -> str:
    """HTML, CSS or JS module of a component, for the browser."""
    if name not in _components or part not in ("html", "css", "js"):
        raise ValueError("Unbekannter Baustein.")
    return _components[name][part]


# --- run control -----------------------------------------------------------------------------


def _rerun(*, scope: str = "app") -> None:
    if scope != "app":
        raise NotImplementedError("st.rerun: fragments")
    raise RerunRequest


def _stop() -> None:
    raise StopRequest


def _switch_page(page: str) -> None:
    raise SwitchRequest(page)


def _dialog(title: str) -> Callable[[Callable], Callable]:
    """A card where the page calls it, not a window above the page: nothing has to be closed first."""

    def decorate(body: Callable) -> Callable:
        @functools.wraps(body)
        def show(*args: Any, **kwargs: Any) -> None:
            with main.container(border=True):
                main.subheader(title)
                body(*args, **kwargs)

        return show

    return decorate


def _fragment(func: Callable | None = None, *, run_every: Any = None) -> Any:
    """The whole page runs instead of the part: the same result, only slower."""
    _refuse("fragment", run_every=run_every)
    return func if func is not None else (lambda inner: inner)


def _cache_data(func: Callable | None = None, *, show_spinner: Any = None, max_entries: int = 64, **unknown: Any):
    """Results by arguments, the oldest leaves first."""
    _refuse("cache_data", **unknown)
    del show_spinner
    if func is None:
        return lambda inner: _cache_data(inner, max_entries=max_entries)
    stored: OrderedDict[bytes, bytes] = OrderedDict()

    @functools.wraps(func)
    def cached(*args: Any, **kwargs: Any) -> Any:
        key = pickle.dumps((args, sorted(kwargs.items())))
        if key not in stored:
            stored[key] = pickle.dumps(func(*args, **kwargs))
        stored.move_to_end(key)
        while len(stored) > max_entries:
            stored.popitem(last=False)
        return pickle.loads(stored[key])  # noqa: S301 - written by this process; a copy per caller

    cached.clear = stored.clear
    return cached


class _Module(ModuleType):
    """``import streamlit as st`` in the worker."""

    @property
    def session_state(self) -> SessionState:
        return _active().session.state

    @property
    def context(self) -> Any:
        return _active().session

    @property
    def query_params(self) -> dict[str, str]:
        return _active().session.query_params

    @property
    def sidebar(self) -> Any:
        raise NotImplementedError("st.sidebar: the web UI has no side bar.")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(main, name)


main = _Main()


def streamlit_module() -> ModuleType:
    module = _Module("streamlit")
    module.rerun = _rerun
    module.stop = _stop
    module.switch_page = _switch_page
    module.dialog = _dialog
    module.fragment = _fragment
    module.cache_data = _cache_data
    module.column_config = column_config
    module.components = SimpleNamespace(v2=SimpleNamespace(component=_component))
    return module


# --- one answer ------------------------------------------------------------------------------


def _render_once(page: Callable[[], None], session: Session, changes: dict[str, Any]) -> list[dict] | None:
    """The tree, or ``None`` when the page asked for another run."""
    global _run
    run = _Run(session)
    _run = run
    completed = False
    try:
        session.state.begin(changes)
        page()
        completed = True
    except RerunRequest:
        session.state.finish(forget_undrawn=False)
        return None
    except StopRequest:
        pass
    except SwitchRequest as request:
        session.state.finish(forget_undrawn=False)
        session.go = request.page
    except Exception as exc:  # noqa: BLE001 - shown on the page, as Streamlit does
        logger.error("Editor page failed:\n%s", traceback.format_exc())
        run.root.append({"t": "notice", "kind": "error", "text": f"{type(exc).__name__}: {exc}", "failed": True})
    finally:
        _run = None
    if completed:
        session.state.finish(forget_undrawn=True)
    return run.root


def render(page: Callable[[], None], session: Session, changes: dict[str, Any]) -> list[dict]:
    for _ in range(MAX_RERUNS):
        tree = _render_once(page, session, changes)
        if tree is not None:
            return plain(tree)
        changes = {}
    raise RuntimeError(f"The page asked for more than {MAX_RERUNS} runs in a row.")

