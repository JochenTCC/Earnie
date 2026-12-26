"""Late-bound access to the ``ui.loxone_debug_rows`` facade.

Patch points there: ``build_loxone_setpoint_io_index``, ``loxone_write_field_to_io``.
"""
from __future__ import annotations

import importlib
from typing import Any


class _LiveFacade:
    def __getattr__(self, name: str) -> Any:
        return getattr(importlib.import_module("ui.loxone_debug_rows"), name)


live = _LiveFacade()
