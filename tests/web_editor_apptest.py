"""``AppTest`` on the web UI's own runtime: the AppTests of a page run against it unchanged.

pytest plugin (``-p tests.web_editor_apptest``), used by ``tests/test_web_editor_parity.py``. It
replaces ``streamlit`` before the first page module is imported, so it needs a process of its own.
"""
from __future__ import annotations

import inspect
import json
import sys
import textwrap
from collections.abc import Callable, Iterator
from types import ModuleType, SimpleNamespace
from typing import Any

import pandas as pd

from ui import frontend
from ui.web.editor import altair, runtime

_MODULE = runtime.streamlit_module()
_formats: dict[str, Callable[[Any], Any]] = {}
_frames: dict[str, Any] = {}
_KINDS = {
    "text_input": "text", "number_input": "number", "selectbox": "select", "multiselect": "multi",
    "segmented_control": "segments", "button_group": "segments", "file_uploader": "file", "plotly_chart": "chart",
    "vega_lite_chart": "chart", "arrow_vega_lite_chart": "chart", "dataframe": "table", "text_area": "textarea",
    "date_input": "date", "time_input": "time", "tabs": "tab",
    "vertical": "box", "column": "column",
}
_NOTICES = ("info", "success", "warning", "error")


def _remember_formats() -> None:
    """The browser only knows the texts of the options; a test names their values."""
    choice, multi = runtime.Elements._choice, runtime.Elements.multiselect

    def remember(session_children: list[dict], format_func) -> None:
        _formats[session_children[-1]["id"]] = format_func

    def recorded_choice(self, kind, label, options, index, format_func, *args, **kwargs):
        value = choice(self, kind, label, options, index, format_func, *args, **kwargs)
        remember(self._children(), format_func)
        return value

    def recorded_multi(self, *args, **kwargs):
        value = multi(self, *args, **kwargs)
        remember(self._children(), kwargs.get("format_func", str))
        return value

    runtime.Elements._choice = recorded_choice
    runtime.Elements.multiselect = recorded_multi


def _remember_frames() -> None:
    """The browser gets formatted columns; a test reads the frame of the page, with its index."""
    dataframe = runtime.Elements.dataframe

    def recorded(self, data=None, **kwargs):
        value = dataframe(self, data, **kwargs)
        _frames[self._children()[-1]["id"]] = pd.DataFrame(data) if isinstance(data, list) else data
        return value

    runtime.Elements.dataframe = recorded


class Element:
    def __init__(self, at: "AppTest", node: dict[str, Any]) -> None:
        self._at, self._node = at, node
        self.proto = SimpleNamespace(
            type=node.get("look"), expanded=node.get("open"), label=node.get("label"), body=node.get("text"),
            set_value=True,  # the browser always gets the current value
            spec=json.dumps(node.get("chart"), ensure_ascii=False),
        )

    @property
    def key(self) -> str | None:
        _head, found, key = str(self._node.get("id", "")).partition(":key:")
        return key if found else None

    @property
    def label(self) -> str:
        return self._node["label"]

    @property
    def help(self) -> str:
        return self._node.get("help", "")

    @property
    def disabled(self) -> bool:
        return bool(self._node.get("disabled"))

    @property
    def options(self) -> list[str]:
        return self._node["options"]

    def __getattr__(self, name: str) -> Any:
        if name in ("min", "max", "step", "placeholder", "delta"):
            return self._node.get(name)
        if name.startswith("_") or "c" not in self._node:
            raise AttributeError(name)
        return self.get(name)

    @property
    def value(self) -> Any:
        if self._node["t"] == "table":
            return _frames[self._node["id"]]
        if self._node["t"] == "metric":
            return self._node["value"]
        if "id" not in self._node or self._node["t"] == "expander":
            return self._node["text"]
        if self._node["id"] in self._at._changes:
            return self._at._chosen[self._node["id"]]
        return self._at._session.state.widget_value(self._node["id"], self.key)

    @property
    def index(self) -> int | None:
        return None if self._node["value"] is None else self.options.index(self._node["value"])

    def _change(self, raw: Any, value: Any = None) -> "Element":
        self._at._changes[self._node["id"]] = raw
        self._at._chosen[self._node["id"]] = value
        return self

    def set_value(self, value: Any) -> "Element":
        if self._node["t"] == "multi":
            raw: Any = [self._option_text(item) for item in value]
        elif "options" in self._node and value is not None:
            raw = self._option_text(value)
        elif self._node["t"] in ("date", "time"):
            raw = value.isoformat()
        else:
            raw = value
        return self._change(raw, value)

    def _option_text(self, value: Any) -> str:
        if value in self.options:
            return value
        return str(_formats[self._node["id"]](value))

    def select(self, value: Any) -> "Element":
        if self._node["t"] != "multi":
            return self.set_value(value)
        return self.set_value([*self.value, value])

    def unselect(self, value: Any) -> "Element":
        return self.set_value([item for item in self.value if item != value])

    def select_index(self, index: int) -> "Element":
        return self._change(self.options[index])

    def input(self, value: Any) -> "Element":
        return self.set_value(value)

    def check(self) -> "Element":
        return self._change(True, True)

    def uncheck(self) -> "Element":
        return self._change(False, False)

    def click(self) -> "Element":
        return self._change(True, True)

    def run(self, *, timeout: float | None = None) -> "AppTest":
        return self._at.run(timeout=timeout)

    # Containers can be searched like the whole page.
    def get(self, kind: str) -> "Elements":
        return Elements(self._at, kind, self._node.get("c", []))

    @property
    def children(self) -> dict[int, "Element"]:
        return dict(enumerate(_element(self._at, node) for node in self._node.get("c", [])))


class Button(Element):
    """Tests tell buttons and expanders from inputs by the name of the class."""


class Expander(Element):
    pass


def _element(at: "AppTest", node: dict[str, Any]) -> Element:
    return {"button": Button, "expander": Expander}.get(node["t"], Element)(at, node)


class Elements:
    def __init__(self, at: "AppTest", kind: str, tree: list[dict[str, Any]]) -> None:
        self._items = [_element(at, node) for node in _nodes(tree) if _matches(node, kind)]
        self._kind = kind

    def __iter__(self) -> Iterator[Element]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __getitem__(self, index: Any) -> Any:
        return self._items[index]

    def __call__(self, key: str) -> Element:
        for item in self._items:
            if item.key == key:
                return item
        raise KeyError(key)

    @property
    def values(self) -> list[Any]:
        return [item.value for item in self._items]


def _nodes(tree: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for node in tree:
        yield node
        yield from _nodes(node.get("c", []))


def _matches(node: dict[str, Any], kind: str) -> bool:
    if kind == "exception":
        return bool(node.get("failed"))
    if kind in _NOTICES:
        return node["t"] == "notice" and node["kind"] == kind and not node.get("failed")
    return node["t"] == _KINDS.get(kind, kind)


class _State:
    """``at.session_state``: writes count as written by the page before the next run."""

    def __init__(self, session: runtime.Session) -> None:
        object.__setattr__(self, "_state", session.state)

    def __getitem__(self, key: str) -> Any:
        return self._state[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self._state._drawn = set()
        self._state[key] = value

    def __delitem__(self, key: str) -> None:
        del self._state[key]

    def __contains__(self, key: str) -> bool:
        return key in self._state

    def __getattr__(self, name: str) -> Any:
        return self._state[name]

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value

    @property
    def filtered_state(self) -> dict[str, Any]:
        return dict(self._state)

    def keys(self) -> Any:
        return self._state.keys()


class AppTest:
    def __init__(self, page: Callable[[], None], *, default_timeout: float = 3, args=None, kwargs=None) -> None:
        del default_timeout, args, kwargs  # tests/conftest.py passes them
        self._page = page
        self._session = runtime.Session()
        self._changes: dict[str, Any] = {}
        self._chosen: dict[str, Any] = {}
        self._tree: list[dict[str, Any]] = []
        self.session_state = _State(self._session)

    @classmethod
    def from_file(cls, path: str, *, default_timeout: float = 3) -> "AppTest":
        del default_timeout
        with open(path, encoding="utf-8") as file:
            return cls.from_string(file.read())

    @classmethod
    def from_string(cls, script: str, *, default_timeout: float = 3) -> "AppTest":
        del default_timeout
        code = compile(script, "<page>", "exec")
        return cls(lambda: exec(code, {"__name__": "__main__"}), default_timeout=3)  # noqa: S102 - the test's own script

    @classmethod
    def from_function(cls, func: Callable, *, default_timeout: float = 3, args=(), kwargs=None) -> "AppTest":
        del default_timeout
        source = textwrap.dedent(inspect.getsource(func))
        code = compile(source, "<page>", "exec")

        def page() -> None:
            names: dict[str, Any] = {}
            exec(code, names)  # noqa: S102 - as AppTest: without the names of the test module
            names[func.__name__](*args, **(kwargs or {}))

        return cls(page, default_timeout=3)

    def run(self, *, timeout: float | None = None) -> "AppTest":
        del timeout
        changes, self._changes, self._chosen = self._changes, {}, {}
        # Written to the session by the test, not by the page: begin() must not count it as input.
        self._tree = runtime.render(self._page, self._session, changes)
        return self

    def get(self, kind: str) -> Elements:
        return Elements(self, kind, self._tree)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name == "main":
            return self
        return self.get(name)


def _install() -> None:
    if "streamlit" in sys.modules:
        raise RuntimeError("streamlit is already loaded: this plugin has to come first.")
    testing, v1 = ModuleType("streamlit.testing"), ModuleType("streamlit.testing.v1")
    v1.AppTest = AppTest
    _MODULE.__path__ = []  # a package: `streamlit.testing.v1` is found below it
    sys.modules.update({"altair": altair, "streamlit": _MODULE, "streamlit.testing": testing, "streamlit.testing.v1": v1})
    frontend.select_web(editor_st=_MODULE)
    _remember_formats()
    _remember_frames()


_install()
