"""Parametrisierter Szenario-Katalog S1–S7 (Epic Soll-Ist P4)."""
from __future__ import annotations

import os
from datetime import datetime

import pytest

os.environ.setdefault("EARNIE_OFFLINE", "1")

from optimizer import battery as bat
from optimizer import deviation_facts as facts_mod
from optimizer.deviation_eval import evaluate_entry_deviations
from optimizer.deviation_rules import load_deviation_rules
from runtime_store.slot_ist_powers import closed_interval_key, slot_key

RULES_PATH = "share/config/deviation_rules.example.json"

CATALOG_CONSUMERS = [
    {
        "id": "ev",
        "name": "E-Auto",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "ehal_bindings": {
            "set_evcs_max_current": "Earnie_EAuto_Soll_A",
            "set_evcs_mode": "Earnie_EAuto_Modus",
        },
    },
    {"id": "swimspa", "name": "SwimSpa", "nominal_power_kw": 2.8},
    {"id": "wp_heating", "name": "Wärmepumpe", "nominal_power_kw": 1.6},
    {"id": "pool_filter", "name": "Pool Filter", "nominal_power_kw": 0.18},
]


@pytest.fixture(autouse=True)
def _catalog_consumers(monkeypatch):
    """Scenario catalog must not depend on the local runtime config."""
    monkeypatch.setattr(
        facts_mod.config, "get_flexible_consumers", lambda **kw: CATALOG_CONSUMERS
    )


def _entry(**extra) -> dict:
    base = {
        "completed_at": "2026-07-05T10:00:00",
        "success": True,
        "mode": bat.MODE_AUTOMATIK,
        "target_power_kw": 0.0,
        "battery_plan_kw": 0.0,
        "consumption_snapshot": {"flex_kw": {}, "battery_kw": 0.0},
        "consumer_powers_kw": {},
        "charging_contexts": {},
        "consumer_remaining_kwh": {},
        "thermal_observability": [],
    }
    base.update(extra)
    return base


SCENARIOS = [
    pytest.param(
        "S1",
        _entry(
            consumer_powers_kw={"swimspa": 2.8},
            consumption_snapshot={"flex_kw": {"swimspa": 0.0}, "battery_kw": 0.0},
            thermal_observability=[
                {
                    "consumer_id": "swimspa",
                    "heating_hours": 3,
                    "heating_schedule": [0, 1, 2],
                    "readings_c": {
                        "actual": 36.5,
                        "band_min": 35.5,
                        "band_max": 37.5,
                    },
                }
            ],
        ),
        "warning",
        "swimspa_thermal_band_ok",
        id="S1_swimspa_warning",
    ),
    pytest.param(
        "S2",
        _entry(
            consumer_powers_kw={"ev": 3.5},
            consumption_snapshot={"flex_kw": {"ev": 0.0}, "battery_kw": 0.0},
            charging_contexts={"ev": {"plugged_in": True, "active": True}},
            consumer_remaining_kwh={"ev": 8.0},
        ),
        "error",
        "ev_should_charge",
        id="S2_ev_charge",
    ),
    pytest.param(
        "S3",
        _entry(
            mode=bat.MODE_ZWANGS_LADEN,
            target_power_kw=2.5,
            battery_plan_kw=2.5,
            consumption_snapshot={"flex_kw": {}, "battery_kw": 0.0},
            # Forced charge is graded by slot energy, which needs the slot mean.
            closed_interval={"sample_count": 10, "battery_kw": 0.0},
        ),
        "error",
        "battery_forced_charge_missing",
        id="S3_forced_charge",
    ),
    pytest.param(
        "S4",
        _entry(
            consumer_powers_kw={"swimspa": 2.0},
            consumption_snapshot={"flex_kw": {"swimspa": 2.02}, "battery_kw": 0.0},
        ),
        None,
        None,
        id="S4_within_tolerance",
    ),
    pytest.param(
        "S5",
        _entry(
            consumer_powers_kw={"wp_heating": 1.5},
            consumption_snapshot={"flex_kw": {"wp_heating": 0.0}, "battery_kw": 0.0},
            # The heat-pump rule grades slot energy, which needs the slot mean.
            closed_interval={
                "sample_count": 10,
                "battery_kw": 0.0,
                "flex_kw": {"wp_heating": 0.0},
            },
        ),
        "hint",
        "wp_heating_enable_no_start",
        id="S5_wp_heating_hint",
    ),
    pytest.param(
        "S6",
        _entry(
            mode=bat.MODE_ZWANGS_ENTLADEN,
            target_power_kw=2.0,
            battery_plan_kw=-2.0,
            consumption_snapshot={"flex_kw": {}, "battery_kw": 0.0},
        ),
        "error",
        "battery_forced_discharge_missing",
        id="S6_forced_discharge",
    ),
    pytest.param(
        "S7",
        _entry(
            consumer_powers_kw={"ev": 2.0},
            consumer_pv_follow={"ev": 1},
            consumption_snapshot={"flex_kw": {"ev": 0.0}, "battery_kw": 0.0},
            charging_contexts={"ev": {"plugged_in": True, "active": True}},
            consumer_remaining_kwh={"ev": 8.0},
        ),
        "error",
        "ev_pv_follow_missing",
        id="S7_pv_follow",
    ),
    pytest.param(
        "S8",
        _entry(
            consumer_powers_kw={"pool_filter": 0.18},
            consumption_snapshot={"flex_kw": {"pool_filter": 0.0}, "battery_kw": 0.0},
        ),
        "error",
        "swimspa_filter_should_run_missing",
        id="S8_swimspa_filter_missing",
    ),
]


@pytest.fixture
def rules_doc() -> dict:
    return load_deviation_rules(RULES_PATH)


@pytest.mark.parametrize(
    ("scenario_id", "entry", "expected_category", "expected_rule_id"),
    SCENARIOS,
)
def test_scenario_catalog(
    rules_doc: dict,
    scenario_id: str,
    entry: dict,
    expected_category: str | None,
    expected_rule_id: str | None,
) -> None:
    closed = entry.get("closed_interval")
    if closed is None:
        events = evaluate_entry_deviations(entry, rules_doc=rules_doc)
    else:
        slot = slot_key(datetime.fromisoformat(entry["completed_at"]))
        events = evaluate_entry_deviations(
            entry,
            rules_doc=rules_doc,
            slot_start=slot,
            closed_by_interval={closed_interval_key(slot): closed},
        )
    if expected_category is None:
        assert events == [], f"{scenario_id}: erwartet kein Icon"
        return
    assert len(events) == 1, f"{scenario_id}: {events!r}"
    assert events[0].category == expected_category
    assert events[0].rule_id == expected_rule_id
