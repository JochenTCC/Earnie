"""Tariff preview: energy price of fixed tariffs and the currency of monthly fees."""
from __future__ import annotations

import pytest

from data.tariff_parameter_preview import tariff_parameter_rows

FIXED = {"type": "fixed_cent", "fix_cent_kwh": 25.74, "monthly_fee_eur": 3.24, "metering_monthly_fee_eur": 6.7}


@pytest.mark.parametrize(("currency", "unit"), [("CHF", "CHF"), ("EUR", "€"), (None, "€")])
def test_monthly_fees_show_the_tariff_currency(currency, unit):
    rows = dict(tariff_parameter_rows({**FIXED, "currency": currency}, kind="import"))
    assert rows["Lieferant-Grundpreis (ca.)"] == f"3.240 {unit}/Monat"
    assert rows["Messstellengebühr (ca.)"] == f"6.700 {unit}/Monat"


def test_fixed_tariff_shows_its_energy_price():
    rows = dict(tariff_parameter_rows(FIXED, kind="import"))
    assert rows["Arbeitspreis"] == "25.740 Cent/kWh"
