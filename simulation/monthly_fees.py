"""Scenario Explorer fixed standing charges (post-aggregation only)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class GridFixedPart:
    """One fixed yearly amount of the grid area."""

    label: str
    net_eur_year: float
    gross_monthly_eur: float  # [EUR/month], with the import tariff's VAT


@dataclass(frozen=True)
class ScenarioFeeBreakdown:
    """Fixed fees [EUR/month] of one SE result scenario."""

    supplier_monthly_eur: float = 0.0
    grid_monthly_eur: float = 0.0  # [EUR/month], the grid area's fixed amounts; mean with ``grid_by_month``
    metering_monthly_eur: float = 0.0
    other_monthly_eur: float = 0.0
    grid_by_month: dict[str, float] = field(default_factory=dict)  # YYYY-MM → [EUR], with validity versions only

    @property
    def total_monthly_eur(self) -> float:
        return float(
            self.supplier_monthly_eur
            + self.grid_monthly_eur
            + self.metering_monthly_eur
            + self.other_monthly_eur
        )

    def grid_eur(self, months: Sequence[str]) -> float:
        """The grid area's fixed amounts [EUR] of these months (YYYY-MM)."""
        if not self.grid_by_month:
            return self.grid_monthly_eur * len(months)
        missing = [month for month in months if month not in self.grid_by_month]
        if missing:
            raise ValueError(f"Feste Netzbeträge fehlen für {', '.join(missing)}.")
        return sum(self.grid_by_month[month] for month in months)

    def total_eur(self, months: Sequence[str]) -> float:
        """All fixed fees [EUR] of these months (YYYY-MM)."""
        if not self.grid_by_month:
            return self.total_monthly_eur * len(months)
        others = self.supplier_monthly_eur + self.metering_monthly_eur + self.other_monthly_eur
        return others * len(months) + self.grid_eur(months)

    @property
    def total_by_month(self) -> dict[str, float]:
        """YYYY-MM → all fixed fees [EUR]; empty when every month costs ``total_monthly_eur``."""
        return {month: self.total_eur([month]) for month in self.grid_by_month}

    def as_dict(self) -> dict[str, float]:
        payload = asdict(self)
        del payload["grid_by_month"]
        payload["total_monthly_eur"] = self.total_monthly_eur
        return {key: float(value) for key, value in payload.items()}


_HOUSEHOLD_FEE_KEYS = (
    ("metering_monthly_fee_eur", "metering_monthly_eur"),
    ("other_monthly_fee_eur", "other_monthly_eur"),
)


def _fee_from_spec(spec: dict | None, key: str = "monthly_fee_eur") -> float:
    if not isinstance(spec, dict):
        return 0.0
    raw = spec.get(key)
    if raw is None:
        return 0.0
    fee = float(raw)
    if not fee:
        return 0.0
    include_vat = spec.get("prices_include_vat")
    vat = spec.get("vat_percent")
    if include_vat is None or (not include_vat and vat is None):
        tariff_id = str(spec.get("id") or "?").strip() or "?"
        raise ValueError(
            f"Tarif '{tariff_id}': prices_include_vat oder vat_percent fehlt für {key}."
        )
    return fee if include_vat else fee * (1.0 + float(vat) / 100.0)


def _require_supplier_id(spec: dict) -> str:
    sid = str(spec.get("supplier_id") or "").strip()
    if not sid:
        tariff_id = str(spec.get("id") or "?").strip() or "?"
        raise ValueError(
            f"Tarif '{tariff_id}': supplier_id fehlt für Monatsgebühr-Aggregation."
        )
    return sid


def _household_fee_from_specs(
    import_spec: dict | None,
    export_spec: dict | None,
    key: str,
) -> float:
    import_fee = _fee_from_spec(import_spec, key)
    if import_fee or (
        isinstance(import_spec, dict) and import_spec.get(key) is not None
    ):
        return import_fee
    return _fee_from_spec(export_spec, key)


def monthly_fee_eur_from_specs(
    import_spec: dict | None,
    export_spec: dict | None,
) -> float:
    """Fixed fees [EUR/month] of the tariffs (supplier + household), without the grid area's."""
    return fee_breakdown_from_specs(import_spec, export_spec).total_monthly_eur


def fee_breakdown_from_specs(
    import_spec: dict | None,
    export_spec: dict | None,
) -> ScenarioFeeBreakdown:
    """Fixed fees [EUR/month] of the tariffs only, gross."""
    by_supplier: dict[str, float] = {}
    for spec in (import_spec, export_spec):
        if not isinstance(spec, dict) or not spec:
            continue
        sid = _require_supplier_id(spec)
        fee = _fee_from_spec(spec, "monthly_fee_eur")
        prev = by_supplier.get(sid)
        by_supplier[sid] = fee if prev is None else max(prev, fee)
    household: dict[str, float] = {}
    for catalog_key, attr in _HOUSEHOLD_FEE_KEYS:
        household[attr] = _household_fee_from_specs(import_spec, export_spec, catalog_key)
    return ScenarioFeeBreakdown(
        supplier_monthly_eur=float(sum(by_supplier.values())),
        metering_monthly_eur=household["metering_monthly_eur"],
        other_monthly_eur=household["other_monthly_eur"],
    )


def monthly_fee_eur_from_params(params: dict | None) -> float:
    """Fixed fees [EUR/month] from resolved scenario params."""
    return fee_breakdown_from_params(params).total_monthly_eur


def fixed_parts_of(fee: Any, ref: dict) -> tuple[GridFixedPart, ...]:
    """Fixed amounts of one validity version, with the VAT of the reference's import tariff."""
    from data.tared_slot_prices import tariff
    from house_config.tared_tariffs import IMPORT

    if not fee.fixed:
        return ()
    factor = 1.0 + float(tariff(ref, IMPORT).vat_percent) / 100.0
    return tuple(
        GridFixedPart(part.label, float(part.value), float(part.value) / 12.0 * factor)
        for part in fee.fixed
    )


def _grid_fixed_eur(params: dict, months: Sequence[str]) -> tuple[float, dict[str, float]]:
    from data.tared_slot_prices import TARED_PRICING_KEY, grid_fee
    from house_config.tared_tariffs import grid_fee_on

    ref = params.get(TARED_PRICING_KEY)
    fee = grid_fee(ref) if isinstance(ref, dict) else None
    if fee is None:
        return 0.0, {}
    if not fee.periods:
        return sum(part.gross_monthly_eur for part in fixed_parts_of(fee, ref)), {}
    if not months:
        raise ValueError(
            f"Netzbereich '{fee.area_id}' hat Preise mit Stichtag: "
            "Feste Netzbeträge brauchen die Monate der Auswertung."
        )
    by_month = {
        month: sum(
            part.gross_monthly_eur
            for part in fixed_parts_of(grid_fee_on(fee, date.fromisoformat(f"{month}-01")), ref)
        )
        for month in months
    }
    return sum(by_month.values()) / len(by_month), by_month


def _can_export(params: dict) -> bool:
    return bool(
        float(params.get("pv_kwp") or 0.0) > 0.0
        or params.get("_planning_pv_systems")
        or params.get("use_imported_pv")
        or float(params.get("battery_capacity_kwh") or 0.0) > 0.0
        or params.get("_planning_batteries")
    )


def _export_spec_for_fees(params: dict) -> dict | None:
    spec = params.get("_export_tariff_spec")
    if not isinstance(spec, dict) or not spec or _can_export(params):
        return spec
    return {**spec, "monthly_fee_eur": 0.0}


def fee_breakdown_from_params(
    params: dict | None, months: Sequence[str] = ()
) -> ScenarioFeeBreakdown:
    """Fixed fees of resolved scenario params; ``months`` (YYYY-MM) are needed for a grid area with validity versions."""
    if not isinstance(params, dict):
        return ScenarioFeeBreakdown()
    grid_monthly, grid_by_month = _grid_fixed_eur(params, months)
    return replace(
        fee_breakdown_from_specs(
            params.get("_import_tariff_spec"),
            _export_spec_for_fees(params),
        ),
        grid_monthly_eur=grid_monthly,
        grid_by_month=grid_by_month,
    )


def result_months(results: dict[str, pd.DataFrame]) -> list[str]:
    """All calendar months (YYYY-MM) from the first to the last slot of the results."""
    frames = [df for df in results.values() if not df.empty]
    if not frames:
        return []
    first = min(f"{df.index.min():%Y-%m}" for df in frames)
    last = max(f"{df.index.max():%Y-%m}" for df in frames)
    return [str(period) for period in pd.period_range(first, last, freq="M")]


def monthly_fees_by_result_id(
    *,
    scenarios: dict[str, dict],
    historical_params: dict | None,
    historical_id: str,
    extra_ref_specs: list[tuple[str, dict | None, str]] | None = None,
) -> dict[str, float]:
    """SE result ID → total fixed fee [EUR/month]."""
    return {
        sid: breakdown.total_monthly_eur
        for sid, breakdown in fee_breakdowns_by_result_id(
            scenarios=scenarios,
            historical_params=historical_params,
            historical_id=historical_id,
            extra_ref_specs=extra_ref_specs,
        ).items()
    }


def fee_breakdowns_by_result_id(
    *,
    scenarios: dict[str, dict],
    historical_params: dict | None,
    historical_id: str,
    extra_ref_specs: list[tuple[str, dict | None, str]] | None = None,
    months: Sequence[str] = (),
) -> dict[str, ScenarioFeeBreakdown]:
    """Map SE result IDs → fee breakdown."""
    fees: dict[str, ScenarioFeeBreakdown] = {
        historical_id: fee_breakdown_from_params(historical_params, months),
    }
    for scenario_id, params in scenarios.items():
        fees[scenario_id] = fee_breakdown_from_params(params, months)
    for ref_id, params, _label in extra_ref_specs or ():
        fees[ref_id] = fee_breakdown_from_params(params, months)
    return fees
