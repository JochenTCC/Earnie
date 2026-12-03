"""Tests for SE monthly standing charges and fee breakdown (2.3.1)."""
from __future__ import annotations

import pandas as pd
import pytest

from house_config.tariffs_store import _normalize_dach_fields, resolve_supplier_id
from optimizer.simulation import calculate_step_cost_parts_from_row
from simulation.backtesting_log import _build_summary
from simulation.monthly_fees import (
    GridFixedPart,
    ScenarioFeeBreakdown,
    fee_breakdown_from_specs,
    monthly_fee_eur_from_params,
    monthly_fee_eur_from_specs,
    monthly_fees_by_result_id,
)
from simulation.se_invoice_markdown import (
    render_scenario_invoice_markdown,
    write_se_invoices,
)
from simulation.se_invoice_netznutzung import InvoiceGridFee
from ui.tariff_filter_helpers import tariff_parameter_rows


def flat_grid_fee_spec(base_cent_kwh: float) -> InvoiceGridFee:
    """Flat grid fee without time rules, as the invoice receives it from Earnie-TarEd."""
    return InvoiceGridFee(
        base_cent_kwh=base_cent_kwh,
        rule_labels={},
        skipped=[],
        work=lambda _slot: (base_cent_kwh, None),
    )


def test_monthly_fee_same_supplier_uses_max() -> None:
    assert monthly_fee_eur_from_specs(
        {"supplier_id": "awattar_at", "prices_include_vat": True, "monthly_fee_eur": 4.79},
        {"supplier_id": "awattar_at", "prices_include_vat": True, "monthly_fee_eur": 4.79},
    ) == pytest.approx(4.79)


def test_monthly_fee_different_suppliers_sum() -> None:
    assert monthly_fee_eur_from_specs(
        {"supplier_id": "vkw", "prices_include_vat": True, "monthly_fee_eur": 3.0},
        {"supplier_id": "oemag", "prices_include_vat": True, "monthly_fee_eur": 1.0},
    ) == pytest.approx(4.0)
    assert monthly_fee_eur_from_specs(
        {"supplier_id": "vkw", "prices_include_vat": True, "monthly_fee_eur": 3.0},
        None,
    ) == pytest.approx(3.0)
    assert monthly_fee_eur_from_specs(None, None) == 0.0


def test_household_fees_once_from_import() -> None:
    breakdown = fee_breakdown_from_specs(
        {
            "supplier_id": "vkw", "prices_include_vat": True,
            "monthly_fee_eur": 3.0,
            "metering_monthly_fee_eur": 2.5,
            "other_monthly_fee_eur": 1.0,
        },
        {
            "supplier_id": "oemag", "prices_include_vat": True,
            "monthly_fee_eur": 1.0,
            "metering_monthly_fee_eur": 99.0,
            "other_monthly_fee_eur": 99.0,
        },
    )
    assert breakdown.supplier_monthly_eur == pytest.approx(4.0)
    assert breakdown.grid_monthly_eur == 0.0  # a tariff carries no grid fee
    assert breakdown.metering_monthly_eur == pytest.approx(2.5)
    assert breakdown.other_monthly_eur == pytest.approx(1.0)
    assert breakdown.total_monthly_eur == pytest.approx(7.5)


def test_household_fees_fallback_to_export() -> None:
    breakdown = fee_breakdown_from_specs(
        {"supplier_id": "vkw", "prices_include_vat": True, "monthly_fee_eur": 3.0},
        {
            "supplier_id": "oemag", "prices_include_vat": True,
            "metering_monthly_fee_eur": 4.0,
        },
    )
    assert breakdown.metering_monthly_eur == pytest.approx(4.0)
    assert breakdown.total_monthly_eur == pytest.approx(7.0)


def test_monthly_fee_missing_supplier_id_raises() -> None:
    with pytest.raises(ValueError, match="supplier_id fehlt"):
        monthly_fee_eur_from_specs({"monthly_fee_eur": 1.0}, None)


def test_monthly_fee_from_params() -> None:
    params = {
        "_import_tariff_spec": {
            "supplier_id": "smartenergy", "prices_include_vat": True,
            "monthly_fee_eur": 2.99,
        },
        "_export_tariff_spec": {},
    }
    assert monthly_fee_eur_from_params(params) == 2.99
    assert monthly_fee_eur_from_params(None) == 0.0


def test_monthly_fees_by_result_id() -> None:
    fees = monthly_fees_by_result_id(
        scenarios={
            "live": {
                "_import_tariff_spec": {
                    "supplier_id": "awattar_at", "prices_include_vat": True,
                    "monthly_fee_eur": 4.79,
                },
                "_export_tariff_spec": {
                    "supplier_id": "awattar_at", "prices_include_vat": True,
                    "monthly_fee_eur": 4.79,
                },
            }
        },
        historical_params={
            "_import_tariff_spec": {
                "supplier_id": "awattar_at", "prices_include_vat": True,
                "monthly_fee_eur": 4.79,
            },
            "_export_tariff_spec": {},
        },
        historical_id="historical_reference",
        extra_ref_specs=[
            (
                "live_ref",
                {
                    "_import_tariff_spec": {
                        "supplier_id": "vkw", "prices_include_vat": True,
                        "monthly_fee_eur": 3.0,
                    },
                    "_export_tariff_spec": {},
                },
                "Live Ref",
            )
        ],
    )
    assert fees["historical_reference"] == 4.79
    assert fees["live"] == 4.79
    assert fees["live_ref"] == 3.0


def test_net_tariff_fees_get_the_tariffs_vat() -> None:
    breakdown = fee_breakdown_from_specs(
        {
            "supplier_id": "awattar_at",
            "prices_include_vat": False,
            "vat_percent": 20.0,
            "monthly_fee_eur": 4.79,
            "metering_monthly_fee_eur": 1.0,
        },
        # Same supplier, as the catalog has it: the export tariff has 0 % VAT, the higher gross fee counts
        {
            "supplier_id": "awattar_at",
            "prices_include_vat": False,
            "vat_percent": 0.0,
            "monthly_fee_eur": 4.79,
        },
    )
    assert breakdown.supplier_monthly_eur == pytest.approx(4.79 * 1.2)
    assert breakdown.metering_monthly_eur == pytest.approx(1.2)


def test_gross_tariff_fee_stays_as_stored() -> None:
    assert monthly_fee_eur_from_specs(
        {"supplier_id": "vkw", "prices_include_vat": True, "vat_percent": 20.0, "monthly_fee_eur": 3.0},
        None,
    ) == pytest.approx(3.0)


@pytest.mark.parametrize(
    "spec",
    [
        {"supplier_id": "vkw", "monthly_fee_eur": 3.0},
        {"supplier_id": "vkw", "monthly_fee_eur": 3.0, "prices_include_vat": False},
    ],
)
def test_fee_without_vat_facts_raises(spec: dict) -> None:
    with pytest.raises(ValueError, match="vat_percent fehlt"):
        monthly_fee_eur_from_specs(spec, None)


def test_zero_fee_needs_no_vat_facts() -> None:
    assert monthly_fee_eur_from_specs({"supplier_id": "vkw", "monthly_fee_eur": 0.0}, None) == 0.0


def test_build_summary_adds_full_month_fees() -> None:
    idx2 = pd.date_range("2025-01-31", periods=48, freq="h")
    df2 = pd.DataFrame({"sim_cost": [2.0] * 48}, index=idx2)
    summary = _build_summary(
        {"s1": df2},
        {"s1": "S1"},
        monthly_fee_by_scenario={"s1": 10.0},
    )
    months = summary["monthly_eur"]
    assert "2025-01" in months
    assert "2025-02" in months
    assert months["2025-01"]["S1"] == round(24 * 2.0 + 10.0, 4)
    assert months["2025-02"]["S1"] == round(24 * 2.0 + 10.0, 4)
    assert summary["total_eur"]["s1"] == round(48 * 2.0 + 2 * 10.0, 4)
    assert float(df2["sim_cost"].sum()) == 96.0


def test_build_summary_zero_fee_matches_volumetric() -> None:
    idx = pd.date_range("2025-03-01", periods=24, freq="h")
    df = pd.DataFrame({"sim_cost": [0.5] * 24}, index=idx)
    summary = _build_summary({"a": df}, {"a": "A"})
    assert summary["total_eur"]["a"] == 12.0
    assert summary["monthly_eur"]["2025-03"]["A"] == 12.0


def test_clip_results_keeps_every_quarter_hour_of_end_day() -> None:
    from simulation.period_clip import clip_results_to_period

    idx = pd.date_range("2025-07-30 22:00:00", "2025-08-01 02:00:00", freq="15min")
    df = pd.DataFrame({"sim_cost": [1.0] * len(idx)}, index=idx)
    clipped = clip_results_to_period(df, "2025-07-31", "2025-07-31")
    assert clipped.index.min() == pd.Timestamp("2025-07-31 00:00:00")
    assert clipped.index.max() == pd.Timestamp("2025-07-31 23:45:00")
    assert len(clipped) == 96


def test_clip_results_drops_spill_months_for_fees() -> None:
    from simulation.period_clip import clip_results_to_period

    idx = pd.date_range("2025-06-30 18:00:00", periods=12, freq="h")
    df = pd.DataFrame({"sim_cost": [1.0] * 12}, index=idx)
    clipped = clip_results_to_period(df, "2025-07-01", "2025-07-31")
    assert clipped.index.min() == pd.Timestamp("2025-07-01 00:00:00")
    assert "2025-06" not in {ts.strftime("%Y-%m") for ts in clipped.index}
    summary = _build_summary(
        {"live": clipped},
        {"live": "Live"},
        monthly_fee_by_scenario={"live": 4.79},
    )
    assert list(summary["monthly_eur"].keys()) == ["2025-07"]
    assert "2025-06" not in summary["monthly_eur"]
    assert summary["total_eur"]["live"] == round(float(clipped["sim_cost"].sum()) + 4.79, 4)


def test_normalize_dach_copies_monthly_fee() -> None:
    spec: dict = {}
    _normalize_dach_fields(
        {
            "monthly_fee_eur": 5.99,
            "metering_monthly_fee_eur": 1.5,
            "other_monthly_fee_eur": 0.5,
            "land": "DE",
        },
        spec,
    )
    assert spec["monthly_fee_eur"] == 5.99
    assert spec["metering_monthly_fee_eur"] == 1.5
    assert spec["other_monthly_fee_eur"] == 0.5


def test_resolve_supplier_id_legacy_awattar_pair() -> None:
    assert (
        resolve_supplier_id({}, tariff_id="awattar_at", label="aWATTar — HOURLY")
        == "awattar_at"
    )
    assert (
        resolve_supplier_id({}, tariff_id="dynamic_epex", label="aWATTar — SUNNY SPOT")
        == "awattar_at"
    )


def test_tariff_preview_shows_monthly_fee_and_supplier() -> None:
    rows = dict(
        tariff_parameter_rows(
            {
                "type": "spot_hourly",
                "settlement_fee_cent_kwh": 1.2,
                "monthly_fee_eur": 3.0,
                "supplier_id": "vkw",
                "prices_include_vat": False,
            },
            kind="import",
        )
    )
    assert "Lieferant-Grundpreis (ca.)" in rows
    assert "3" in rows["Lieferant-Grundpreis (ca.)"]
    assert rows["Anbieter (supplier_id)"] == "vkw"


def test_reference_slot_cost_scales_with_dt_h() -> None:
    from optimizer.slot_duration import DEFAULT_DT_H
    from simulation.engine import _hour_cost_parts_without_optimization

    import_eur, export_eur, net_eur, import_kwh, export_kwh = (
        _hour_cost_parts_without_optimization(2.0, 0.0, 20.0, 5.0)
    )
    assert import_kwh == pytest.approx(2.0 * DEFAULT_DT_H)
    assert export_kwh == 0.0
    assert import_eur == pytest.approx(2.0 * DEFAULT_DT_H * 20.0 / 100.0)
    assert export_eur == 0.0
    assert net_eur == pytest.approx(import_eur)

    import_eur, export_eur, net_eur, import_kwh, export_kwh = (
        _hour_cost_parts_without_optimization(0.0, 3.0, 20.0, 10.0)
    )
    assert import_kwh == 0.0
    assert export_kwh == pytest.approx(3.0 * DEFAULT_DT_H)
    assert export_eur == pytest.approx(3.0 * DEFAULT_DT_H * 10.0 / 100.0)
    assert net_eur == pytest.approx(-export_eur)


def test_step_cost_parts_import_and_export() -> None:
    from optimizer.slot_duration import DEFAULT_DT_H

    import_row = {
        "Verbrauch-Prognose (kW)": 1.0,
        "Strompreis (Cent/kWh)": 20.0,
        "Netzbezug (kW)": 2.0,
        "Einspeisevergütung (Cent/kWh)": 5.0,
    }
    import_eur, export_eur, net_eur, import_kwh, export_kwh = (
        calculate_step_cost_parts_from_row(import_row)
    )
    assert import_eur == pytest.approx(2.0 * DEFAULT_DT_H * 20.0 / 100.0)
    assert export_eur == 0.0
    assert net_eur == pytest.approx(2.0 * DEFAULT_DT_H * 20.0 / 100.0)
    assert import_kwh == pytest.approx(2.0 * DEFAULT_DT_H)
    assert export_kwh == 0.0

    export_row = {
        "Verbrauch-Prognose (kW)": 0.0,
        "Strompreis (Cent/kWh)": 20.0,
        "Netzbezug (kW)": -3.0,
        "Einspeisevergütung (Cent/kWh)": 10.0,
    }
    import_eur, export_eur, net_eur, import_kwh, export_kwh = (
        calculate_step_cost_parts_from_row(export_row)
    )
    assert import_eur == 0.0
    assert export_eur == pytest.approx(3.0 * DEFAULT_DT_H * 10.0 / 100.0)
    assert net_eur == pytest.approx(-(3.0 * DEFAULT_DT_H * 10.0 / 100.0))
    assert import_kwh == 0.0
    assert export_kwh == pytest.approx(3.0 * DEFAULT_DT_H)


def test_write_se_invoices_markdown(tmp_path) -> None:
    idx = pd.date_range("2025-01-01", periods=24, freq="h")
    df = pd.DataFrame(
        {
            "sim_cost": [1.0] * 12 + [-0.5] * 12,
            "import_cost_eur": [1.0] * 12 + [0.0] * 12,
            "export_earn_eur": [0.0] * 12 + [0.5] * 12,
            "import_kwh": [10.0] * 12 + [0.0] * 12,
            "export_kwh": [0.0] * 12 + [5.0] * 12,
            "consumption_kw": [8.0] * 24,
            "k_act": [20.0] * 12 + [10.0] * 12,
            "k_push_act": [5.0] * 12 + [8.0] * 12,
        },
        index=idx,
    )
    fees = ScenarioFeeBreakdown(
        supplier_monthly_eur=4.0,
        grid_monthly_eur=1.0,
        metering_monthly_eur=0.5,
        other_monthly_eur=0.0,
    )
    paths = write_se_invoices(
        log_dir=str(tmp_path),
        results={"live": df},
        labels={"live": "Live"},
        fee_breakdown_by_scenario={"live": fees},
        scenarios={
            "live": {
                "_import_tariff_spec": {
                    "id": "awattar_at",
                    "label": "aWATTar HOURLY",
                    "type": "spot_hourly",
                    "supplier_id": "awattar_at",
                    "settlement_fee_cent_kwh": 1.5,
                },
                "_export_tariff_spec": {
                    "id": "dynamic_epex",
                    "label": "SUNNY SPOT",
                    "type": "spot_hourly",
                    "supplier_id": "awattar_at",
                    "feed_in_fee_factor": 0.19,
                },
            }
        },
        historical_params=None,
        historical_id="historical_reference",
        booked_consumption_by_scenario={
            "live": {"consumption_kwh": 48.0, "standby_kwh": 0.0}
        },
        capacity_by_scenario={},
    )
    assert len(paths) == 1
    text = (tmp_path / "invoices" / "Live_jahresrechnung.md").read_text(encoding="utf-8")
    assert "Fake-Jahresrechnung — Live" in text
    assert "aWATTar HOURLY" in text
    assert "SUNNY SPOT" in text
    assert "Netznutzung Arbeitspreis" in text or "netznutzung_arbeitspreis" in text
    assert "Leistungsabhängiges Netzentgelt" in text
    # 12*1.0 import - 12*0.5 export + 5.5 fees = 11.50
    assert "11.50 €" in text
    body = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=fees,
        import_spec={
            "id": "awattar_at",
            "label": "aWATTar HOURLY",
            "type": "spot_hourly",
            "settlement_fee_cent_kwh": 1.5,
        },
        export_spec={
            "id": "dynamic_epex",
            "label": "SUNNY SPOT",
            "type": "spot_hourly",
            "feed_in_fee_factor": 0.19,
        },
        booked_consumption={"consumption_kwh": 48.0, "standby_kwh": 0.0},
    )
    assert "Energiebezug" in body
    assert "| Energiebezug |" in body  # no split when AP=0
    assert "## Netznutzung" not in body
    assert "Einspeiseerlös" in body
    assert "Verbrauch (Info)" in body
    assert "## Bezug" in body
    assert "| Verbrauch (Info) | 48.0 kWh |" in body
    assert "Speicher-Standby" not in body.split("## Hinweise")[0]
    body_aligned = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=fees,
        import_spec={
            "id": "awattar_at",
            "label": "aWATTar HOURLY",
            "type": "spot_hourly",
            "settlement_fee_cent_kwh": 1.5,
        },
        export_spec={
            "id": "dynamic_epex",
            "label": "SUNNY SPOT",
            "type": "spot_hourly",
            "feed_in_fee_factor": 0.19,
        },
        booked_consumption={"consumption_kwh": 10680.3, "standby_kwh": 227.8},
    )
    assert "| Verbrauch (Info) | 10680.3 kWh |" in body_aligned
    assert "| Speicher-Standby (Info) | 227.8 kWh |" in body_aligned
    assert "## Bezug" in body_aligned
    assert "## Einspeisung" in body
    assert "| Monat | Bezug kWh | Bezug € | Ø Tarif Cent/kWh | Ø Ist Cent/kWh |" in body
    assert "| Monat | Einspeisung kWh | Einspeisung € | Ø Tarif Cent/kWh | Ø Ist Cent/kWh |" in body
    # Ø Tarif Bezug = (12*20 + 12*10)/24 = 15; Ø Ist = 12€/120kWh*100 = 10
    assert "| 2025-01 | 120.0 | 12.00 | 15.00 | 10.00 |" in body
    # Ø Tarif Einspeisung = (12*5 + 12*8)/24 = 6.5; Ø Ist = 6€/60kWh*100 = 10
    assert "| 2025-01 | 60.0 | 6.00 | 6.50 | 10.00 |" in body
    assert "| **Jahr** | **120.0** | **12.00** | **15.00** | **10.00** |" in body
    assert "## Katalogparameter Bezug" in body
    assert "## Katalogparameter Einspeisung" in body
    assert "Abwicklungsgebühr" in body
    assert "Einspeise-Gebührenfaktor" in body


def test_invoice_netznutzung_ap_split_from_energiebezug() -> None:
    """AP breakout: Lieferant + Netznutzung = original Energiebezug; Gesamt unchanged."""
    idx = pd.date_range("2025-01-01", periods=10, freq="h")
    df = pd.DataFrame(
        {
            "import_cost_eur": [1.2] * 10,  # 12 € total
            "export_earn_eur": [0.0] * 10,
            "import_kwh": [10.0] * 10,  # 100 kWh
            "export_kwh": [0.0] * 10,
            "consumption_kw": [5.0] * 10,
            "k_act": [12.0] * 10,
            "k_push_act": [0.0] * 10,
        },
        index=idx,
    )
    fees = ScenarioFeeBreakdown(supplier_monthly_eur=0.0, grid_monthly_eur=2.0)
    # 5 ct/kWh net grid fee, 20 % VAT on top even though the supplier price is gross
    body = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=fees,
        import_spec={
            "id": "fix",
            "label": "Fix",
            "type": "fixed_cent",
            "prices_include_vat": True,
            "vat_percent": 20.0,
        },
        export_spec=None,
        booked_consumption={"consumption_kwh": 12.5, "standby_kwh": 0.0},
        grid_fee=flat_grid_fee_spec(5.0),
    )
    assert "## Netznutzung" in body
    assert "| Energiebezug (Lieferant) | 6.00 € (100.0 kWh) |" in body
    assert "| Netznutzung Arbeitspreis | 6.00 € |" in body
    # 12 import - 0 export + 2 grid = 14
    assert "| **Gesamt** | **14.00 €** |" in body
    assert "| Arbeitspreis (Jahr) | 6.00 € |" in body

    # With VAT on net AP: 5 * 1.2 = 6 ct → 6 €
    body_vat = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=fees,
        import_spec={
            "id": "spot",
            "label": "Spot",
            "type": "spot_hourly",
            "prices_include_vat": False,
            "vat_percent": 20.0,
        },
        export_spec=None,
        booked_consumption={"consumption_kwh": 12.5, "standby_kwh": 0.0},
        grid_fee=flat_grid_fee_spec(5.0),
    )
    assert "| Netznutzung Arbeitspreis | 6.00 € |" in body_vat
    assert "| Energiebezug (Lieferant) | 6.00 € (100.0 kWh) |" in body_vat
    assert "| **Gesamt** | **14.00 €** |" in body_vat

    # Grid loss 1 ct net: 1.20 € gross out of the supplier line, same total
    with_parts = InvoiceGridFee(
        base_cent_kwh=5.0,
        rule_labels={},
        skipped=[],
        work=lambda _slot: (5.0, None),
        parts=(("Netzverlustentgelt", 1.0),),
    )
    body_parts = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=fees,
        import_spec={
            "id": "spot",
            "label": "Spot",
            "type": "spot_hourly",
            "prices_include_vat": False,
            "vat_percent": 20.0,
        },
        export_spec=None,
        booked_consumption={"consumption_kwh": 12.5, "standby_kwh": 0.0},
        grid_fee=with_parts,
    )
    assert "| Energiebezug (Lieferant) | 4.80 € (100.0 kWh) |" in body_parts
    assert "| Netznutzung Arbeitspreis | 6.00 € |" in body_parts
    assert "| Netzverlust und Abgaben je kWh | 1.20 € |" in body_parts
    assert "| Netzverlustentgelt | 100.0 kWh | 1.000 | 1.20 € |" in body_parts
    assert "| **Gesamt** | **14.00 €** |" in body_parts


def test_invoice_shows_fixed_amounts_without_a_work_price() -> None:
    """A grid area with only fixed amounts still gets its Netznutzung section."""
    idx = pd.date_range("2025-01-01", periods=2, freq="h")
    df = pd.DataFrame(
        {
            "import_cost_eur": [1.0, 1.0],
            "export_earn_eur": [0.0, 0.0],
            "import_kwh": [5.0, 5.0],
            "export_kwh": [0.0, 0.0],
            "consumption_kw": [1.0, 1.0],
            "k_act": [20.0, 20.0],
            "k_push_act": [0.0, 0.0],
        },
        index=idx,
    )
    body = render_scenario_invoice_markdown(
        scenario_id="live",
        label="Live",
        df=df,
        fees=ScenarioFeeBreakdown(grid_monthly_eur=6.0),
        import_spec={"id": "fix", "label": "Fix", "type": "fixed_cent", "vat_percent": 20.0},
        export_spec=None,
        booked_consumption={"consumption_kwh": 2.0, "standby_kwh": 0.0},
        grid_fee=InvoiceGridFee(
            base_cent_kwh=0.0,
            rule_labels={},
            skipped=[],
            work=lambda _slot: (0.0, None),
            fixed=(GridFixedPart("Grundgebühr", 60.0, 6.0),),
        ),
    )
    assert "## Netznutzung" in body
    assert "| Grundgebühr | 60.00 € | 6.00 € |" in body
    assert "| Feste Netzbeträge | 6.00 € |" in body
    assert "| **Gesamt** | **8.00 €** |" in body
