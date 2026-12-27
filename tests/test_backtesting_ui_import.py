"""The Scenario Explorer page does not load the config of the run script at import."""
from __future__ import annotations

import importlib
import sys

import pytest

_PAGE_MODULES = (
    "ui.pages.page_backtesting",
    "ui.backtesting",
    "ui.backtesting_cons_data",
    "ui.backtesting_deviation_calendar",
    "ui.backtesting_results",
    "ui.backtesting_results_helpers",
    "ui.backtesting_run",
    "ui.backtesting_runner",
    "scripts.run_backtesting",
    "scripts.generate_cons_data",
)


def test_scenario_explorer_page_import_does_not_load_the_run_script(monkeypatch):
    import runtime_store.config_load as config_load

    for name in _PAGE_MODULES:
        parent_name, _, child = name.rpartition(".")
        parent = sys.modules.get(parent_name)
        if parent is not None and hasattr(parent, child):
            monkeypatch.setattr(parent, child, getattr(parent, child))
        if name in sys.modules:
            monkeypatch.delitem(sys.modules, name)

    def _refuse(*_args, **_kwargs):
        pytest.fail("the Scenario Explorer page loaded the config of a script at import")

    monkeypatch.setattr(config_load, "load_config_or_exit", _refuse)

    importlib.import_module("ui.pages.page_backtesting")

    assert "scripts.run_backtesting" not in sys.modules
    assert "scripts.generate_cons_data" not in sys.modules
