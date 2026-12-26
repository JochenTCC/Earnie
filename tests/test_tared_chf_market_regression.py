"""Francs: EUR market prices of a Swiss spot tariff are converted, not taken one to one."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from tared import api

from data.tared_slot_prices import import_cents, pricing_digest, pricing_reference, single_slot_cent
from house_config import tared_tariffs as eb

CATALOG = str(Path(__file__).resolve().parents[1] / "share" / "config" / "tariffs.json")
SLOTS = [datetime(2026, 12, 31, 23, 0) + timedelta(minutes=15 * i) for i in range(8)]


def _ref(tariff_id: str, land: str) -> dict:
    return pricing_reference(
        tariffs_path=CATALOG,
        grid_fees_path=None,
        import_tariff_id=tariff_id,
        export_tariff_id=None,
        timezone_name="Europe/Zurich",
        profile={"land": land},
    )


@pytest.fixture
def rates(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    asked: list[tuple] = []
    table = {(2026, 12): 0.9, (2027, 1): 0.8}

    def _rates(start, end, data_dir, tz, **_kw):
        asked.append((start, end))
        return api.ExchangeRates(table)

    monkeypatch.setattr(eb.api, "exchange_rates", _rates)
    return asked


def test_swiss_spot_price_uses_the_rate_of_its_month(rates):
    ref = _ref("ch_groupe_e_vario", "CH")
    base = import_cents(SLOTS, [0.0] * 8, ref)
    spot = import_cents(SLOTS, [10.0] * 8, ref)
    tariff = eb.tariff_by_id(eb.cached_tariff_set(CATALOG), eb.IMPORT, "ch_groupe_e_vario")
    vat = 1.0 if tariff.prices_include_vat else 1 + tariff.vat_percent / 100
    factor = (1 + tariff.markup_percent / 100) * vat
    parts = [(high - low) / factor for low, high in zip(base, spot)]
    assert parts == pytest.approx([9.0] * 4 + [8.0] * 4, abs=1e-3)
    assert single_slot_cent(eb.IMPORT, SLOTS[0], 10.0, ref) == pytest.approx(spot[0])


def test_euro_tariff_asks_for_no_rate(rates):
    import_cents(SLOTS, [10.0] * 8, _ref("at_vkw_strom_dynamisch", "AT"))
    assert rates == []


def test_results_priced_one_to_one_are_not_reused(rates, monkeypatch):
    ref = _ref("ch_groupe_e_vario", "CH")
    after = pricing_digest(ref)
    monkeypatch.setattr(eb, "needs_exchange_rate", lambda tariff: False)
    assert pricing_digest(ref) != after
