"""Regression: invoices and monthly costs of the Scenario Explorer belong to a scenario id.

Two labels could give one file name, invoices of deleted scenarios stayed, and two scenarios
with the same label shared one bar in the monthly chart.
"""
from __future__ import annotations

import pandas as pd
import pytest

from simulation import se_invoice_markdown as invoices
from simulation.backtesting_log import _fee_and_summary_parts
from simulation.monthly_fees import ScenarioFeeBreakdown
from ui.backtesting_results_helpers import monthly_cost_chart_data


def _frame(cost: float = 1.0) -> pd.DataFrame:
    index = pd.date_range("2025-01-01", periods=24, freq="h")
    columns = {"import_cost_eur": cost, "export_earn_eur": 0.0, "import_kwh": 1.0, "export_kwh": 0.0}
    return pd.DataFrame({"sim_cost": cost, "consumption_kw": 1.0, "k_act": 20.0, "k_push_act": 5.0, **columns}, index=index)


def _write(folder, labels: dict[str, str]) -> dict[str, str]:
    """Run ``write_se_invoices``; returns file name → first line."""
    paths = invoices.write_se_invoices(
        log_dir=str(folder),
        results={sid: _frame() for sid in labels},
        labels=labels,
        fee_breakdown_by_scenario={sid: ScenarioFeeBreakdown() for sid in labels},
        scenarios={sid: {} for sid in labels},
        historical_params=None,
        historical_id="historical_reference",
        booked_consumption_by_scenario={sid: {"consumption_kwh": 1.0, "standby_kwh": 0.0} for sid in labels},
        capacity_by_scenario={},
    )
    assert len(set(paths)) == len(labels)
    files = {p.name: p.read_text(encoding="utf-8").splitlines()[0] for p in (folder / "invoices").iterdir()}
    return files


def test_labels_with_the_same_file_name_give_two_invoices(tmp_path):
    files = _write(tmp_path, {"a": "PV 10/5 kWh", "b": "PV 10 5 kWh"})
    assert set(files) == {"PV_10_5_kWh__a_jahresrechnung.md", "PV_10_5_kWh__b_jahresrechnung.md"}
    assert "PV 10/5 kWh" in files["PV_10_5_kWh__a_jahresrechnung.md"]
    assert "PV 10 5 kWh" in files["PV_10_5_kWh__b_jahresrechnung.md"]


def test_names_differing_only_in_case_or_special_characters_stay_apart(tmp_path):
    assert len(_write(tmp_path, {"ref:x": "Live", "ref_x": "Live", "REF_X": "live"})) == 3


def test_a_run_removes_the_invoices_of_earlier_runs_only(tmp_path):
    _write(tmp_path, {"a": "Live", "gone": "Alt"})
    (tmp_path / "invoices" / "Alt_jahresrechnung.md").write_text("old name", encoding="utf-8")
    (tmp_path / "invoices" / "notiz.md").write_text("mine", encoding="utf-8")
    assert set(_write(tmp_path, {"a": "Live"})) == {"Live__a_jahresrechnung.md", "notiz.md"}


@pytest.mark.parametrize(("old", "new"), [("haus", "Haus"), ("Maß", "Mass")])
def test_a_label_changed_in_case_only_leaves_one_invoice(tmp_path, old, new):
    """Case matters on Linux, not on Windows; "ß" and "ss" are different names on both."""
    _write(tmp_path, {"a": old})
    (first_line,) = _write(tmp_path, {"a": new}).values()
    assert new in first_line


def test_an_invoice_that_cannot_be_deleted_does_not_stop_the_run(tmp_path, monkeypatch, caplog):
    _write(tmp_path, {"gone": "Alt"})

    def _locked(_path):
        raise PermissionError("offen")

    monkeypatch.setattr(invoices.os, "remove", _locked)
    assert len(_write(tmp_path, {"a": "Live"})) == 2
    assert "Alt__gone_jahresrechnung.md nicht gelöscht" in caplog.text


def _meta(labels: dict[str, str], summary: dict) -> dict:
    return {"scenario_ids": list(labels), "labels": labels, "live_scenario_id": "live", "summary": summary}


def test_scenarios_with_the_same_label_have_their_own_monthly_costs():
    labels = {"live": "Live", "a": "Variante", "b": "Variante"}
    results = {"live": _frame(1.0), "a": _frame(2.0), "b": _frame(3.0)}
    monthly, order = monthly_cost_chart_data(_meta(labels, _fee_and_summary_parts(results, None, None)["summary"]))
    assert monthly == {"2025-01": {"Live": 24.0, "Variante (a)": 48.0, "Variante (b)": 72.0}}
    assert sorted(order) == ["Live", "Variante (a)", "Variante (b)"]


@pytest.mark.parametrize("extra", [{}, {"Einsparung Live": 5.0}])
def test_an_older_log_keyed_by_label_is_still_shown(extra):
    summary = {"total_eur": {"live": 24.0}, "monthly_eur": {"2025-01": {"Live": 24.004, **extra}}}
    assert monthly_cost_chart_data(_meta({"live": "Live"}, summary)) == ({"2025-01": {"Live": 24.0}}, ["Live"])
