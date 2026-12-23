"""Regression: a baseline with almost no base load was generated without a word."""
from __future__ import annotations

import pandas as pd
import pytest

from data import cons_data_house_profile as house_profile
from data import cons_data_store as store

PROFILE = {
    "id": "p", "label": "Haus A", "annual_kwh": 4000.0,
    "consumer_kwh": 3950.0, "baseload_kwh": 80.0, "baseload_min_kwh": 80.0,
}  # fmt: skip


def _frame(source: str) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=4, freq="h", name="timestamp")
    return pd.DataFrame({"total_kw": 1.0, "baseload_kw": 0.1, "pv_kw": 0.0, "source": source}, index=idx)


@pytest.fixture
def generated(tmp_path, monkeypatch):
    """Runs the generation for a profile; returns the warnings the live monitor shows."""
    from scripts import generate_cons_data as gcd
    from ui import cons_data_refresh

    path = str(tmp_path / "cons_data.csv")
    monkeypatch.setattr(store, "get_output_path", lambda: path)
    monkeypatch.setattr(store, "_consumer_column_ids", lambda: [])
    monkeypatch.setattr(store, "get_retention_months", lambda: 0)
    monkeypatch.setattr(house_profile, "expected_cons_data_consumer_ids", lambda: [])
    monkeypatch.setattr(house_profile, "current_cons_data_synthesis_fingerprint", lambda: "fp")
    monkeypatch.setattr(gcd, "_warn_if_unbalanced", lambda _df: None)
    monkeypatch.setattr(gcd.config, "get_planning_pv_systems", lambda: [], raising=False)
    monkeypatch.setattr(
        gcd.ModeledClimateContext, "from_scenario",
        classmethod(lambda cls, _scenario: type("Climate", (), {"pv_systems": []})()),
    )  # fmt: skip
    monkeypatch.setattr(
        gcd, "build_synthetic_dataframe_from_house_profile", lambda *_a, **_k: _frame(store.SOURCE_SYNTHETIC)
    )
    shown: list[str] = []
    monkeypatch.setattr(cons_data_refresh.st, "warning", shown.append)

    def run(profile):
        monkeypatch.setattr(gcd, "require_runtime_house_profile", lambda: dict(profile))
        gcd.generate(source="synthetic", output=path)
        shown.clear()
        cons_data_refresh.render_baseload_floor_notice()
        return list(shown)

    return run


def test_floored_base_load_warns_with_a_suggestion_and_still_generates(generated, capsys):
    shown = generated(PROFILE)
    assert len(store.load_cons_data()) == 4
    assert len(shown) == 1
    assert "Mindest-Grundlast" in shown[0] and "Vorschlag: Jahresverbrauch" in shown[0]
    assert "[WARN]" in capsys.readouterr().out


def test_appending_measured_hours_keeps_the_warning(generated):
    from ui import cons_data_refresh

    generated(PROFILE)
    store.save_cons_data(store.load_cons_data(), synthesis_fingerprint="fp")
    assert "Mindest-Grundlast" in store.load_cons_data_meta()["baseload_floor_message"]
    assert cons_data_refresh.stale_baseline_reason() is None


def test_enough_base_load_clears_the_warning(generated):
    generated(PROFILE)
    assert generated({**PROFILE, "consumer_kwh": 2000.0, "baseload_kwh": 2000.0}) == []
