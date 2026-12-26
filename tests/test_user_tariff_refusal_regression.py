"""Regression: a user tariff that Earnie cannot load is refused before it is written.

A monthly rate of 0 or below was saved; afterwards the whole tariff document failed to load.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from house_config.tariffs_store import user_tariff_refusal
from ui.pages import page_tariffs


def _monthly(cent: float, **extra) -> dict:
    rates = [
        {"year": 2026, "month": 11, "tariff_cent_kwh": 8.0},
        {"year": 2026, "month": 12, "tariff_cent_kwh": cent},
    ]
    return {
        "id": "user_m", "label": "M", "type": "monthly_table", "land": "AT",
        "supplier_id": "user_me", "monthly_rates": rates, "vat_percent": 0, **extra,
    }  # fmt: skip


@pytest.mark.parametrize("direction", ["import", "export"])
@pytest.mark.parametrize("cent", [0.0, -1.5])
def test_monthly_rates_of_zero_and_below_are_refused(direction, cent):
    message = page_tariffs._save_guard(direction, _monthly(cent))
    assert message is not None and "12/2026" in message


def test_a_loadable_tariff_is_not_refused():
    assert page_tariffs._save_guard("export", _monthly(0.1)) is None


def test_other_load_errors_are_named():
    raw = _monthly(7.0)
    del raw["land"]
    assert "Bitte ein Land wählen" in user_tariff_refusal("export_tariffs", raw)
    twice = _monthly(7.0)
    twice["monthly_rates"][1]["month"] = 11
    assert "doppelter Eintrag" in user_tariff_refusal("export_tariffs", twice)


def test_an_editor_without_the_hook_still_works_and_is_logged(caplog):
    """The pinned Earnie-TarEd v0.1.19 has no ``save_guard``; passing it would break the page."""

    @dataclass
    class OldConfig:
        data_dir: str

    page_tariffs._save_guard_option.cache_clear()
    with caplog.at_level(logging.WARNING):
        assert page_tariffs._save_guard_option(OldConfig) == {}
    page_tariffs._save_guard_option.cache_clear()
    assert "save_guard" in caplog.text
