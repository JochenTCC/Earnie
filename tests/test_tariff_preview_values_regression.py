"""Tariff preview: energy price of fixed tariffs, currency of monthly fees, monthly rates."""
from __future__ import annotations

from pathlib import Path

import pytest

from data.tariff_parameter_preview import tariff_parameter_rows
from house_config import tared_tariffs as eb

CATALOG = str(Path(__file__).resolve().parents[1] / "share" / "config" / "tariffs.json")

FIXED = {"type": "fixed_cent", "fix_cent_kwh": 25.74, "monthly_fee_eur": 3.24, "metering_monthly_fee_eur": 6.7}


@pytest.mark.parametrize(("currency", "unit"), [("CHF", "CHF"), ("EUR", "€"), (None, "€")])
def test_monthly_fees_show_the_tariff_currency(currency, unit):
    rows = dict(tariff_parameter_rows({**FIXED, "currency": currency}, kind="import"))
    assert rows["Lieferant-Grundpreis (ca.)"] == f"3.240 {unit}/Monat"
    assert rows["Messstellengebühr (ca.)"] == f"6.700 {unit}/Monat"


def test_fixed_tariff_shows_its_energy_price():
    rows = dict(tariff_parameter_rows(FIXED, kind="import"))
    assert rows["Arbeitspreis"] == "25.740 Cent/kWh"


@pytest.mark.parametrize(("land", "unit"), [("CH", "CHF"), ("AT", "€")])
def test_monthly_fees_without_currency_follow_the_country(land, unit):
    rows = dict(tariff_parameter_rows({**FIXED, "land": land}, kind="import"))
    assert rows["Lieferant-Grundpreis (ca.)"] == f"3.240 {unit}/Monat"


def test_euro_tariff_in_switzerland_keeps_its_currency():
    rows = dict(tariff_parameter_rows({**FIXED, "land": "CH", "currency": "EUR"}, kind="import"))
    assert rows["Lieferant-Grundpreis (ca.)"] == "3.240 €/Monat"


def test_yearly_invoice_shows_the_monthly_rates():
    tariff = eb.tariff_by_id(eb.cached_tariff_set(CATALOG), eb.IMPORT, "at_vkw_strom_duo")
    rates = tariff.monthly_rates.values()
    rows = dict(tariff_parameter_rows(eb.tariff_info(tariff), kind="import"))
    assert rows["Monatsraten"] == str(len(rates))
    assert rows["Monatsraten Min–Max (Cent/kWh)"] == f"{min(rates):.3f} – {max(rates):.3f}"
