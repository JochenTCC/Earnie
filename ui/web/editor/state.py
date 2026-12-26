"""``st.session_state`` for the editor pages, with Streamlit's rules for widget values.

The page modules rely on them: a widget that a finished run did not draw loses its value, a value
that was written to the session stays, and a widget's value cannot be set after it was drawn.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, MutableMapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

_WIDGET_PREFIX = "$$widget:"


def widget_id(kind: str, identity: str) -> str:
    return f"{_WIDGET_PREFIX}{kind}:{identity}"


@dataclass
class Widget:
    """What the session has to know about a widget between two runs."""

    read: Callable[[Any], Any]  # value from the browser -> Python value
    is_trigger: bool = False  # a button: true for one run only
    disabled: bool = False
    on_change: Callable[..., Any] | None = None
    args: tuple = ()
    kwargs: dict[str, Any] | None = None


class SessionState(MutableMapping):
    """Values under the key of the page; internally a widget's value lies under its id."""

    def __init__(self) -> None:
        self._old: dict[str, Any] = {}
        self._from_browser: dict[str, Any] = {}
        self._from_code: dict[str, Any] = {}
        self._ids: dict[str, str] = {}
        self._widgets: dict[str, Widget] = {}
        self._drawn: set[str] = set()

    # --- mapping ----------------------------------------------------------------------------

    def _places(self, key: str) -> Iterator[tuple[dict[str, Any], str]]:
        found = self._ids.get(key)
        yield self._from_code, key
        if found is not None:
            yield self._from_browser, found
            yield self._old, found
        yield self._old, key

    def __getitem__(self, key: str) -> Any:
        for store, name in self._places(str(key)):
            if name in store:
                return store[name]
        raise KeyError(f'st.session_state has no key "{key}".')

    def __setitem__(self, key: str, value: Any) -> None:
        if self._ids.get(str(key)) in self._drawn:
            raise RuntimeError(f"st.session_state.{key} cannot be modified after the widget with key {key} was drawn.")
        self._from_code[str(key)] = value

    def __delitem__(self, key: str) -> None:
        places = [(store, name) for store, name in self._places(str(key)) if name in store]
        if not places:
            raise KeyError(key)
        for store, name in places:
            del store[name]
        self._ids.pop(str(key), None)

    def __iter__(self) -> Iterator[str]:
        keys = {wid: key for key, wid in self._ids.items()}
        names = {keys.get(name, name) for store in (self._old, self._from_browser, self._from_code) for name in store}
        return iter([name for name in names if not name.startswith(_WIDGET_PREFIX)])

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(str(exc)) from None

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("_old", "_from_browser", "_from_code", "_ids", "_widgets", "_drawn"):
            super().__setattr__(name, value)
        else:
            self[name] = value

    def __delattr__(self, name: str) -> None:
        del self[name]

    # --- one run ----------------------------------------------------------------------------

    def begin(self, changes: dict[str, Any]) -> None:
        """Before a run: take over the input of the browser and call the callbacks."""
        self._reset_triggers()
        self._compact()
        self._drawn = set()
        changed: list[Widget] = []
        for wid, raw in changes.items():
            widget = self._widgets.get(wid)
            if widget is None or widget.disabled:
                continue  # not drawn any more, or locked since the browser drew it
            value = widget.read(raw)
            if widget.is_trigger or value != self._old.get(wid):
                changed.append(widget)
            self._from_browser[wid] = value
        for widget in changed:
            if widget.on_change is not None:
                widget.on_change(*widget.args, **(widget.kwargs or {}))

    def finish(self, *, forget_undrawn: bool) -> None:
        """After a run. A run that ``st.rerun()`` ended has not drawn everything: keep the values."""
        self._reset_triggers()
        if not forget_undrawn:
            return
        for store in (self._old, self._from_browser):
            for name in [n for n in store if n.startswith(_WIDGET_PREFIX) and n not in self._drawn]:
                del store[name]
        self._widgets = {wid: widget for wid, widget in self._widgets.items() if wid in self._drawn}

    def _compact(self) -> None:
        self._old.update(self._from_browser)
        self._old.update({self._ids.get(key, key): value for key, value in self._from_code.items()})
        self._from_browser = {}
        self._from_code = {}

    def _reset_triggers(self) -> None:
        for store in (self._old, self._from_browser):
            for wid in store:
                widget = self._widgets.get(wid)
                if widget is not None and widget.is_trigger:
                    store[wid] = False

    # --- widgets ----------------------------------------------------------------------------

    def is_empty(self, key: str | None) -> bool:
        """The page wrote ``None`` under this key: the widget starts without a value."""
        return key is not None and key in self and self[key] is None

    def register(self, wid: str, key: str | None, widget: Widget, default: Any) -> Any:
        if wid in self._drawn:
            raise ValueError(f"Two widgets with the same identity: {wid.removeprefix(_WIDGET_PREFIX)}")
        self._widgets[wid] = widget
        if key is not None:
            self._ids[key] = wid
        stored = any(wid in store for store in (self._from_browser, self._old))
        if not stored and (key is None or key not in self):
            self._from_browser[wid] = deepcopy(default)
        self._drawn.add(wid)
        return deepcopy(self.widget_value(wid, key))

    def widget_value(self, wid: str, key: str | None) -> Any:
        if key is not None:
            return self[key]
        return self._from_browser[wid] if wid in self._from_browser else self._old[wid]

    def correct(self, wid: str, key: str | None, value: Any) -> None:
        """The stored value does not fit the widget any more (options, limits)."""
        if key is not None:
            self._from_code[key] = value
        else:
            self._from_browser[wid] = value
