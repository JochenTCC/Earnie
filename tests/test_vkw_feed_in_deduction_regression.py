"""Regression test: the catalog deducted 0.60 instead of 0.62 ct/kWh for two vkw feed-in tariffs."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

CATALOG = json.loads(
    (Path(__file__).resolve().parents[1] / "share" / "config" / "tariffs.json").read_text(encoding="utf-8")
)


def _by_id(tariff_id: str) -> dict:
    return next(t for t in CATALOG["export_tariffs"] if t["id"] == tariff_id)


@pytest.mark.parametrize("tariff_id", ["at_vkw_pv_dynamisch", "at_vkw_pv_flex"])
def test_the_deduction_is_the_one_of_the_product_page(tariff_id):
    assert _by_id(tariff_id)["settlement_fee_cent_kwh"] == 0.62


def test_the_monthly_rates_of_flex_are_the_reference_minus_the_deduction():
    reference = {
        (row["year"], row["month"]): row["tariff_cent_kwh"]
        for row in CATALOG["econtrol_referenzmarktwert_pv_monthly"]
    }
    rates = _by_id("at_vkw_pv_flex")["monthly_rates"]
    assert rates
    for row in rates:
        expected = reference[(row["year"], row["month"])] - 0.62
        assert row["tariff_cent_kwh"] == pytest.approx(expected, abs=0.0051), row
