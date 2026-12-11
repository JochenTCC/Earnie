"""Einspeisevergütung je Slot (``k_push_act``) aus dem Einspeisetarif — bepreist von Earnie-TarEd.

Seit Earnie-TarEd P3b gibt es keinen eigenen Einspeise-Pfad mehr (kein ``feed_in_mode``, keine
Monatstabelle, kein fixes ``k_push_cent`` ohne Tarif): jede Zeile bekommt den Preis des
Einspeisetarifs aus der Earnie-TarEd-Preisreferenz. Ein Szenario ohne Einspeisetarif kann nicht
bepreist werden (Fehler, kein Ersatzwert).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from data.tared_slot_prices import MarketFor


@dataclass(frozen=True)
class FeedInSettings:
    # Constant of a fixed export tariff (``None`` for other types); only history / log fallbacks.
    k_push_cent: float | None
    # Earnie-TarEd pricing reference (``_tared_pricing``) of the resolved scenario.
    tared_pricing: dict | None = None


def _monthly_rate_entry(index: int, item: object) -> tuple[int, int, float]:
    """One validated ``(year, month, tariff_cent_kwh)`` of ``monthly_rates[index]``."""
    if not isinstance(item, dict):
        raise ValueError(
            f"monthly_rates[{index}] muss ein Objekt sein."
        )
    for key in ("year", "month", "tariff_cent_kwh"):
        if key not in item:
            raise ValueError(
                f"monthly_rates[{index}]: '{key}' fehlt."
            )
    year = int(item["year"])
    month = int(item["month"])
    tariff = float(item["tariff_cent_kwh"])
    if month < 1 or month > 12:
        raise ValueError(
            f"monthly_rates[{index}]: month muss 1–12 sein."
        )
    if tariff <= 0.0:
        raise ValueError(
            f"monthly_rates[{index}]: tariff_cent_kwh muss > 0 sein."
        )
    return year, month, tariff


def validate_fixed_monthly_feed_in_rates(raw: list) -> tuple[tuple[int, int, float], ...]:
    """Validiert Monatstarife (year/month/tariff_cent_kwh), z. B. monthly_table oder OeMAG."""
    if not isinstance(raw, list) or not raw:
        raise ValueError(
            "monthly_rates muss ein nicht-leeres Array sein."
        )
    seen: set[tuple[int, int]] = set()
    entries: list[tuple[int, int, float]] = []
    for index, item in enumerate(raw):
        year, month, tariff = _monthly_rate_entry(index, item)
        key = (year, month)
        if key in seen:
            raise ValueError(
                f"monthly_rates: doppelter Eintrag für {year}-{month:02d}."
            )
        seen.add(key)
        entries.append((year, month, tariff))
    return tuple(entries)


def feed_in_settings_from_dict(runtime: dict[str, Any]) -> FeedInSettings:
    from data.tared_slot_prices import TARED_PRICING_KEY

    cent = runtime.get("k_push_cent")
    return FeedInSettings(
        k_push_cent=None if cent is None else float(cent),
        tared_pricing=runtime.get(TARED_PRICING_KEY),
    )


def export_cents_for_slots(
    slot_datetimes: list[datetime | None],
    epex_values: list[float | None],
    settings: FeedInSettings,
    *,
    market_for: MarketFor | None = None,
) -> list[float]:
    """``k_push_act`` per slot from the export tariff (a whole list, so hourly means work)."""
    from data.tared_slot_prices import TARED_PRICING_KEY, export_cents, require_pricing_reference

    if any(slot is None for slot in slot_datetimes):
        raise ValueError("Einspeisepreis erfordert slot_datetime je Zeile.")
    ref = require_pricing_reference(
        {TARED_PRICING_KEY: settings.tared_pricing}, where="Einspeisepreis"
    )
    return export_cents(slot_datetimes, epex_values, ref, market_for=market_for)  # type: ignore[arg-type]


def enrich_matrix_feed_in_prices(
    matrix: list[dict[str, Any]],
    settings: FeedInSettings,
    *,
    market_for: MarketFor | None = None,
) -> None:
    """Setzt k_push_act je Matrix-Zeile (in-place)."""
    prices = export_cents_for_slots(
        [row.get("slot_datetime") for row in matrix],
        [row.get("price_buy") for row in matrix],
        settings,
        market_for=market_for,
    )
    for row, price in zip(matrix, prices):
        row["k_push_act"] = price


def k_push_act_for_matrix_row(row: dict[str, Any], fallback_k_push: float | None) -> float:
    """``k_push_act`` of the row, else the fixed export price; neither: fail loud.

    Only a fixed export tariff has a constant price; for other tariffs a row without
    ``k_push_act`` cannot be priced (it was 0 ct before, review 2026-11-28 D5).
    """
    value = row.get("k_push_act")
    if value is not None:
        return float(value)
    if fallback_k_push is None:
        raise ValueError(
            "Einspeisepreis fehlt: Zeile ohne k_push_act, und der Einspeisetarif hat keinen "
            f"festen Preis (Zeile {row.get('slot_datetime') or row.get('hour')})."
        )
    return float(fallback_k_push)
