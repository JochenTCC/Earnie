"""Netznutzung section of the SE invoice markdown (split from se_invoice_markdown)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import pandas as pd
from simulation.capacity_charge import CapacityResult
from simulation.monthly_fees import GridFixedPart, grid_fixed_parts
from simulation.se_invoice_format import (
    _fmt_cent,
    _fmt_eur,
    _fmt_kwh,
)


@dataclass(frozen=True)
class InvoiceGridFee:
    """Grid fee of a scenario as the invoice needs it, resolved by Earnie-TarEd (since P3b)."""

    base_cent_kwh: float
    rule_labels: dict[str, str]  # rule ID → label, in catalog order
    skipped: list[dict[str, str]]  # {"id", "reason"} of rules not applied
    work: Callable[[datetime], tuple[float, str | None]]  # net cent and rule ID per slot
    parts: tuple[tuple[str, float], ...] = ()  # label and net cent of the per-kWh components, in k_act too
    fixed: tuple[GridFixedPart, ...] = ()  # fixed yearly amounts, never in k_act


def _skipped_reason(skipped) -> str:
    if skipped.reason == "status":
        return f"status={skipped.detail}"
    return "kein Viertelstundenzähler"


def _grid_fee_from_params(params: dict | None) -> InvoiceGridFee | None:
    """Grid fee of the scenario's Earnie-TarEd pricing reference (``None`` without ``netznutzung``)."""
    from data.tared_slot_prices import TARED_PRICING_KEY, grid_fee, pricing_context

    if not isinstance(params, dict):
        return None
    ref = params.get(TARED_PRICING_KEY)
    if not isinstance(ref, dict):
        return None
    fee = grid_fee(ref)
    if fee is None:
        return None
    ctx = pricing_context(ref)

    def _work(slot: datetime) -> tuple[float, str | None]:
        return fee.work_cent(ctx.to_local(slot), ctx)

    return InvoiceGridFee(
        base_cent_kwh=float(fee.base_cent_kwh),
        rule_labels={rule.id: rule.label for rule in fee.rules},
        skipped=[{"id": item.rule_id, "reason": _skipped_reason(item)} for item in fee.skipped],
        work=_work,
        parts=tuple((part.label, float(part.value)) for part in fee.components),
        fixed=grid_fixed_parts(params),
    )


def _netznutzung_ap_gross_cent(
    ap_net_cent: float,
    import_spec: dict | None,
) -> float:
    """Arbeitspreis Cent/kWh wie in k_act: netto plus USt laut Bezugstarif.

    The grid fee is always net, so VAT applies whether the supplier price is
    quoted gross (``prices_include_vat``) or net.
    """
    if ap_net_cent <= 0.0:
        return 0.0
    spec = import_spec if isinstance(import_spec, dict) else {}
    vat = float(spec.get("vat_percent", 0.0) or 0.0)
    return float(ap_net_cent) * (1.0 + vat / 100.0)


@dataclass(frozen=True)
class _NetznutzungComponent:
    """Ein Preisbestandteil (Basis oder Zeitregel) des Netz-Arbeitspreises."""

    label: str
    ap_net_cent: float
    import_kwh: float
    eur: float


def _netznutzung_components(
    df: pd.DataFrame,
    *,
    grid_fee: InvoiceGridFee | None,
    import_spec: dict | None,
) -> list[_NetznutzungComponent]:
    """Netzbezug je Slot × (zeitabhängiger) brutto-Arbeitspreis, gruppiert je Regel."""
    if grid_fee is None or df.empty or "import_kwh" not in df.columns:
        return []
    kwh_by_key: dict[str, float] = {}
    eur_by_key: dict[str, float] = {}
    net_by_key: dict[str, float] = {}
    labels: dict[str, str] = {"": "Basis"}
    order: list[str] = [""]
    for rule_id, rule_label in grid_fee.rule_labels.items():
        labels[rule_id] = f"{rule_id} ({rule_label})"
        order.append(rule_id)
    for ts, kwh in df["import_kwh"].fillna(0.0).items():
        kwh = float(kwh)
        if kwh <= 0.0:
            continue
        slot = pd.Timestamp(ts).to_pydatetime()
        net, rule_id = grid_fee.work(slot)
        key = rule_id or ""
        gross = _netznutzung_ap_gross_cent(net, import_spec)
        kwh_by_key[key] = kwh_by_key.get(key, 0.0) + kwh
        eur_by_key[key] = eur_by_key.get(key, 0.0) + kwh * gross / 100.0
        net_by_key[key] = net
    return [
        _NetznutzungComponent(labels[key], net_by_key[key], kwh_by_key[key], eur_by_key[key])
        for key in order
        if key in kwh_by_key
    ]


def _netz_part_lines(
    df: pd.DataFrame,
    *,
    grid_fee: InvoiceGridFee | None,
    import_spec: dict | None,
) -> list[_NetznutzungComponent]:
    """Netzbezug × brutto je kWh-Bestandteil neben dem Arbeitspreis (Netzverlust, Abgaben)."""
    if grid_fee is None or df.empty or "import_kwh" not in df.columns:
        return []
    import_kwh = float(df["import_kwh"].fillna(0.0).clip(lower=0.0).sum())
    return [
        _NetznutzungComponent(
            label,
            cent,
            import_kwh,
            import_kwh * _netznutzung_ap_gross_cent(cent, import_spec) / 100.0,
        )
        for label, cent in grid_fee.parts
    ]


def _netznutzung_section_lines(
    *,
    ap_net_cent: float,
    ap_gross_cent: float,
    import_kwh_year: float,
    netznutzung_ap_eur: float,
    components: list[_NetznutzungComponent],
    parts: list[_NetznutzungComponent],
    fixed: tuple[GridFixedPart, ...],
    skipped: list[dict],
    month_count: int,
    capacity: CapacityResult | None = None,
) -> list[str]:
    """Separate Netznutzung block (Arbeitspreis breakout, per-kWh parts, fixed amounts, capacity)."""
    capacity = capacity or CapacityResult()
    lines = [
        "## Netznutzung",
        "",
        "| Position | Wert |",
        "| --- | ---: |",
        f"| Arbeitspreis netto (Basis) | {_fmt_cent(ap_net_cent)} Cent/kWh |",
        f"| Arbeitspreis in k_act (Basis) | {_fmt_cent(ap_gross_cent)} Cent/kWh |",
        f"| Netzbezug | {_fmt_kwh(import_kwh_year)} |",
        f"| Arbeitspreis (Jahr) | {_fmt_eur(netznutzung_ap_eur)} |",
        "",
    ]
    if len(components) > 1 or any(c.label != "Basis" for c in components):
        lines.extend(
            [
                "| Arbeitspreis nach Zeitfenster | Netzbezug | Cent/kWh netto | Betrag |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for comp in components:
            lines.append(
                f"| {comp.label} | {_fmt_kwh(comp.import_kwh)} | "
                f"{_fmt_cent(comp.ap_net_cent)} | {_fmt_eur(comp.eur)} |"
            )
        lines.append("")
    if parts:
        lines.extend(
            [
                "| Netzverlust und Abgaben | Netzbezug | Cent/kWh netto | Betrag |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for part in parts:
            lines.append(
                f"| {part.label} | {_fmt_kwh(part.import_kwh)} | "
                f"{part.ap_net_cent:.3f} | {_fmt_eur(part.eur)} |"
            )
        lines.append("")
    if fixed:
        lines.extend(
            [
                "| Feste Netzbeträge | Netto je Jahr | Betrag |",
                "| --- | ---: | ---: |",
            ]
        )
        for item in fixed:
            lines.append(
                f"| {item.label} | {_fmt_eur(item.net_eur_year)} | "
                f"{_fmt_eur(item.gross_monthly_eur * month_count)} |"
            )
        lines.append("")
    lines.extend(_capacity_lines(capacity))
    if skipped:
        skipped_text = ", ".join(f"{item['id']} ({item['reason']})" for item in skipped)
        lines.extend([f"Nicht berücksichtigte Regeln: {skipped_text}.", ""])
    lines.extend(
        [
            "Der Arbeitspreis kommt aus dem Hausprofil (`netznutzung`) und dem "
            "Netzentgelt-Katalog, unabhängig vom Lieferantentarif. In der "
            "Jahressumme ist er aus dem Energiebezug herausgerechnet (kein "
            "Doppelzählen). Das gilt auch für Netzverlust und Abgaben je kWh. "
            "Feste Netzbeträge zählen je Kalendermonat mit einem Zwölftel des "
            "Jahresbetrags, mit USt laut Bezugstarif. "
            + (
                "Das leistungsabhängige Netzentgelt zählt je Kalendermonat mit der höchsten "
                "gebuchten Viertelstunde, mit USt laut Bezugstarif."
                if capacity.months
                else "Für diesen Zeitraum gilt im Netzbereich kein leistungsabhängiges Netzentgelt."
            ),
            "",
        ]
    )
    return lines


def _capacity_lines(capacity: CapacityResult) -> list[str]:
    """Month table of the capacity charge, plus entries left out or not convex."""
    lines: list[str] = []
    if capacity.months:
        lines.extend(
            [
                "| Leistungsentgelt | Höchste Viertelstunde | Abgerechnet | Netto | Betrag |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for month in capacity.months:
            lines.append(
                f"| {month.month} | {month.peak_kw:.2f} kW | {month.billed_kw:.2f} kW | "
                f"{_fmt_eur(month.net_eur)} | {_fmt_eur(month.gross_eur)} |"
            )
        lines.append("")
    if capacity.skipped:
        text = ", ".join(f"{cid} (status={status})" for cid, status in capacity.skipped.items())
        lines.extend([f"Nicht berücksichtigtes leistungsabhängiges Netzentgelt: {text}.", ""])
    if capacity.not_convex:
        lines.extend(
            [
                "Leistungsabhängiges Netzentgelt mit fallendem Satz im oberen Band: "
                f"{', '.join(capacity.not_convex)}.",
                "",
            ]
        )
    return lines
