"""Slot prices [ct/kWh] from Earnie-TarEd for Earnie's slot lists."""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from data.price_capture import note_series
from house_config import tared_tariffs as eb

logger = logging.getLogger(__name__)

TARED_PRICING_KEY = "_tared_pricing"
_SLOT = timedelta(minutes=15)
_LOGGED_WARNINGS: set[tuple[str, str]] = set()

# local tz-aware slot starts -> market prices [ct/kWh]
MarketFor = Callable[[list[datetime]], Sequence[float | None]]


def _user_fixed_prices(
    import_tariff_id: str | None,
    export_tariff_id: str | None,
    user_fixed: dict[str, dict[str, float]] | None,
) -> dict[str, dict[str, float]]:
    fixed: dict[str, dict[str, float]] = {}
    for direction, tariff_id in ((eb.IMPORT, import_tariff_id), (eb.EXPORT, export_tariff_id)):
        if str(tariff_id or "").strip() != eb.USER_FIXED_ID:
            continue
        values = (user_fixed or {}).get(direction)
        if not values or "cent" not in values or "vat_percent" not in values:
            raise ValueError(
                f"Earnie-TarEd-Preisreferenz: Eigener Festpreis ({direction}) ohne cent/vat_percent."
            )
        fixed[direction] = {"cent": float(values["cent"]), "vat_percent": float(values["vat_percent"])}
    return fixed


def pricing_reference(
    *,
    tariffs_path: str,
    grid_fees_path: str | None,
    import_tariff_id: str | None,
    export_tariff_id: str | None,
    timezone_name: str,
    profile: dict | None,
    user_fixed: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Pricing reference dict: tariff and grid files, tariff IDs, location, fixed prices."""
    fixed = _user_fixed_prices(import_tariff_id, export_tariff_id, user_fixed)
    profile = profile if isinstance(profile, dict) else {}
    netznutzung = profile.get("netznutzung")
    return {
        "tariffs_path": str(tariffs_path),
        "grid_fees_path": str(grid_fees_path) if grid_fees_path else None,
        "import_tariff_id": str(import_tariff_id).strip() if import_tariff_id else None,
        "export_tariff_id": str(export_tariff_id).strip() if export_tariff_id else None,
        "timezone_name": str(timezone_name),
        "land": str(profile.get("land", "") or "").strip() or None,
        "region": str(profile.get("region", "") or "").strip() or None,
        "netznutzung": dict(netznutzung) if isinstance(netznutzung, dict) else None,
        "user_fixed": fixed,
    }


def require_pricing_reference(source: dict | None, *, where: str) -> dict[str, Any]:
    """The pricing reference of resolved settings; raises ValueError when missing."""
    ref = (source or {}).get(TARED_PRICING_KEY) if isinstance(source, dict) else None
    if not isinstance(ref, dict):
        raise ValueError(
            f"{where} hat keine Earnie-TarEd-Preisreferenz ({TARED_PRICING_KEY}); "
            "Einstellungen wurden ohne Szenario-Auflösung gebaut."
        )
    return ref


def pricing_context(ref: dict[str, Any]) -> Any:
    return eb.pricing_context_for_profile(
        "Preisreferenz",
        {"timezone_name": ref["timezone_name"], "land": ref["land"], "region": ref["region"]},
    )


def grid_fee(ref: dict[str, Any]) -> Any:
    """Resolved Earnie-TarEd ``GridFee`` of the reference; ``None`` without ``netznutzung``."""
    if ref.get("netznutzung") is None:
        return None
    if not ref.get("grid_fees_path"):
        raise ValueError("Earnie-TarEd-Preisreferenz: netznutzung gesetzt, aber kein grid_fees_path.")
    catalog = eb.cached_grid_fees(ref["grid_fees_path"])
    return eb.profile_grid_fee("Preisreferenz", {"netznutzung": ref["netznutzung"]}, catalog)


def tariff(ref: dict[str, Any], direction: str) -> Any:
    """Earnie-TarEd ``Tariff`` of one direction (catalog / user file, or *Eigener Festpreis*)."""
    key = "import_tariff_id" if direction == eb.IMPORT else "export_tariff_id"
    tariff_id = ref.get(key)
    if not tariff_id:
        raise ValueError(f"Earnie-TarEd-Preisreferenz: {key} fehlt.")
    if tariff_id == eb.USER_FIXED_ID:
        values = ref["user_fixed"][direction]
        return eb.synthetic_fixed_tariff(
            direction, values["cent"], vat_percent=values["vat_percent"], land=ref["land"]
        )
    return eb.tariff_by_id(eb.cached_tariff_set(ref["tariffs_path"]), direction, tariff_id)


def _runs(utc_slots: Sequence[datetime]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = 0
    for index in range(1, len(utc_slots) + 1):
        if index == len(utc_slots) or utc_slots[index] - utc_slots[index - 1] != _SLOT:
            runs.append((start, index))
            start = index
    return runs


def _exchange_rates(tariff_obj: Any, ctx: Any, start: datetime, end: datetime) -> Any:
    if not eb.needs_exchange_rate(tariff_obj):
        return None
    from data.tared_market_range import market_cache_dir

    return eb.exchange_rates(tariff_obj, ctx, start, end, market_cache_dir())


def _log_warnings(tariff_id: str, warnings: Sequence[Any]) -> None:
    for warning in warnings:
        text = eb.warning_text(warning)
        if (tariff_id, text) in _LOGGED_WARNINGS:
            continue
        _LOGGED_WARNINGS.add((tariff_id, text))
        logger.warning("Earnie-TarEd-Tarif %s: %s", tariff_id, text)


def _hour_quarters(slot_utc: datetime, ctx: Any) -> list[datetime]:
    hour = ctx.to_local(slot_utc).replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    return [hour + _SLOT * index for index in range(4)]


def market_quarters(tariff_obj: Any, slot_utc: datetime, ctx: Any) -> list[datetime]:
    """UTC quarter hours whose market price the slot is settled with."""
    if tariff_obj.is_spot and tariff_obj.settlement_mtu == "60min":
        return _hour_quarters(slot_utc, ctx)
    return [slot_utc]


def _fill_partial_hours(
    tariff_obj: Any,
    ctx: Any,
    utc_slots: Sequence[datetime],
    market: dict[datetime, float],
    market_for: MarketFor | None,
) -> None:
    if not (tariff_obj.is_spot and tariff_obj.settlement_mtu == "60min"):
        return
    wanted = sorted(
        {quarter for slot in utc_slots for quarter in _hour_quarters(slot, ctx)} - set(utc_slots)
    )
    if not wanted or market_for is None:
        return
    local = [ctx.to_local(quarter) for quarter in wanted]
    values = list(market_for(local))
    if len(values) != len(wanted):
        raise ValueError("market_for muss je angefragtem Slot genau einen Preis liefern.")
    for quarter, value in zip(wanted, values):
        if value is not None:
            market[quarter] = float(value)


def price_points(
    direction: str,
    slot_datetimes: Sequence[datetime],
    epex_values: Sequence[float | None],
    ref: dict[str, Any],
    *,
    market_for: MarketFor | None = None,
    warnings_out: list[str] | None = None,
    rates: Any = None,
) -> list[Any]:
    """Earnie-TarEd ``PricePoint`` per slot, in input order (naive slots = house time)."""
    if len(slot_datetimes) != len(epex_values):
        raise ValueError("slot_datetimes und epex_values müssen gleich lang sein.")
    if not slot_datetimes:
        return []
    ctx = pricing_context(ref)
    tariff_obj = tariff(ref, direction)
    fee = grid_fee(ref) if direction == eb.IMPORT else None
    utc_slots = [ctx.to_local(slot).astimezone(UTC) for slot in slot_datetimes]
    market = {
        slot: float(value)
        for slot, value in zip(utc_slots, epex_values)
        if value is not None
    }
    _fill_partial_hours(tariff_obj, ctx, utc_slots, market, market_for)
    if rates is None:
        rates = _exchange_rates(tariff_obj, ctx, min(utc_slots), max(utc_slots) + _SLOT)
    points: list[Any] = []
    for start, end in _runs(utc_slots):
        series = eb.price_series(
            tariff_obj,
            ctx,
            utc_slots[start],
            utc_slots[end - 1] + _SLOT,
            market=market,
            grid_fee=fee,
            rates=rates,
        )
        _log_warnings(tariff_obj.id, series.warnings)
        if warnings_out is not None:
            warnings_out.extend(eb.warning_text(warning) for warning in series.warnings)
        points.extend(series.points)
    note_series(direction, tariff_obj, ref, points, rates)
    return points


def import_cents(
    slot_datetimes: Sequence[datetime],
    epex_values: Sequence[float | None],
    ref: dict[str, Any],
    *,
    market_for: MarketFor | None = None,
) -> list[float]:
    """``k_act`` per slot [ct/kWh, incl. grid fee and VAT]."""
    points = price_points(
        eb.IMPORT, slot_datetimes, epex_values, ref, market_for=market_for
    )
    return [point.cent for point in points]


def export_cents(
    slot_datetimes: Sequence[datetime],
    epex_values: Sequence[float | None],
    ref: dict[str, Any],
    *,
    market_for: MarketFor | None = None,
) -> list[float]:
    """``k_push_act`` per slot [ct/kWh]."""
    points = price_points(
        eb.EXPORT, slot_datetimes, epex_values, ref, market_for=market_for
    )
    return [point.cent for point in points]


def single_slot_cent(
    direction: str, slot: datetime, epex_cent: float | None, ref: dict[str, Any]
) -> float:
    """Price [ct/kWh] of one slot on its own market price (no hourly mean)."""
    ctx = pricing_context(ref)
    tariff_obj = tariff(ref, direction)
    fee = grid_fee(ref) if direction == eb.IMPORT else None
    slot_utc = ctx.to_local(slot).astimezone(UTC)
    result = eb.evaluate_slot(
        tariff_obj,
        slot_utc,
        ctx,
        epex_cent=None if epex_cent is None else float(epex_cent),
        grid_fee=fee,
        rates=_exchange_rates(tariff_obj, ctx, slot_utc, slot_utc + _SLOT),
    )
    return float(result.cent)


def _read_json_or_empty(path: str | None) -> dict[str, Any]:
    import json
    import os

    if not path or not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8-sig") as handle:
        doc = json.load(handle)
    return doc if isinstance(doc, dict) else {}


def _entries_by_id(items: Any, entry_id: str) -> Any:
    found = [
        item
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and str(item.get("id", "")).strip() == entry_id
    ]
    return found if len(found) > 1 else next(iter(found), None)


def _set_contents(areas: list[Any], docs: list[dict[str, Any]], key: str, section: str) -> Any:
    versions = [
        version
        for entry in areas
        for version in (entry if isinstance(entry, list) else [entry])
        if isinstance(version, dict)
    ]
    set_ids = list(dict.fromkeys(version[key] for version in versions if version.get(key)))
    contents = [[(doc.get(section) or {}).get(set_id) for doc in docs] for set_id in set_ids]
    return contents if len(contents) > 1 else next(iter(contents), None)


def _tariff_digest_parts(ref: dict[str, Any]) -> dict[str, Any]:
    from runtime_store.persist_paths import user_tariffs_path_for

    docs = [
        _read_json_or_empty(ref.get("tariffs_path")),
        _read_json_or_empty(user_tariffs_path_for(ref["tariffs_path"])),
    ]
    parts: dict[str, Any] = {}
    for direction, key, section in (
        (eb.IMPORT, "import_tariff_id", "import_tariffs"),
        (eb.EXPORT, "export_tariff_id", "export_tariffs"),
    ):
        tariff_id = ref.get(key)
        if not tariff_id or tariff_id == eb.USER_FIXED_ID:
            continue
        parts[key] = [_entries_by_id(doc.get(section), tariff_id) for doc in docs]
        if any(parts[key]) and eb.needs_exchange_rate(tariff(ref, direction)):
            parts[f"{key}_market"] = "EUR converted to CHF"
    return parts


def pricing_digest(ref: dict[str, Any]) -> str:
    """SHA-256 hex digest of the pricing reference and its tariff and grid entries."""
    import hashlib
    import json

    from runtime_store.persist_paths import user_grid_fees_path_for

    payload: dict[str, Any] = {
        "ref": {k: v for k, v in ref.items() if k not in ("tariffs_path", "grid_fees_path")}
    }
    payload.update(_tariff_digest_parts(ref))
    area_id = (ref.get("netznutzung") or {}).get("area_id")
    if area_id and ref.get("grid_fees_path"):
        grid_docs = [
            _read_json_or_empty(ref["grid_fees_path"]),
            _read_json_or_empty(user_grid_fees_path_for(ref["grid_fees_path"])),
        ]
        areas = [_entries_by_id(doc.get("areas"), area_id) for doc in grid_docs]
        payload["grid_area"] = areas
        for key, section in (("rule_set", "rule_sets"), ("levy_set", "levy_sets")):
            contents = _set_contents(areas, grid_docs, key, section)
            if contents:
                payload[key] = contents
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
