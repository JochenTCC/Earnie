"""Catalog prices against the suppliers' price sheets read on 2026-12-28."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from tared import api

from data.tared_slot_prices import price_points, pricing_reference
from house_config import tared_tariffs as eb

SHARE = Path(__file__).resolve().parents[1] / "share" / "config"
CATALOG = SHARE / "tariffs.json"

VERBUND = "at_verbund_v_strom_sterreich"
TIWAG = "at_tiwag_tiwag_komfort_strom"
SMARTTIMES = "at_smartenergy_smarttimes"
EKZ_MIX = "ch_ekz_elektrizit_tswerke_des_kantons_z_rich_ekz_mix_standard"
EKZ_FEED_IN = "ch_ekz_elektrizitaetswerke_des_kantons_zuerich_ekz_ruecklieferung_fix"


def _cent(direction: str, tariff_id: str, slot: str, epex: float = 0.0) -> float:
    ref = pricing_reference(
        tariffs_path=str(CATALOG),
        grid_fees_path=str(SHARE / "grid_fees.json"),
        import_tariff_id=tariff_id if direction == "import" else None,
        export_tariff_id=tariff_id if direction == "export" else None,
        timezone_name="Europe/Zurich" if tariff_id.startswith("ch_") else "Europe/Vienna",
        profile={"land": tariff_id[:2].upper()},
    )
    return price_points(direction, [datetime.fromisoformat(slot)], [epex], ref)[0].cent


@pytest.mark.parametrize(
    ("tariff_id", "slot", "expected"),
    [
        (VERBUND, "2027-01-12T12:00", 15.00),
        (TIWAG, "2027-01-12T12:00", 15.36),
        (SMARTTIMES, "2026-12-14T01:45", 34.51),
        (SMARTTIMES, "2026-12-14T02:00", 30.01),
        (SMARTTIMES, "2026-12-14T04:00", 34.51),
        (SMARTTIMES, "2026-12-14T06:00", 42.01),
        (SMARTTIMES, "2026-12-14T09:00", 34.51),
        (SMARTTIMES, "2026-12-14T10:00", 30.01),
        (SMARTTIMES, "2026-12-14T16:00", 34.51),
        (SMARTTIMES, "2026-12-14T17:00", 42.01),
        (SMARTTIMES, "2026-12-14T22:00", 34.51),
        (EKZ_MIX, "2027-03-31T12:00", 25.74),
        (EKZ_MIX, "2027-04-01T12:00", 21.20),
        (EKZ_MIX, "2027-10-01T12:00", 25.74),
    ],
)
def test_import_price_matches_the_price_sheet(tariff_id, slot, expected):
    assert _cent("import", tariff_id, slot) == pytest.approx(expected)


def test_ekz_feed_in_pays_the_market_price_in_francs(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr(eb.api, "exchange_rates", lambda *_a, **_kw: api.ExchangeRates({(2027, 1): 0.9}))
    assert _cent("export", EKZ_FEED_IN, "2027-01-12T12:00", 10.0) == pytest.approx(9.0)


@pytest.mark.parametrize(
    ("tariff_id", "field", "expected"),
    [
        (VERBUND, "monthly_fee_eur", 4.79),
        (TIWAG, "monthly_fee_eur", 3.00),
        ("at_hofer_gruenstrom_hofer_gruenstrom_spot", "monthly_fee_eur", 4.125),
        (SMARTTIMES, "monthly_fee_eur", 2.99),
        (EKZ_MIX, "monthly_fee_eur", 3.24),
        (EKZ_MIX, "metering_monthly_fee_eur", 6.70),
    ],
)
def test_monthly_fee_matches_the_price_sheet(tariff_id, field, expected):
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    tariff = next(t for t in catalog["import_tariffs"] if t["id"] == tariff_id)
    assert tariff[field] == expected
