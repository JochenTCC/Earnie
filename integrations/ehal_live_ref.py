"""Late-bound access to the ``integrations.ehal_live`` facade."""
from __future__ import annotations

import importlib
from typing import Any


class _LiveFacade:
    def __getattr__(self, name: str) -> Any:
        return getattr(importlib.import_module("integrations.ehal_live"), name)


live = _LiveFacade()
