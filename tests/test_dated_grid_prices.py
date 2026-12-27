"""Grid areas with prices from a date: plan prices, invoice, monthly costs, stored results."""
from __future__ import annotations

import copy
import json
import re
import shutil
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

import config
from data.tared_slot_prices import TARED_PRICING_KEY, import_cents, pricing_digest
from house_config.scenario_resolution import resolve_scenario_settings
from house_config.tared_tariffs import (
    TaredLoadError,
    cached_grid_fees,
    grid_area_overdue_since,
    grid_area_view,
)
from simulation.backtesting_log import MONTHLY_BY_SCENARIO_KEY, _build_summary, save_backtesting_log
from simulation.capacity_charge import capacity_for_result
from simulation.monthly_fees import fee_breakdown_from_params, result_months
from simulation.se_invoice_markdown import render_scenario_invoice_markdown
from simulation.se_invoice_netznutzung import _grid_fee_from_params

CONFIG_DIR = Path(__file__).resolve().parents[1] / "share" / "config"
AREA = "AT-KTN"
VAT = 1.2
FIXED_OLD, FIXED_NEW = 36.0, 60.0


def _versions(area: dict) -> list[dict]:
    base = {k: v for k, v in area.items() if k != "check"}
    old = {**copy.deepcopy(base), "valid_to": "2027-06-30"}
    old["base_cent_kwh"] = {"unmetered_power": 10.52, "metered_power": 6.0}
    old["fixed_eur_year"] = [{"id": "base_fee", "label": "Grundgebühr", "eur_year": FIXED_OLD}]
    new = {**copy.deepcopy(base), "valid_from": "2027-07-01"}
    new["base_cent_kwh"] = {"unmetered_power": 7.79, "metered_power": 5.0}
    new["fixed_eur_year"] = [{"id": "base_fee", "label": "Grundgebühr", "eur_year": FIXED_NEW}]
    new["capacity_charges"] = [
        {
            "id": "lp",
            "status": "verordnet",
            "basis": "monthly_peak_15min",
            "min_kw": 2.0,
            "bands": [
                {"up_to_kw": 10, "cent_per_kw_month": 351},
                {"up_to_kw": None, "cent_per_kw_month": 527},
            ],
        }
    ]
    return [old, new]


def _grid_doc() -> dict:
    return json.loads((CONFIG_DIR / "grid_fees.json").read_text(encoding="utf-8"))


def _write(tmp_path: Path, name: str, doc: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def _dated_doc() -> dict:
    doc = _grid_doc()
    area = next(item for item in doc["areas"] if item["id"] == AREA)
    doc["areas"] = [item for item in doc["areas"] if item["id"] != AREA] + _versions(area)
    return doc


@pytest.fixture
def params(tmp_path: Path) -> dict:
    grid = _write(tmp_path, "grid_fees.json", _dated_doc())
    shutil.copy(CONFIG_DIR / "tariffs.json", tmp_path / "tariffs.json")
    profiles = _write(
        tmp_path,
        "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "home",
                    "annual_kwh": 4000,
                    "land": "AT",
                    "region": "2",
                    "latitude": 46.6,
                    "longitude": 14.3,
                    "timezone_name": "Europe/Vienna",
                    "netznutzung": {"area_id": AREA, "quarter_hour_meter": True},
                    "consumers": [],
                }
            ]
        },
    )
    return resolve_scenario_settings(
        {"house_profile_id": "home", "import_tariff_id": "awattar_at", "export_tariff_id": "dynamic_epex"},
        raw_config=config.CONFIG._raw_config,
        components_path=config.CONFIG.components_path,
        tariffs_path=str(tmp_path / "tariffs.json"),
        house_profiles_path=str(profiles),
        grid_fees_path=str(grid),
    )


def _frame(ref: dict, start: str = "2027-06-30 20:00", periods: int = 32) -> pd.DataFrame:
    index = pd.date_range(start, periods=periods, freq="15min")
    cents = import_cents([ts.to_pydatetime() for ts in index], [10.0] * periods, ref)
    return pd.DataFrame(
        {
            "sim_cost": [cent / 100.0 for cent in cents],
            "import_cost_eur": [cent / 100.0 for cent in cents],
            "export_earn_eur": 0.0,
            "import_kwh": 1.0,
            "export_kwh": 0.0,
            "consumption_kw": 4.0,
            "k_act": cents,
            "k_push_act": 5.0,
        },
        index=index,
    )


def _invoice(params: dict, df: pd.DataFrame) -> str:
    return render_scenario_invoice_markdown(
        scenario_id="s",
        label="S",
        df=df,
        fees=fee_breakdown_from_params(params, result_months({"s": df})),
        import_spec=params["_import_tariff_spec"],
        export_spec=params["_export_tariff_spec"],
        booked_consumption={"consumption_kwh": 1.0, "standby_kwh": 0.0},
        grid_fee=_grid_fee_from_params(params),
        capacity=capacity_for_result(df, params),
    )


def _total(body: str) -> float:
    found = re.search(r"\| \*\*Gesamt\*\* \| \*\*(-?[\d.]+) €\*\* \|", body)
    assert found
    return float(found.group(1))


def test_plan_prices_change_at_local_midnight(params: dict) -> None:
    slots = [ts.to_pydatetime() for ts in pd.date_range("2027-06-30 23:00", periods=8, freq="15min")]
    cents = import_cents(slots, [10.0] * 8, params[TARED_PRICING_KEY])
    assert cents[:4] == pytest.approx([cents[0]] * 4)
    assert cents[4:] == pytest.approx([cents[0] - (10.52 - 7.79) * VAT] * 4)


def test_invoice_across_the_date_shows_both_prices(params: dict) -> None:
    df = _frame(params[TARED_PRICING_KEY])
    body = _invoice(params, df)
    assert "| Arbeitspreis netto (Basis) (bis 30.06.2027) | 10.52 Cent/kWh |" in body
    assert "| Arbeitspreis netto (Basis) (ab 01.07.2027) | 7.79 Cent/kWh |" in body
    assert "| Basis (bis 30.06.2027) | 16.0 kWh | 10.52 |" in body
    assert "| Basis (ab 01.07.2027) | 16.0 kWh | 7.79 |" in body
    assert f"| Netznutzung Arbeitspreis | {16 * (10.52 + 7.79) * VAT / 100:.2f} € |" in body
    assert f"| Grundgebühr (bis 30.06.2027) | 36.00 € | {FIXED_OLD / 12 * VAT:.2f} € |" in body
    assert f"| Grundgebühr (ab 01.07.2027) | 60.00 € | {FIXED_NEW / 12 * VAT:.2f} € |" in body
    assert "| 2027-07 | 4.00 kW |" in body
    assert "| 2027-06 | 4.00 kW |" not in body


def test_invoice_before_the_date_uses_the_old_prices_only(params: dict) -> None:
    body = _invoice(params, _frame(params[TARED_PRICING_KEY], "2027-06-01 08:00", 4))
    assert "| Arbeitspreis netto (Basis) | 10.52 Cent/kWh |" in body
    assert "7.79" not in body
    assert "01.07.2027" not in body
    assert "| Grundgebühr | 36.00 € |" in body


def test_summary_and_invoice_have_the_same_total(params: dict) -> None:
    df = _frame(params[TARED_PRICING_KEY])
    fees = fee_breakdown_from_params(params, result_months({"s": df}))
    capacity = capacity_for_result(df, params)
    summary = _build_summary(
        {"s": df},
        {"s": fees.total_monthly_eur},
        {"s": capacity},
        {"s": fees.total_by_month},
    )
    assert summary["total_eur"]["s"] == pytest.approx(_total(_invoice(params, df)), abs=0.006)
    monthly = summary[MONTHLY_BY_SCENARIO_KEY]
    assert monthly["2027-07"]["s"] - capacity.gross_eur - df["sim_cost"]["2027-07"].sum() == pytest.approx(
        fees.total_by_month["2027-07"], abs=1e-3
    )
    assert fees.total_by_month["2027-07"] - fees.total_by_month["2027-06"] == pytest.approx(
        (FIXED_NEW - FIXED_OLD) / 12 * VAT
    )
    assert sum(fees.total_by_month.values()) == pytest.approx(2 * fees.total_monthly_eur)


def test_stored_log_has_the_fixed_amounts_of_each_month(params: dict, tmp_path: Path) -> None:
    df = _frame(params[TARED_PRICING_KEY])
    fees = fee_breakdown_from_params(params, result_months({"s": df}))
    path = save_backtesting_log(
        {"s": df},
        {"s": "S"},
        {},
        {"start": "2027-06-30T20:00:00", "end": "2027-07-01T04:00:00"},
        log_dir=str(tmp_path / "log"),
        monthly_fee_by_scenario={"s": fees.total_monthly_eur},
        booked_consumption={},
        fee_by_month_by_scenario={"s": fees.total_by_month},
    )
    monthly = json.loads(Path(path).read_text(encoding="utf-8"))["summary"][MONTHLY_BY_SCENARIO_KEY]
    for month in ("2027-06", "2027-07"):
        assert monthly[month]["s"] - df["sim_cost"][month].sum() == pytest.approx(
            fees.total_by_month[month], abs=1e-3
        )


def test_invoice_without_slots_still_names_the_only_grid_price(params: dict) -> None:
    ref = params[TARED_PRICING_KEY]
    df = _frame(ref).iloc[0:0]
    path = Path(ref["grid_fees_path"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    only = next(a for a in doc["areas"] if a["id"] == AREA)
    only.pop("valid_to")
    doc["areas"] = [a for a in doc["areas"] if a["id"] != AREA] + [only]
    path.write_text(json.dumps(doc), encoding="utf-8")
    body = _invoice(params, df)
    assert "| Arbeitspreis netto (Basis) | 10.52 Cent/kWh |" in body
    assert "| Grundgebühr | 36.00 € | 0.00 € |" in body
    assert "am Hausprofil setzen" not in body


def test_fixed_amounts_need_the_months(params: dict) -> None:
    with pytest.raises(ValueError, match="Stichtag"):
        fee_breakdown_from_params(params)
    fees = fee_breakdown_from_params(params, ["2027-06"])
    with pytest.raises(ValueError, match="2027-08"):
        fees.total_eur(["2027-08"])


def test_months_between_two_results_are_included() -> None:
    frames = {
        "a": pd.DataFrame({"x": [1]}, index=pd.DatetimeIndex(["2027-05-03"])),
        "b": pd.DataFrame({"x": [1]}, index=pd.DatetimeIndex(["2027-07-03"])),
        "c": pd.DataFrame(),
    }
    assert result_months(frames) == ["2027-05", "2027-06", "2027-07"]


def test_a_gap_between_the_versions_stops_the_invoice(params: dict) -> None:
    ref = params[TARED_PRICING_KEY]
    path = Path(ref["grid_fees_path"])
    df = _frame(ref)
    doc = json.loads(path.read_text(encoding="utf-8"))
    next(a for a in doc["areas"] if a.get("valid_from") == "2027-07-01")["valid_from"] = "2027-08-01"
    path.write_text(json.dumps(doc), encoding="utf-8")
    cached = cached_grid_fees(str(path)).areas[AREA]
    assert cached.periods[1].valid_from == date(2027, 8, 1)
    with pytest.raises(ValueError, match="2027"):
        _grid_fee_from_params(params).used_in(result_months({"s": df}))
    with pytest.raises(TaredLoadError):
        fee_breakdown_from_params(params, ["2027-07"])


@pytest.mark.parametrize("changed", [0, 1])
def test_a_price_change_in_any_version_outdates_stored_results(params: dict, changed: int) -> None:
    ref = params[TARED_PRICING_KEY]
    before = pricing_digest(ref)
    path = Path(ref["grid_fees_path"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    [a for a in doc["areas"] if a["id"] == AREA][changed]["base_cent_kwh"]["unmetered_power"] += 0.01
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert pricing_digest(ref) != before


def test_a_levy_change_of_the_later_version_outdates_stored_results(params: dict) -> None:
    ref = params[TARED_PRICING_KEY]
    path = Path(ref["grid_fees_path"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    later = [a for a in doc["areas"] if a["id"] == AREA][1]
    doc["levy_sets"]["LATER"] = copy.deepcopy(doc["levy_sets"][later["levy_set"]])
    later["levy_set"] = "LATER"
    path.write_text(json.dumps(doc), encoding="utf-8")
    before = pricing_digest(ref)
    doc["levy_sets"]["LATER"]["label"] = "changed"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert pricing_digest(ref) != before


def test_a_change_of_a_later_tariff_version_outdates_stored_results(params: dict) -> None:
    ref = params[TARED_PRICING_KEY]
    path = Path(ref["tariffs_path"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    tariff = next(t for t in doc["import_tariffs"] if t["id"] == "awattar_at")
    index = doc["import_tariffs"].index(tariff)
    first = {**tariff, "valid_from": "2020-01-01", "valid_to": "2027-06-30"}
    later = {**tariff, "valid_from": "2027-07-01"}
    later.pop("valid_to", None)
    doc["import_tariffs"][index : index + 1] = [first, later]
    path.write_text(json.dumps(doc), encoding="utf-8")
    before = pricing_digest(ref)
    later["label"] = "changed"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert pricing_digest(ref) != before


def test_area_list_names_no_price_for_a_dated_area(params: dict) -> None:
    areas = grid_area_view(params[TARED_PRICING_KEY]["grid_fees_path"])["areas"]
    assert areas[AREA]["label"] == "Kärnten"
    assert areas[AREA]["base_cent_kwh"] is None
    assert areas["AT-VBG"]["base_cent_kwh"]["unmetered_power"] > 0


def test_checked_prices_are_overdue_in_the_new_year(tmp_path: Path) -> None:
    doc = _grid_doc()
    next(a for a in doc["areas"] if a["id"] == AREA)["check"]["checked_at"] = "2026-12-20"
    catalog = cached_grid_fees(str(_write(tmp_path, "grid_fees.json", doc)))
    assert grid_area_overdue_since(catalog, AREA, date(2026, 12, 31)) is None
    assert grid_area_overdue_since(catalog, AREA, date(2027, 1, 1)) == date(2026, 12, 20)
