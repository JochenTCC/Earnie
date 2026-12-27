"""Late-bound access to the ``optimizer.thermal_live_store`` facade.

Names are looked up at call time: patch them on ``optimizer.thermal_live_store``.
"""
from __future__ import annotations

import importlib
from typing import Any


class _LiveFacade:
    def __getattr__(self, name: str) -> Any:
        return getattr(importlib.import_module("optimizer.thermal_live_store"), name)


live = _LiveFacade()
