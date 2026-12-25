"""``st`` for shared UI modules while the daemon answers a web request.

Only what the shared, non-rendering code reads: the request's headers and query, and a
``session_state`` that lives for one request. ``fragment`` and ``dialog`` return the function
unchanged.
Every other attribute raises: code that renders with Streamlit must not run in the daemon.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass
class WebRequest:
    headers: dict[str, str] = field(default_factory=dict)
    query_params: dict[str, str] = field(default_factory=dict)
    session_state: dict[str, Any] = field(default_factory=dict)


_current: ContextVar[WebRequest | None] = ContextVar("earnie_web_request", default=None)


@contextmanager
def web_request(request: WebRequest) -> Iterator[WebRequest]:
    token = _current.set(request)
    try:
        yield request
    finally:
        _current.reset(token)


def _active() -> WebRequest:
    request = _current.get()
    if request is None:
        raise RuntimeError("No web request is active (ui.web.request.web_request).")
    return request


class _StreamlitView:
    @property
    def context(self) -> WebRequest:
        return _active()

    @property
    def query_params(self) -> dict[str, str]:
        return _active().query_params

    @property
    def session_state(self) -> dict[str, Any]:
        return _active().session_state

    @staticmethod
    def fragment(func=None, *, run_every=None):
        del run_every  # the browser polls
        return func if func is not None else (lambda inner: inner)

    @staticmethod
    def dialog(_title: str, **_kw):
        """The function is unchanged; it renders and therefore raises when it is called."""
        return lambda func: func

    @staticmethod
    def cache_data(*, ttl: float, show_spinner: bool = False):
        """Time-limited cache for functions without arguments (all the shared code needs)."""
        del show_spinner

        def wrap(func):
            stored: list[tuple[float, Any]] = []

            def cached():
                if not stored or time.monotonic() - stored[0][0] >= ttl:
                    stored[:] = [(time.monotonic(), func())]
                return stored[0][1]

            return cached

        return wrap

    def __getattr__(self, name: str):
        raise RuntimeError(f"st.{name} is not available in the daemon (web UI): this code renders with Streamlit.")


streamlit_view = _StreamlitView()
