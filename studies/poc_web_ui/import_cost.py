"""What the logic of the pages that are still Streamlit pages would add to the daemon.

    python -m studies.poc_web_ui.import_cost      (lab environment, see internal doc web-ui-poc)

Loads the daemon and the POC pages, then every module of the other pages with stand-ins for Streamlit
and Plotly, so that only Earnie's own code and its libraries are counted. Upper bound: a
rebuilt page would not need the rendering code that is counted here too.
"""
from __future__ import annotations

import gc
import importlib
import importlib.machinery
import os
import pkgutil
import sys
from unittest.mock import MagicMock

from studies.poc_web_ui.memory import memory_mb

GROUPS = {  # packages of the other pages; the Scenario Explorer does not run on the Earnie box
    "pages": "ui.pages",
    "everything else in ui/": "ui",
    "setup and house profile": "house_config",
    "tariff editor": "tared",
}
_NOT_ON_THE_BOX = ("backtesting", "price_forecast")


class _StandIn(MagicMock):
    """Any attribute; a decorator returns the function it gets."""

    __path__: list[str] = []

    def __call__(self, *args, **kwargs):
        if len(args) == 1 and callable(args[0]) and not isinstance(args[0], MagicMock) and not kwargs:
            return args[0]
        return super().__call__(*args, **kwargs)


class _Finder:
    def find_spec(self, name, path=None, target=None):
        del path, target
        if name.split(".")[0] in ("streamlit", "plotly"):
            return importlib.machinery.ModuleSpec(name, self)
        return None

    def create_module(self, spec):
        return _StandIn(name=spec.name)

    def exec_module(self, module):
        """Nothing to run."""


def _uss() -> float:
    gc.collect()
    return memory_mb(os.getpid())["uss"]


def main() -> None:
    from ui import frontend

    frontend.select_web()
    import main as _daemon  # noqa: F401
    from ui.web import payload  # noqa: F401

    before = _uss()
    print(f"daemon + POC pages: {before:.1f} MB")
    sys.meta_path.insert(0, _Finder())
    for label, package in GROUPS.items():
        known, failed = len(sys.modules), []
        module = importlib.import_module(package)
        for info in pkgutil.walk_packages(module.__path__, f"{package}.", onerror=failed.append):
            if any(part in info.name for part in _NOT_ON_THE_BOX) or info.name.endswith("__main__"):
                continue
            try:
                importlib.import_module(info.name)
            except Exception as exc:  # noqa: BLE001 - listed below, a study script
                failed.append(f"{info.name}: {type(exc).__name__}")
        after = _uss()
        print(f"{label:26s} {after - before:+6.1f} MB, {len(sys.modules) - known} modules, failed: {failed}")
        before = after


if __name__ == "__main__":
    main()
