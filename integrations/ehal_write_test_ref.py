"""Late-bound access to the ``integrations.ehal_write_test`` facade."""
from __future__ import annotations

import importlib
from typing import Any


class _LiveFacade:
    def __getattr__(self, name: str) -> Any:
        return getattr(importlib.import_module("integrations.ehal_write_test"), name)


live = _LiveFacade()
