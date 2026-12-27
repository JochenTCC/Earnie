"""Netznutzung section of the SE invoice markdown."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime

import pandas as pd
from simulation.capacity_charge import CapacityResult
from simulation.monthly_fees import GridFixedPart, fixed_parts_of
from simulation.se_invoice_format import (
    _fmt_cent,
    _fmt_eur,
    _fmt_kwh,
    _month_keys,
)


@dataclass(frozen=True)
class InvoiceGridVersion:
    """Grid prices of one validity period."""

    base_cent_kwh: float
    parts: tuple[tuple[str, float], ...] = ()  # (label, net [ct/kWh]) of the per-kWh components
    fixed: tuple[GridFixedPart, ...] = ()  # fixed yearly amounts
    skipped: tuple[dict[str, str], ...] = ()  # {id, reason} of rules not applied
    valid_from: date | None = None
    valid_to: date | None = None

    def covers(self, month: str) -> bool:
        day = date.fromisoformat(f"{month}-01")
        return (self.valid_from is None or self.valid_from <= day) and (
            self.valid_to is None or day <= self.valid_to
        )

    @property
    def period_label(self) -> str:
        if self.valid_from is None and self.valid_to is None:
            return ""
        if self.valid_from is None:
            return f"bis {self.valid_to:%d.%m.%Y}"
        if self.valid_to is None:
            return f"ab {self.valid_from:%d.%m.%Y}"
        return f"{self.valid_from:%d.%m.%Y}–{self.valid_to:%d.%m.%Y}"


@dataclass(frozen=True)
class UsedGridVersion:
    """A validity period with the invoice months it covers; ``suffix`` names it when there are several."""

    version: InvoiceGridVersion
    months: tuple[str, ...]
    suffix: str = ""


@dataclass(frozen=True)
class InvoiceGridFee:
    """Grid fee of a scenario as the invoice needs it, resolved by Earnie-TarEd."""

    base_cent_kwh: float
    rule_labels: dict[str, str]  # rule ID → label, in catalog order
    skipped: list[dict[str, str]]  # {id, reason} of rules not applied
    work: Callable[[datetime], tuple[float, str | None]]  # slot → (net [ct/kWh], rule ID)
    parts: tuple[tuple[str, float], ...] = ()  # (label, net [ct/kWh]) of the per-kWh components
    fixed: tuple[GridFixedPart, ...] = ()  # fixed yearly amounts
    versions: tuple[InvoiceGridVersion, ...] = ()  # validity periods in date order; they replace the values above

    def used_in(self, months: list[str]) -> tuple[UsedGridVersion, ...]:
        """The validity periods of these months (YYYY-MM); a month without one raises."""
        versions = self.versions or (
            InvoiceGridVersion(self.base_cent_kwh, self.parts, self.fixed, tuple(self.skipped)),
        )
        missing = [month for month in months if not any(item.covers(month) for item in versions)]
        if missing:
            raise ValueError(f"Netzbereich ohne gültige Preise in {', '.join(missing)}.")
        used = [
            UsedGridVersion(item, covered)
            for item in versions
            if (covered := tuple(month for month in months if item.covers(month))) or len(versions) == 1
        ]
        if len(used) < 2:
            return tuple(used)
        return tuple(replace(item, suffix=f" ({item.version.period_label})") for item in used)


def _skipped_reason(skipped) -> str:
    if skipped.reason == "status":
        return f"status={skipped.detail}"
    return "kein Viertelstundenzähler"


def _invoice_version(fee, ref: dict) -> InvoiceGridVersion:
    return InvoiceGridVersion(
        base_cent_kwh=float(fee.base_cent_kwh),
        parts=tuple((part.label, float(part.value)) for part in fee.components),
        fixed=fixed_parts_of(fee, ref),
        skipped=tuple({"id": item.rule_id, "reason": _skipped_reason(item)} for item in fee.skipped),
        valid_from=fee.valid_from,
        valid_to=fee.valid_to,
    )


def _grid_fee_from_params(params: dict | None) -> InvoiceGridFee | None:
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

    newest = _invoice_version(fee, ref)
    return InvoiceGridFee(
        base_cent_kwh=newest.base_cent_kwh,
        rule_labels={rule.id: rule.label for item in (fee.periods or (fee,)) for rule in item.rules},
        skipped=list(newest.skipped),
        work=_work,
        parts=newest.parts,
        fixed=newest.fixed,
        versions=tuple(_invoice_version(item, ref) for item in fee.periods),
    )


def _netznutzung_ap_gross_cent(
    ap_net_cent: float,
    import_spec: dict | None,
) -> float:
    if ap_net_cent <= 0.0:
        return 0.0
    spec = import_spec if isinstance(import_spec, dict) else {}
    vat = float(spec.get("vat_percent", 0.0) or 0.0)
    return float(ap_net_cent) * (1.0 + vat / 100.0)


@dataclass(frozen=True)
class _NetznutzungComponent:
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
    if grid_fee is None or df.empty or "import_kwh" not in df.columns:
        return []
    kwh_by_key: dict[tuple[str, str], float] = {}
    eur_by_key: dict[tuple[str, str], float] = {}
    net_by_key: dict[tuple[str, str], float] = {}
    used = grid_fee.used_in(_month_keys(df))
    suffix_by_month = {month: item.suffix for item in used for month in item.months}
    rule_names = {"": "Basis"} | {
        rule_id: f"{rule_id} ({rule_label})" for rule_id, rule_label in grid_fee.rule_labels.items()
    }
    labels = {
        (item.suffix, rule_id): f"{name}{item.suffix}"
        for item in used
        for rule_id, name in rule_names.items()
    }
    for ts, kwh in df["import_kwh"].fillna(0.0).items():
        kwh = float(kwh)
        if kwh <= 0.0:
            continue
        slot = pd.Timestamp(ts).to_pydatetime()
        net, rule_id = grid_fee.work(slot)
        key = (suffix_by_month[f"{slot:%Y-%m}"], rule_id or "")
        gross = _netznutzung_ap_gross_cent(net, import_spec)
        kwh_by_key[key] = kwh_by_key.get(key, 0.0) + kwh
        eur_by_key[key] = eur_by_key.get(key, 0.0) + kwh * gross / 100.0
        net_by_key[key] = net
    return [
        _NetznutzungComponent(labels[key], net_by_key[key], kwh_by_key[key], eur_by_key[key])
        for key in labels
        if key in kwh_by_key
    ]


def _netz_part_lines(
    df: pd.DataFrame,
    *,
    grid_fee: InvoiceGridFee | None,
    import_spec: dict | None,
) -> list[_NetznutzungComponent]:
    if grid_fee is None or df.empty or "import_kwh" not in df.columns:
        return []
    import_kwh = df["import_kwh"].fillna(0.0).clip(lower=0.0)
    months = pd.DatetimeIndex(import_kwh.index).strftime("%Y-%m")
    lines: list[_NetznutzungComponent] = []
    for item in grid_fee.used_in(_month_keys(df)):
        kwh = float(import_kwh[months.isin(item.months)].sum())
        lines.extend(
            _NetznutzungComponent(
                f"{label}{item.suffix}",
                cent,
                kwh,
                kwh * _netznutzung_ap_gross_cent(cent, import_spec) / 100.0,
            )
            for label, cent in item.version.parts
        )
    return lines


def _base_price_lines(
    versions: tuple[UsedGridVersion, ...], import_spec: dict | None
) -> list[str]:
    lines: list[str] = []
    for used in versions:
        net = used.version.base_cent_kwh
        gross = _netznutzung_ap_gross_cent(net, import_spec)
        lines.append(f"| Arbeitspreis netto (Basis){used.suffix} | {_fmt_cent(net)} Cent/kWh |")
        lines.append(f"| Arbeitspreis in k_act (Basis){used.suffix} | {_fmt_cent(gross)} Cent/kWh |")
    return lines


def _netznutzung_section_lines(
    *,
    versions: tuple[UsedGridVersion, ...],
    import_spec: dict | None,
    import_kwh_year: float,
    netznutzung_ap_eur: float,
    components: list[_NetznutzungComponent],
    parts: list[_NetznutzungComponent],
    capacity: CapacityResult | None = None,
) -> list[str]:
    capacity = capacity or CapacityResult()
    lines = [
        "## Netznutzung",
        "",
        "| Position | Wert |",
        "| --- | ---: |",
        *_base_price_lines(versions, import_spec),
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
    if any(item.version.fixed for item in versions):
        lines.extend(
            [
                "| Feste Netzbeträge | Netto je Jahr | Betrag |",
                "| --- | ---: | ---: |",
            ]
        )
        for used in versions:
            lines.extend(
                f"| {item.label}{used.suffix} | {_fmt_eur(item.net_eur_year)} | "
                f"{_fmt_eur(item.gross_monthly_eur * len(used.months))} |"
                for item in used.version.fixed
            )
        lines.append("")
    lines.extend(_capacity_lines(capacity))
    skipped = dict.fromkeys(
        f"{item['id']} ({item['reason']})" for used in versions for item in used.version.skipped
    )
    if skipped:
        skipped_text = ", ".join(skipped)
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
