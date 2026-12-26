"""Earnie-TarEd library access (epic Earnie-TarEd: P1 load and check, P2 user grid areas and migration,
P3a/P3b slot prices — since P3b the only pricing engine).

The only module that calls ``tared.api``. Tariff files, grid-fee files and the pricing
context of each house profile are loaded here; slot prices are computed through
``data/tared_slot_prices.py``. Every ``TaredError`` becomes an :class:`TaredLoadError`
with a German message; nothing is skipped silently.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import holidays as holidays_lib  # Earnie-TarEd dependency; same calendar Earnie-TarEd uses
from tared import api

from house_config.geo_timezone import timezone_for_land

AT_STATES = {
    "1": "Burgenland",
    "2": "Kärnten",
    "3": "Niederösterreich",
    "4": "Oberösterreich",
    "5": "Salzburg",
    "6": "Steiermark",
    "7": "Tirol",
    "8": "Vorarlberg",
    "9": "Wien",
}

_MESSAGES_DE: dict[str, str] = {
    "TARIFF_UNKNOWN_FIELD": "unbekanntes Feld '{field}'",
    "RULE_UNKNOWN_FIELD": "Regel '{rule_id}': unbekanntes Feld '{field}'",
    "FIELD_MISSING": "Pflichtfeld '{field}' fehlt",
    "VALUE_INVALID": "ungültiger Wert {value!r} für '{field}'",
    "UNSUPPORTED_FEATURE": "Tarif '{tariff_id}': '{feature}' wird nicht unterstützt",
    "RULE_VALUE_MISSING": "Regel '{rule_id}': Wert fehlt",
    "GRID_AREA_UNKNOWN": "unbekannter Netzbereich '{area_id}'",
    "FILE_INVALID": "Datei nicht lesbar: {path}",
    "ID_COLLISION": "Tarif-ID '{tariff_id}' ist doppelt (Katalog und Benutzertarife?)",
    "ID_PREFIX_MISSING": "Benutzertarif '{tariff_id}' muss mit 'user_' beginnen",
    "ID_PREFIX_RESERVED": "Katalogtarif '{tariff_id}' darf nicht mit 'user_' beginnen",
    "HOLIDAY_REGION_MISSING": "Region (Bundesland/Kanton) fehlt",
    "HOLIDAY_REGION_UNKNOWN": "unbekannte Region '{region}' für Land {land}",
    "VAT_PERCENT_MISSING": "Tarif '{tariff_id}': USt-Satz (vat_percent) fehlt",
    "GRID_ID_COLLISION": "Netzbereich-ID '{grid_id}' ist doppelt (Katalog und Benutzer-Netzbereiche?)",
    "GRID_ID_PREFIX_MISSING": "Benutzer-Netzbereich '{grid_id}' muss mit 'user_' beginnen",
    "GRID_ID_PREFIX_RESERVED": "Katalog-Netzbereich '{grid_id}' darf nicht mit 'user_' beginnen",
    "FORMAT_MISSING": (
        "tariff_format fehlt — Konfiguration zuerst migrieren (Streamlit-Seite "
        "„Konfigurations-Migration“ oder python -m scripts.migrate_config)"
    ),
    "FORMAT_UNSUPPORTED": "tariff_format={value!r} wird nicht unterstützt (unterstützt: {supported})",
    "MIGRATION_ANSWER_MISSING": "Migrationsfrage '{question_id}' ist nicht beantwortet",
    "PRICE_MISSING": "Tarif '{tariff_id}': kein Preis für Slot {slot}",
    "MARKET_PRICE_REQUIRED": "Tarif '{tariff_id}': Börsenpreis für Slot {slot} erforderlich",
    "GRID_MONTHLY_FEE_LEGACY": (
        "Tarif '{tariff_id}': grid_monthly_fee_eur gehört seit Earnie-TarEd 0.1.12 zum Netzbereich — "
        "Konfiguration migrieren (Streamlit-Seite „Konfigurations-Migration“ oder "
        "python -m scripts.migrate_config)"
    ),
    "GRID_MONTHLY_FEE_NO_TARGET": (
        "grid_monthly_fee_eur der Tarife {tariff_ids} kann nicht verschoben werden: kein "
        "eigener Netzbereich als Ziel (Netzbereich {area_id!r}; alle Hausprofile brauchen "
        "denselben Benutzer-Netzbereich). Feld im Tarif entfernen und die Grundgebühr im "
        "Netzbereich eintragen"
    ),
    "GRID_MONTHLY_FEE_AMBIGUOUS": (
        "grid_monthly_fee_eur der Tarife {tariff_ids} hat verschiedene Werte {values} — "
        "auf einen Wert angleichen oder aus den Tarifen entfernen"
    ),
    "DB_REF_LEGACY": "veraltetes db_ref mit 'database' ({path}) — Konfiguration migrieren",
    "CAPACITY_CHARGE_MISSING": (
        "kein leistungsabhängiges Netzentgelt für {month} im Netzbereich '{area_id}' — Eintrag für diesen Monat ergänzen"
    ),
}


class TaredLoadError(ValueError):
    """A coded Earnie-TarEd error with a German message (``code``/``params`` kept for tests and logs)."""

    def __init__(self, source: str, exc: api.TaredError) -> None:
        self.code = str(exc.code)
        self.params: dict[str, Any] = dict(exc.params)
        template = _MESSAGES_DE.get(self.code)
        try:
            detail = template.format(**self.params) if template else str(exc)
        except (KeyError, IndexError):
            detail = str(exc)
        super().__init__(f"{source}: {detail} (Earnie-TarEd {self.code}).")

    def __reduce__(self):
        # Worker processes hand the error back through pickle; the default would replay __init__ with the
        # finished message alone and fail, hiding the real cause behind a BrokenProcessPool.
        return (_restore_load_error, (self.args[0], self.code, self.params))


def _restore_load_error(message: str, code: str, params: dict[str, Any]) -> "TaredLoadError":
    error = TaredLoadError.__new__(TaredLoadError)
    ValueError.__init__(error, message)
    error.code = code
    error.params = dict(params)
    return error


def load_tariff_set(tariffs_path: str, user_path: str | None = None) -> api.TariffSet:
    """Catalog and optional user file as one Earnie-TarEd set (missing user file = no user tariffs)."""
    source = "tariffs.json" if user_path is None else "tariffs.json / user_tariffs.json"
    try:
        return api.load_tariffs(
            Path(tariffs_path), Path(user_path) if user_path else None
        )
    except api.TaredError as exc:
        raise TaredLoadError(source, exc) from exc


def load_user_tariff_set(user_path: str) -> api.TariffSet:
    """Only the user file, strictly checked by Earnie-TarEd (prefix, unknown fields, duplicates)."""
    try:
        return api.load_tariffs(None, Path(user_path))
    except api.TaredError as exc:
        raise TaredLoadError(f"user_tariffs.json ({user_path})", exc) from exc


def load_grid_fees(grid_fees_path: str, user_path: str | None = None) -> api.GridFeeCatalog:
    """Catalog and optional user grid areas as one view (missing user file = no user areas)."""
    source = "grid_fees.json" if user_path is None else "grid_fees.json / user_grid_fees.json"
    try:
        return api.load_grid_fees(Path(grid_fees_path), Path(user_path) if user_path else None)
    except api.TaredError as exc:
        raise TaredLoadError(f"{source} ({grid_fees_path})", exc) from exc


def flat_user_grid_area(
    area_id: str, base_cent_kwh: float, *, label: str, land: str | None
) -> dict:
    """One own work price for both metering types, no rules (Earnie-TarEd shape)."""
    return api.flat_user_grid_area(area_id, float(base_cent_kwh), label=label, land=land or None)


def save_user_grid_area(user_path: str, area: dict) -> None:
    """Add or replace one area in ``user_grid_fees.json``; the file stays unchanged on error."""
    try:
        api.save_user_grid_area(Path(user_path), area)
    except api.TaredError as exc:
        raise TaredLoadError(f"user_grid_fees.json ({user_path})", exc) from exc


def user_grid_area_id(profile_id: str) -> str:
    """ID of the own grid area of one house profile (*Eigener Arbeitspreis*)."""
    return f"{api.USER_PREFIX}{profile_id}"


# --- Tariff-track migration (Earnie-TarEd P2, wrapped by tf1.tariff_format) -------------

TARED_TARIFF_FORMAT = api.TARIFF_FORMAT
TARED_TARIFF_TRACK_FILES = tuple(api.TARIFF_TRACK_FILES)
STANDARD_VAT_PERCENT = dict(api.STANDARD_VAT_PERCENT)


def plan_tariff_migration(
    docs: dict[str, dict],
    *,
    user_grid_areas: tuple[dict, ...] = (),
    grid_fee_area: str | None = None,
) -> api.MigrationPlan:
    """Pure: what Earnie-TarEd's migration would change, its questions and blockers."""
    return api.plan_migration(
        docs, user_grid_areas=user_grid_areas, grid_fee_area=grid_fee_area
    )


def migrate_tariff_files(
    docs: dict[str, dict],
    answers: dict[str, Any],
    *,
    user_grid_areas: tuple[dict, ...] = (),
    grid_fee_area: str | None = None,
) -> api.MigrationResult:
    """Pure: tariff-track files brought to the current ``tariff_format``."""
    try:
        return api.migrate(
            docs, answers, user_grid_areas=user_grid_areas, grid_fee_area=grid_fee_area
        )
    except api.TaredError as exc:
        raise TaredLoadError("Tarif-Migration", exc) from exc


def migration_blocker_de(blocker: api.MigrationBlocker) -> str:
    """German text of one Earnie-TarEd migration blocker (file + coded message)."""
    code = str(blocker.code)
    template = _MESSAGES_DE.get(code)
    try:
        detail = template.format(**dict(blocker.params)) if template else blocker.message
    except (KeyError, IndexError):
        detail = blocker.message
    source = blocker.file or "Tarifdateien"
    return f"{source}: {detail} (Earnie-TarEd {code})."


def profile_timezone(profile: dict) -> str:
    """Same rule as the scenario resolution: explicit ``timezone_name``, else by country."""
    explicit = str(profile.get("timezone_name", "") or "").strip()
    return explicit or timezone_for_land(profile.get("land", "AT"))


def pricing_context_for_profile(profile_id: str, profile: dict) -> api.PricingContext:
    """Earnie-TarEd pricing context of one house profile; an unknown region is an error."""
    region = str(profile.get("region", "") or "").strip() or None
    land = str(profile.get("land", "") or "").strip() or None
    try:
        return api.pricing_context(profile_timezone(profile), land, region)
    except api.TaredError as exc:
        raise TaredLoadError(f"Hausprofil '{profile_id}'", exc) from exc


def holiday_regions(land: str) -> list[str]:
    """Region codes (Bundesland/Kanton) of the holiday calendar for ``land``."""
    try:
        return sorted(holidays_lib.country_holidays(land).subdivisions)
    except NotImplementedError:
        return []


def region_label(land: str, code: str) -> str:
    if not code:
        return "– keine –"
    if land == "AT" and code in AT_STATES:
        return f"{code} – {AT_STATES[code]}"
    return code


def collect_tared_load_errors(
    *,
    tariffs_path: str,
    user_tariffs_path: str | None = None,
    grid_fees_path: str | None = None,
    user_grid_fees_path: str | None = None,
    profiles: dict[str, dict] | None = None,
) -> list[str]:
    """All files and profile contexts through Earnie-TarEd; one German message per problem."""
    errors: list[str] = []
    try:
        load_tariff_set(tariffs_path, _existing_file(user_tariffs_path))
    except TaredLoadError as exc:
        errors.append(str(exc))
    grid_catalog: api.GridFeeCatalog | None = None
    if _existing_file(grid_fees_path):
        try:
            grid_catalog = load_grid_fees(grid_fees_path, _existing_file(user_grid_fees_path))
        except TaredLoadError as exc:
            errors.append(str(exc))
    for profile_id, profile in (profiles or {}).items():
        if isinstance(profile, dict):
            errors.extend(_profile_load_errors(str(profile_id), profile, grid_catalog))
    return errors


def _existing_file(path: str | None) -> str | None:
    """``path`` when it names an existing file, else None (optional user files)."""
    return path if path and os.path.isfile(path) else None


def _profile_load_errors(
    profile_id: str, profile: dict, grid_catalog: api.GridFeeCatalog | None
) -> list[str]:
    errors: list[str] = []
    try:
        pricing_context_for_profile(profile_id, profile)
    except TaredLoadError as exc:
        errors.append(str(exc))
    if grid_catalog is not None:
        try:
            profile_grid_fee(profile_id, profile, grid_catalog)
        except TaredLoadError as exc:
            errors.append(str(exc))
    return errors


def grid_area_view(grid_fees_path: str) -> dict[str, Any]:
    """Grid areas of catalog plus user file for selection lists: ``{"areas": {id: {...}}}``.

    Each area carries ``label``, ``land``, ``regions`` (empty = whole land),
    ``base_cent_kwh`` (by metering) and ``rule_set``.
    """
    catalog = cached_grid_fees(grid_fees_path)
    return {
        "areas": {
            area_id: {
                "label": area.label,
                "land": area.land,
                "regions": list(area.regions),
                "base_cent_kwh": dict(area.base_cent_kwh),
                "rule_set": area.rule_set,
            }
            for area_id, area in catalog.areas.items()
        }
    }


def area_in_region(area: dict, land: str, region: str) -> bool:
    """Area (from ``grid_area_view``) lies in ``region`` of ``land``; without ``regions`` it covers the whole land."""
    return area["land"] == land and (not area["regions"] or region in area["regions"])


def region_grid_area(areas: dict[str, dict], land: str, region: str) -> str | None:
    """The one area whose ``regions`` name ``region`` of ``land``; ``None`` for zero or several.

    Areas without ``regions`` (user areas, unnarrowed catalog areas) do not count: they are
    not tied to the region, so they never make a region unambiguous.
    """
    matches = [
        area_id
        for area_id, area in areas.items()
        if area["land"] == land and region in area["regions"]
    ]
    return matches[0] if len(matches) == 1 else None


def profile_grid_fee(profile_id: str, profile: dict, catalog: api.GridFeeCatalog) -> api.GridFee:
    """``netznutzung`` of one house profile resolved against catalog plus user areas."""
    try:
        config = api.parse_grid_fee_config(profile.get("netznutzung"))
        return api.resolve_grid_fee(config, catalog)
    except api.TaredError as exc:
        raise TaredLoadError(f"Hausprofil '{profile_id}' (netznutzung)", exc) from exc


def capacity_charge_for_month(fee: api.GridFee, month: date) -> api.CapacityCharge | None:
    """Capacity charge in effect in the calendar month of ``month``; ``None`` before the first entry starts."""
    try:
        return api.charge_for_month(fee.capacity, month, fee.area_id)
    except api.TaredError as exc:
        raise TaredLoadError(f"Netzbereich '{fee.area_id}'", exc) from exc


def capacity_charge_net_eur(charge: api.CapacityCharge, peak_kw: float) -> float:
    """Net EUR of one month for a month peak of ``peak_kw``, minimum and bands applied by Earnie-TarEd."""
    try:
        return float(api.capacity_charge_eur(charge, peak_kw))
    except api.TaredError as exc:
        raise TaredLoadError(f"Leistungsabhängiges Netzentgelt '{charge.id}'", exc) from exc


def host_house_for_profile(profile_id: str, profile: dict, grid_fees_path: str):
    """House facts of one profile for the embedded Earnie-TarEd editor (P7 D4); read-only there."""
    from tared.ui.config import HostHouse

    from house_config.netznutzung import ASSUMED_METER_CAPABILITIES

    label = str(profile.get("label") or profile_id)
    return HostHouse(
        context=pricing_context_for_profile(profile_id, profile),
        grid_fee=profile_grid_fee(profile_id, profile, cached_grid_fees(grid_fees_path)),
        capabilities=ASSUMED_METER_CAPABILITIES,
        description=f"Hausprofil „{label}“",
    )


# --- Slot prices (Earnie-TarEd P3a) --------------------------------------------------------

IMPORT = api.IMPORT
EXPORT = api.EXPORT
PricePoint = api.PricePoint
PriceResult = api.PriceResult


def _mtime_ns(path: str | None) -> int | None:
    if not path or not os.path.isfile(path):
        return None
    return os.stat(path).st_mtime_ns


@lru_cache(maxsize=8)
def _tariff_set_cached(
    tariffs_path: str, user_path: str, _mtime: int | None, _user_mtime: int | None
) -> api.TariffSet:
    return load_tariff_set(tariffs_path, user_path if _user_mtime is not None else None)


@lru_cache(maxsize=8)
def _grid_fees_cached(
    grid_fees_path: str, user_path: str, _mtime: int | None, _user_mtime: int | None
) -> api.GridFeeCatalog:
    return load_grid_fees(grid_fees_path, user_path if _user_mtime is not None else None)


def cached_tariff_set(tariffs_path: str) -> api.TariffSet:
    """Catalog plus ``user_tariffs.json`` next to it; reloaded when either file changes."""
    from runtime_store.persist_paths import user_tariffs_path_for

    user_path = user_tariffs_path_for(tariffs_path)
    return _tariff_set_cached(
        tariffs_path, user_path, _mtime_ns(tariffs_path), _mtime_ns(user_path)
    )


def cached_grid_fees(grid_fees_path: str) -> api.GridFeeCatalog:
    """Grid catalog plus ``user_grid_fees.json`` next to it; reloaded when either file changes."""
    from runtime_store.persist_paths import user_grid_fees_path_for

    user_path = user_grid_fees_path_for(grid_fees_path)
    return _grid_fees_cached(
        grid_fees_path, user_path, _mtime_ns(grid_fees_path), _mtime_ns(user_path)
    )


USER_FIXED_ID = "__user_fixed__"


def synthetic_fixed_tariff(
    direction: str, cent: float, *, vat_percent: float, land: str | None
) -> api.Tariff:
    """*Eigener Festpreis* (scenario shortcut, no tariff file) as an Earnie-TarEd tariff.

    Gross price as entered; import carries the land's VAT rate (VAT on the net grid fee),
    export ``vat_percent`` 0 — the same values Earnie's own synthetic specs use.
    """
    raw: dict[str, Any] = {
        "id": USER_FIXED_ID,
        "label": "Eigener Festpreis",
        "supplier_id": "user",
        "prices_include_vat": True,
        "vat_percent": float(vat_percent),
    }
    if land:
        raw["land"] = land
    if direction == IMPORT:
        raw.update(type="fixed_cent", fix_cent_kwh=float(cent))
    else:
        raw.update(type="fixed", k_push_cent=float(cent))
    try:
        return api.parse_tariff(raw, direction)
    except api.TaredError as exc:
        raise TaredLoadError("Eigener Festpreis", exc) from exc


def tariff_by_id(tariff_set: api.TariffSet, direction: str, tariff_id: str) -> api.Tariff:
    """One tariff of the set; an unknown ID is an error."""
    try:
        return tariff_set.get(direction, tariff_id)
    except api.TaredError as exc:
        raise TaredLoadError(f"Tarif '{tariff_id}' ({direction})", exc) from exc


def needs_exchange_rate(tariff: api.Tariff) -> bool:
    """A franc tariff on market prices, in any of its versions: every market source delivers EUR."""
    return tariff.any_version_uses_market_price and tariff.price_currency == "CHF"


def exchange_rates(
    tariff: api.Tariff, ctx: api.PricingContext, start: datetime, end: datetime, cache_dir: Path
) -> Mapping[tuple[int, int], float] | None:
    """CHF per EUR by month for ``[start, end)``; ``None`` for a tariff that needs no rate."""
    if not needs_exchange_rate(tariff):
        return None
    try:
        return api.exchange_rates(start, end, cache_dir, ctx.tz).rates
    except api.TaredError as exc:
        raise TaredLoadError(f"Wechselkurs EUR/CHF für Tarif '{tariff.id}'", exc) from exc


def price_series(
    tariff: api.Tariff,
    ctx: api.PricingContext,
    start: datetime,
    end: datetime,
    *,
    market: Mapping[datetime, float] | None,
    grid_fee: api.GridFee | None,
    rates: Mapping[tuple[int, int], float] | None = None,
) -> api.PriceSeries:
    """15-min prices for ``[start, end)``; a missing market or month price is an error."""
    try:
        return api.tariff_price_series(
            tariff, ctx, start, end, resolution_min=15, market=market, grid_fee=grid_fee,
            exchange_rates=rates,
        )
    except api.TaredError as exc:
        raise TaredLoadError(f"Preisreihe Tarif '{tariff.id}'", exc) from exc


def evaluate_slot(
    tariff: api.Tariff,
    slot: datetime,
    ctx: api.PricingContext,
    *,
    epex_cent: float | None,
    grid_fee: api.GridFee | None,
    rates: Mapping[tuple[int, int], float] | None = None,
) -> api.PriceResult:
    """One slot with the intermediate steps (no hourly averaging; used for diff reports)."""
    try:
        return api.evaluate(tariff, slot, ctx, epex_cent, grid_fee, exchange_rates=rates)
    except api.TaredError as exc:
        raise TaredLoadError(f"Preis Tarif '{tariff.id}'", exc) from exc


def market_zone(land: str) -> str:
    """Bidding zone of a country (``AT``, ``DE-LU``, ``CH``); an unknown country is an error."""
    try:
        return api.market_zone(str(land or "").strip().upper())
    except api.TaredError as exc:
        raise TaredLoadError(f"Marktgebiet für Land {land!r}", exc) from exc


def tariff_info(tariff: api.Tariff) -> dict[str, Any]:
    """Catalog parameters of one Earnie-TarEd tariff as a plain dict (``_import_tariff_spec`` /
    ``_export_tariff_spec`` since P3b).

    For display, monthly fees and fingerprints only; no Earnie code prices from it (prices
    come from :mod:`data.tared_slot_prices`). Optional fields appear only when the tariff
    has them, as in the tariff file.
    """
    info: dict[str, Any] = {
        "id": tariff.id,
        "label": tariff.label,
        "type": tariff.type,
        "supplier_id": tariff.supplier_id,
        "settlement_fee_cent_kwh": tariff.settlement_fee_cent_kwh,
        "markup_percent": tariff.markup_percent,
        "prices_include_vat": tariff.prices_include_vat,
        "vat_percent": tariff.vat_percent,
        "settlement_mtu": tariff.settlement_mtu,
    }
    if tariff.land:
        info["land"] = tariff.land
    if tariff.currency:
        info["currency"] = tariff.currency
    if tariff.fix_cent_kwh is not None:
        info["fix_cent_kwh"] = tariff.fix_cent_kwh
    if tariff.k_push_cent is not None:
        info["k_push_cent"] = tariff.k_push_cent
    if tariff.is_spot and tariff.direction == EXPORT:
        info["feed_in_fee_factor"] = tariff.feed_in_fee_factor
        info["feed_in_fix_cent"] = tariff.feed_in_fix_cent
    if tariff.monthly_rates:
        info["monthly_rates"] = tuple(
            (year, month, cent) for (year, month), cent in sorted(tariff.monthly_rates.items())
        )
    if tariff.rules:
        info["rules"] = tuple(rule.id for rule in tariff.rules)
    info.update(tariff.fees)
    return info


def warning_text(warning: api.TaredWarning) -> str:
    """Code plus params of one Earnie-TarEd warning, for logs and reports."""
    params = ", ".join(f"{key}={value}" for key, value in sorted(dict(warning.params).items()))
    return f"{warning.code}({params})" if params else str(warning.code)
