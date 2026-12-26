"""Characterization tests for the wave-2 complexity splits (group D).

Pin today's behaviour of ``cop_curve_from_points``, ``_add_soc_anchor_constraints``, the
standby powerstation helpers and the target resolvers in ``optimizer.targets`` before and
after their split into helpers (internal doc complexity-gate-15 § 3.4).
"""
from __future__ import annotations

import logging
from datetime import date, datetime

import pytest

import config
import optimizer.milp_model as milp_model
import optimizer.targets as targets
from data import consumer_targets
from house_config.powerstation import ROLE_STANDBY_BACKUP
from integrations import ehal_live
from optimizer.heat_pump_cop import cop_curve_from_points
from optimizer.milp import _build_milp_model
from optimizer.powerstation_standby import (
    SOURCE_BATTERY,
    SOURCE_GRID,
    advance_physical_standby_soc_after_slot,
    apply_standby_load_relief,
    collect_standby_packs,
)

# --- cop_curve_from_points ---------------------------------------------------------------


def _pt(source: float, sink: float, cop: float) -> dict:
    return {"source_c": source, "sink_c": sink, "cop": cop}


def test_cop_curve_valid_grid_sorted():
    curve = cop_curve_from_points(
        [_pt(7, 55, 3.0), _pt(-7, 35, 3.0), _pt(7, 35, 4.5), _pt(-7, 55, 2.0)], label="WP"
    )
    assert curve.source_c == (-7.0, 7.0)
    assert curve.sink_c == (35.0, 55.0)
    assert curve.cop == ((3.0, 2.0), (4.5, 3.0))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (None, "WP: cop_points muss eine nicht leere Liste sein."),
        ([], "WP: cop_points muss eine nicht leere Liste sein."),
        (
            ["x"],
            "WP: cop_points[0] muss ein Objekt mit source_c, sink_c und cop sein.",
        ),
        (
            [{"source_c": 1, "sink_c": 2, "cop": 3, "zz": 1, "aa": 2}],
            "WP: cop_points[0]: unbekannte Felder aa, zz.",
        ),
        ([{"source_c": 1, "sink_c": 2}], "WP: cop_points[0]: cop fehlt oder ist keine Zahl."),
        ([_pt(1, 2, 0)], "WP: cop_points[0]: cop muss > 0 sein (ist 0)."),
        (
            [_pt(1, 2, 3), _pt(1.0, 2.0, 4)],
            "WP: cop_points[1]: Punkt Quelle 1 °C / Senke 2 °C ist doppelt.",
        ),
        (
            [_pt(0, 35, 3), _pt(10, 55, 2)],
            "WP: cop_points bilden kein Raster (jede Quellentemperatur mit jeder "
            "Senkentemperatur); es fehlt: Quelle 0 °C / Senke 55 °C, Quelle 10 °C / Senke 35 °C.",
        ),
        (
            [_pt(0, 35, 3), _pt(0, 55, 3.5)],
            "WP: cop_points bei Quelle 0 °C: der COP steigt von Senke 35 °C auf 55 °C "
            "(3 → 3.5); er muss mit der Senkentemperatur fallen.",
        ),
        (
            [_pt(0, 35, 3), _pt(10, 35, 2.5)],
            "WP: cop_points bei Senke 35 °C: der COP fällt von Quelle 0 °C auf 10 °C "
            "(3 → 2.5); er darf mit der Quellentemperatur nicht fallen.",
        ),
    ],
)
def test_cop_curve_rejects(raw, message):
    with pytest.raises(ValueError) as err:
        cop_curve_from_points(raw, label="WP")
    assert str(err.value) == message


def test_cop_curve_sink_check_runs_before_source_check():
    # Both violations present: the sink-direction message wins.
    raw = [_pt(0, 35, 3), _pt(0, 55, 4), _pt(10, 35, 2), _pt(10, 55, 1)]
    with pytest.raises(ValueError, match="bei Quelle 0 °C"):
        cop_curve_from_points(raw, label="WP")


# --- _add_soc_anchor_constraints ---------------------------------------------------------


def _anchor_model(start_soc: float):
    battery = {
        "battery_capacity_kwh": 5.0,
        "min_soc": 10.0,
        "max_soc": 100.0,
        "max_power_kw": 2.5,
        "efficiency": 0.95,
    }
    matrix = [
        {
            "hour": h,
            "expected_p_pv": 0.0 if h < 4 else 3.0,
            "expected_p_act": 1.0,
            "k_act": 20.0,
            "expected_flex_kw": {},
        }
        for h in range(8)
    ]
    model = _build_milp_model(matrix, 8, battery, start_soc, [], 0.0, {}, None)
    return model, matrix, battery


def _anchor(model, matrix, battery, soc, **kwargs):
    defaults = {
        "soc_hold_index": None,
        "soc_hold_percent": None,
        "sunrise_soc_min_index": None,
        "terminal_soc_percent": None,
    }
    defaults.update(kwargs)
    before = set(model.prob.constraints)
    milp_model._add_soc_anchor_constraints(model, matrix, battery, soc, True, **defaults)
    added = [name for name in model.prob.constraints if name not in before]
    return added, {name: str(model.prob.constraints[name]) for name in added}


def _messages(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == milp_model.logger.name]


def test_anchor_hold_wins_over_sunrise(caplog):
    model, matrix, battery = _anchor_model(50.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(
        model, matrix, battery, 50.0,
        soc_hold_index=2, soc_hold_percent=40.0, sunrise_soc_min_index=4,
        terminal_soc_percent=60.0,
    )
    assert added
    assert _messages(caplog) == ["MILP SOC-Hold: Slot 2 = 40.0 %"]


def test_anchor_sunrise_below_min_skips_pv_only(caplog):
    model, matrix, battery = _anchor_model(5.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(model, matrix, battery, 5.0, sunrise_soc_min_index=4)
    assert added == []
    assert _messages(caplog) == [
        "MILP SOC-Anker Sonnenaufgang: Slot 4 — SoC 5.0% < min 10.0%; "
        "skip PV-only so grid can recover to SOC_min"
    ]


def test_anchor_sunrise_reserve_build_skips_pv_only(caplog, monkeypatch):
    calls = []

    def fake_reserve(model, index):
        calls.append(index)
        return 0.25

    monkeypatch.setattr(milp_model, "_reserve_build_before", fake_reserve)
    model, matrix, battery = _anchor_model(50.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(model, matrix, battery, 50.0, sunrise_soc_min_index=4)
    assert added == []
    assert calls == [4]
    assert _messages(caplog) == [
        "MILP SOC-Anker Sonnenaufgang: Slot 4 — virtual reserve floor needs 0.250 kWh more "
        "before it; skip PV-only so grid can build the reserve"
    ]


def test_anchor_sunrise_below_min_still_computes_reserve(monkeypatch):
    calls = []
    monkeypatch.setattr(
        milp_model, "_reserve_build_before", lambda model, index: calls.append(index) or 1.0
    )
    model, matrix, battery = _anchor_model(5.0)
    _anchor(model, matrix, battery, 5.0, sunrise_soc_min_index=3)
    assert calls == [3]


def test_anchor_sunrise_pv_only(caplog):
    model, matrix, battery = _anchor_model(50.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(model, matrix, battery, 50.0, sunrise_soc_min_index=4)
    assert added
    assert _messages(caplog) == [
        "MILP SOC-Anker Sonnenaufgang: Slot 4 PV-only charge (no hard SOC_min eq)"
    ]


def test_anchor_terminal(caplog):
    model, matrix, battery = _anchor_model(50.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(model, matrix, battery, 50.0, terminal_soc_percent=60.0)
    assert len(added) == 1
    assert _messages(caplog) == ["MILP End-SoC-Randbedingung: 60.0 % (aktuell 50.0 %)"]


def test_anchor_none_adds_nothing(caplog):
    model, matrix, battery = _anchor_model(50.0)
    caplog.set_level(logging.INFO, logger=milp_model.logger.name)
    added, _ = _anchor(model, matrix, battery, 50.0, soc_hold_index=2)
    assert added == []
    assert _messages(caplog) == []


# --- collect_standby_packs ---------------------------------------------------------------


def _ps(ps_id: str, **extra) -> dict:
    base = {
        "id": ps_id,
        "type": "powerstation",
        "backing": "physical",
        "role": ROLE_STANDBY_BACKUP,
        "attached_consumer_ids": ["nas"],
        "battery_capacity_kwh": 1.0,
        "battery_max_charge_power_kw": 0.8,
    }
    base.update(extra)
    return base


def test_collect_standby_packs_filters_and_shapes(caplog):
    caplog.set_level(logging.INFO)
    stations = {
        "a": "not a dict",
        "b": {"id": "house", "type": "house"},
        "c": _ps("other_role", role="ups"),
        "d": _ps("   "),
        "e": _ps("virt", backing=None),
        "f": _ps(
            " good ",
            attached_consumer_ids=["nas", "pc"],
            battery_efficiency=0.9,
            battery_min_soc=15.0,
            battery_max_soc=90.0,
            limits_from_live=True,
        ),
        "g": _ps("noeff", attached_consumer_ids=[], efficiency=0.8),
    }
    packs = collect_standby_packs(
        powerstations=stations,
        appliances=[
            {"id": "nas", "default_power_kw": 0.1},
            {"id": "pc", "nominal_power_kw": 0.2},
            {"id": " "},
            "junk",
        ],
        telemetry={"ess.good.get_ess_soc_max": 80.0, "unrelated": 1.0},
    )
    assert [p["powerstation_id"] for p in packs] == ["good", "noeff"]
    good, noeff = packs
    assert list(good) == [
        "powerstation_id", "backing", "role", "load_kw", "capacity_kwh",
        "max_charge_power_kw", "min_soc", "max_soc", "efficiency",
        "attached_consumer_ids", "battery",
    ]
    assert good["load_kw"] == pytest.approx(0.30000000000000004)
    assert good["max_soc"] == 80.0
    assert good["min_soc"] == 15.0
    assert good["efficiency"] == 0.9
    assert good["battery"] is stations["f"]
    assert noeff["load_kw"] == pytest.approx(0.2)
    assert noeff["efficiency"] == 0.8
    assert noeff["max_soc"] == 100.0
    assert any("skip virtual standby_backup powerstation 'virt'" in r.getMessage()
               for r in caplog.records)


def test_collect_standby_packs_list_input_no_telemetry():
    packs = collect_standby_packs(powerstations=[_ps("x")], appliances=None, telemetry=None)
    assert packs[0]["load_kw"] == 0.0
    assert packs[0]["max_charge_power_kw"] == 0.8
    assert collect_standby_packs(powerstations=None) == []


def test_collect_standby_packs_empty_telemetry_slice():
    packs = collect_standby_packs(powerstations=[_ps("x")], telemetry={"foo": 1.0})
    assert packs[0]["max_soc"] == 100.0


# --- apply_standby_load_relief -----------------------------------------------------------


def test_apply_standby_load_relief_mixed():
    matrix = [
        {"expected_p_act": 1.0},
        {"expected_p_act": 0.05},
        {"other": 1},
        {"expected_p_act": None},
        {"expected_p_act": 2.0},
    ]
    plans = {
        "a": {
            "source_select": [SOURCE_BATTERY, SOURCE_BATTERY, SOURCE_GRID, SOURCE_GRID],
            "charge_kw": [0.3, 0.0, 0.5, 0.7],
            "load_kw": 0.2,
        },
        "b": {
            "source_select": [SOURCE_GRID, SOURCE_GRID, SOURCE_GRID],
            "charge_kw": [0.1, -0.4],
            "load_kw": None,
        },
        "c": {"source_select": None, "charge_kw": None, "load_kw": 1.0},
    }
    out = apply_standby_load_relief(matrix, plans)
    assert out is not matrix
    assert [r.get("expected_p_act") for r in out] == [
        pytest.approx(1.0 - 0.2 + 0.1),
        0.0,
        None,
        0.7,
        2.0,
    ]
    assert out[0]["expected_p_act"] == (1.0 - 0.2) + 0.1
    assert "expected_p_act" not in out[2]
    assert matrix[0]["expected_p_act"] == 1.0


def test_apply_standby_load_relief_passthrough():
    matrix = [{"expected_p_act": 1.0}]
    assert apply_standby_load_relief(matrix, {}) is matrix
    assert apply_standby_load_relief([], {"a": {}}) == []


# --- advance_physical_standby_soc_after_slot ---------------------------------------------


def test_advance_standby_soc_cases():
    soc = {"island": 50.0, "charge": 50.0, "nocap": 50.0, "short": 50.0, "nocharge": 99.0,
           "untouched": 42.0}
    plans = {
        "island": {"source_select": [SOURCE_BATTERY], "charge_kw": [1.0], "load_kw": 0.4},
        "charge": {"source_select": [SOURCE_GRID], "charge_kw": [0.6], "load_kw": 0.4},
        "nocap": {"source_select": [SOURCE_GRID], "charge_kw": [0.6]},
        "short": {"source_select": [], "charge_kw": []},
        "nocharge": {"source_select": [SOURCE_GRID], "charge_kw": [], "load_kw": None},
        "missing": {"source_select": [SOURCE_GRID]},
    }
    packs = {
        "island": {"capacity_kwh": 2.0, "efficiency": 0.9, "min_soc": 20.0, "max_soc": 95.0},
        "charge": {"capacity_kwh": 2.0},
        "nocap": {"capacity_kwh": 0.0},
        "short": {"capacity_kwh": 2.0},
        "nocharge": {"capacity_kwh": 1.0, "max_soc": 90.0},
    }
    advance_physical_standby_soc_after_slot(
        soc, plans=plans, packs_by_id=packs, slot_index=0, dt_h=0.25
    )
    e_island = max(0.4, min(1.9, 1.0 + (0.0 * 0.9 - 0.4 / 0.9) * 0.25))
    e_charge = max(0.0, min(2.0, 1.0 + (0.6 * 0.95 - 0.0 / 0.95) * 0.25))
    e_noch = max(0.0, min(0.9, max(0.0, min(0.9, 0.99)) + 0.0))
    assert soc == {
        "island": (e_island / 2.0) * 100.0,
        "charge": (e_charge / 2.0) * 100.0,
        "nocap": 50.0,
        "short": 50.0,
        "nocharge": (e_noch / 1.0) * 100.0,
        "untouched": 42.0,
    }


def test_advance_standby_soc_noop_and_bad_dt():
    soc = {"a": 10.0}
    advance_physical_standby_soc_after_slot(soc, plans={}, packs_by_id={}, slot_index=0, dt_h=0.25)
    assert soc == {"a": 10.0}
    with pytest.raises(ValueError):
        advance_physical_standby_soc_after_slot(
            soc, plans={}, packs_by_id={}, slot_index=0, dt_h=0.0
        )


# --- resolve_daily_target_kwh ------------------------------------------------------------


@pytest.fixture
def target_stubs(monkeypatch):
    calls: dict[str, list] = {"historical": [], "daily": [], "schedule": []}

    def historical(day):
        calls["historical"].append(day)
        return {"ev": 7.5}

    def daily(target_date):
        calls["daily"].append(target_date)
        return {"ev": 3.25}

    def schedule(consumer, when, capacity_kwh):
        calls["schedule"].append((when, capacity_kwh))
        return calls.get("schedule_value", [None])[0]

    monkeypatch.setattr(consumer_targets, "resolve_historical_consumer_daily_targets", historical)
    monkeypatch.setattr(consumer_targets, "resolve_consumer_daily_targets", daily)
    monkeypatch.setattr(ehal_live, "resolve_consumer_battery_capacity_kwh", lambda c: 60.0)
    monkeypatch.setattr(config.Config, "target_kwh_from_day_schedule", staticmethod(schedule))
    monkeypatch.setattr(targets, "planning_now", lambda: datetime(2026, 3, 4, 8, 0))
    return calls


D1 = date(2026, 1, 2)


def test_daily_target_override_by_day(target_stubs):
    c = {"id": "ev"}
    assert targets.resolve_daily_target_kwh(c, {D1: {"ev": 4}}, D1, True) == 4.0
    assert targets.resolve_daily_target_kwh(c, {D1: {"x": 4}, "ev": 2}, D1, True) == 2.0
    assert targets.resolve_daily_target_kwh(c, {D1: [1], "ev": 2}, D1, True) == 2.0
    assert targets.resolve_daily_target_kwh(c, {"ev": 2}, None, True) == 2.0
    assert target_stubs["historical"] == []


def test_daily_target_logged_fallthrough(target_stubs):
    c = {"id": "ev"}
    assert targets.resolve_daily_target_kwh(c, {"x": 1}, None, True) == 0.0
    assert targets.resolve_daily_target_kwh(c, {"x": 1}, D1, True) == 7.5
    assert targets.resolve_daily_target_kwh({"id": "zz"}, None, D1, True) == 0.0
    assert target_stubs["historical"] == [D1, D1]


def test_daily_target_historical_source(target_stubs):
    c = {"id": "ev", "daily_target_source": "historical"}
    assert targets.resolve_daily_target_kwh(c, {"ev": 9}, D1, False, None, 1.5) == 1.5
    assert targets.resolve_daily_target_kwh(c, {"ev": 9}, D1, False, None, None) == 3.25


def test_daily_target_schedule(target_stubs):
    c = {"id": "ev", "charging_schedule": {"enabled": True}}
    target_stubs["schedule_value"] = [11]
    assert targets.resolve_daily_target_kwh(c, None, D1) == 11.0
    assert target_stubs["schedule"] == [(datetime(2026, 1, 2, 12, 0), 60.0)]
    target_stubs["schedule_value"] = [None]
    ref = datetime(2026, 1, 2, 18, 30)
    assert targets.resolve_daily_target_kwh(c, None, None, False, ref) == 3.25
    assert target_stubs["schedule"][-1] == (ref, 60.0)
    assert target_stubs["daily"] == [date(2026, 3, 4)]


def test_daily_target_config_default(target_stubs):
    assert targets.resolve_daily_target_kwh({"id": "zz", "daily_target_kwh": 2.5}, None) == 2.5
    assert targets.resolve_daily_target_kwh({"id": "zz"}, None) == 0.0
    c = {"id": "ev", "daily_target_source": "loxone", "charging_schedule": {"enabled": True}}
    assert targets.resolve_daily_target_kwh(c, None, D1) == 3.25
    assert target_stubs["schedule"] == []


# --- resolve_matched_baseline_horizon_targets --------------------------------------------


def test_matched_baseline_profile_fill(monkeypatch):
    consumers = [
        {"id": "ev", "charging_schedule": {"enabled": True}},
        {"id": "hist", "daily_target_source": "historical"},
        {"id": "expl", "daily_target_kwh": 2.0},
        {"id": "fill"},
        {"id": "has", "daily_target_kwh": None},
        {"id": "noprof"},
    ]
    monkeypatch.setattr(
        consumer_targets,
        "resolve_horizon_flex_targets_kwh",
        lambda m, consumers: {
            "ev": 5, "hist": 5, "expl": 5, "fill": 1.23456, "has": 5, "noprof": None
        },
    )
    seen = {}

    def base(matrix, daily, flexible_consumers):
        seen["base"] = (matrix, daily, flexible_consumers)
        return {"ev": 1.0, "expl": 0.0, "has": 0.5}

    def limits(t, ctx):
        seen["ctx"] = ctx
        return dict(t)

    monkeypatch.setattr(targets, "resolve_horizon_consumer_targets_kwh", base)
    monkeypatch.setattr(targets, "apply_horizon_charging_limits", limits)
    out = targets.resolve_matched_baseline_horizon_targets(["m"], {"d": 1}, consumers=consumers)
    assert out == {"ev": 1.0, "expl": 0.0, "has": 0.5, "fill": 1.235}
    assert list(out) == ["ev", "expl", "has", "fill"]
    assert seen["ctx"] == {}

    out2 = targets.resolve_matched_baseline_horizon_targets(
        ["m"], None, consumers=consumers, horizon_targets_kwh={"ev": 2.0, "has": -1}
    )
    assert out2 == {
        "ev": 2.0, "hist": 0.0, "expl": 0.0, "fill": 1.235, "has": 1e-3 * 5000, "noprof": 0.0
    }


# --- build_applied_targets_detail --------------------------------------------------------


def test_build_applied_targets_detail_sources(monkeypatch):
    consumers = [
        {"id": "ctx", "name": "Ctx"},
        {"id": "cfg", "name": "Cfg"},
        {"id": "lox", "name": "Lox", "daily_target_source": "loxone_remaining_hours"},
        {"id": "unk", "name": "Unk", "daily_target_source": "weird"},
        {"id": "ta", "name": "TA", "daily_target_source": "thermal_annual"},
        {"id": "tl", "name": "TL", "daily_target_source": "thermal_annual"},
        {"id": "nolabel", "name": "NL"},
    ]
    monkeypatch.setattr(
        targets,
        "resolve_horizon_consumer_targets_kwh",
        lambda m, d: {"ctx": 1.23456, "cfg": 2, "ta": 3.0001},
    )
    monkeypatch.setattr(
        targets,
        "resolve_charging_contexts",
        lambda m, d, consumers: {"ctx": {"source_label": "Ladeplan"}, "nolabel": {"x": 1}},
    )
    monkeypatch.setattr(targets, "apply_horizon_charging_limits", lambda t, c: dict(t))
    monkeypatch.setattr(
        targets,
        "_live_thermal_annual_label",
        lambda c, m: "thermal_annual (Hausplan Live)" if c["id"] == "tl" else None,
    )
    rows = targets.build_applied_targets_detail([{"x": 1}], None, consumers=consumers)
    assert rows == [
        {"id": "ctx", "name": "Ctx", "target_kwh": 1.235, "source": "Ladeplan"},
        {"id": "cfg", "name": "Cfg", "target_kwh": 2.0, "source": "config.json"},
        {"id": "lox", "name": "Lox", "target_kwh": 0.0, "source": "loxone (Sollstunden)"},
        {"id": "unk", "name": "Unk", "target_kwh": 0.0, "source": "weird"},
        {"id": "ta", "name": "TA", "target_kwh": 3.0,
         "source": "thermal_annual (HDD-Tagesziel)"},
        {"id": "tl", "name": "TL", "target_kwh": 0.0, "source": "thermal_annual (Hausplan Live)"},
        {"id": "nolabel", "name": "NL", "target_kwh": 0.0, "source": "config.json"},
    ]
    assert list(rows[0]) == ["id", "name", "target_kwh", "source"]

    profile = targets.build_applied_targets_detail(
        [{"consumption_mode": "profile_spec"}], None, consumers=consumers,
        horizon_targets_kwh={"cfg": 4.0},
    )
    assert [r["source"] for r in profile] == ["Ladeplan"] + ["Hausprofil (profile_spec)"] * 6
    assert [r["target_kwh"] for r in profile] == [0.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    logged = targets.build_applied_targets_detail(
        [{"consumption_mode": "logged_day"}], None, consumers=consumers
    )
    assert [r["source"] for r in logged][1:] == ["geloggt (historischer Tag)"] * 6

    assert targets.build_applied_targets_detail([], None, consumers=[]) == []
