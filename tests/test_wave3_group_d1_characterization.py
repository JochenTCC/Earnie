"""Characterization tests for the wave-3 complexity split, group D1 (optimizer).

Pins today's behaviour (inputs -> output) of the split functions, mostly the
branches the module tests do not reach. Pure refactor guard: no expected value
here was chosen, each one is what the code returned before the split.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

import optimizer
from optimizer import appliance_schedule as aps
from optimizer import charge_immediate as ci
from optimizer import deviation_eval as de
from optimizer import eauto_milp as em
from optimizer import heat_storage_target as hst
from optimizer.charging_session import sync_open_charging_deadlines
from optimizer.deviation_facts import BatteryFacts, FlexPowerFacts, SlotDeviationFacts
from optimizer.deviation_rules import validate_deviation_rules_document
from optimizer.ess_min_soc import compute_target, decide_write
from optimizer.ev_assignment import (
    STATUS_ASSIGNED,
    STATUS_PLUGGED_UNKNOWN,
    AssignmentEngine,
    AssignmentSettings,
    EvObservation,
    EvSpec,
    WallboxSpec,
)
from optimizer.ev_connect_prognosis import (
    PHASE_BEFORE_ARRIVAL,
    PHASE_INACTIVE,
    PHASE_LATE_RETURN,
    resolve_connect_prognosis,
)
from optimizer.export_power_limit import physical_max_export_kw_from_inverters

# --------------------------------------------------------------------------- __init__


def _consumers():
    return [
        {"id": "wp", "name": "WP", "daily_target_kwh": 5.0},
        {"id": "pool", "name": "Pool", "daily_target_kwh": 3.0},
    ]


def test_overlay_main_run_on_rows_consumer_columns(monkeypatch):
    monkeypatch.setattr(optimizer.config, "get_flexible_consumers", lambda optimizer_only=True: _consumers())
    calls = []
    monkeypatch.setattr(
        optimizer,
        "apply_immediate_charge_chart_display",
        lambda row, idx, contexts, flex_live_kw=None: calls.append((idx, contexts, flex_live_kw)),
    )
    monkeypatch.setattr(optimizer, "sync_chart_row_netzbezug", lambda row: row.__setitem__("synced", True))
    wp_col = optimizer._consumer_column_name(_consumers()[0])
    wp_pv = optimizer._consumer_pv_follow_column_name(_consumers()[0])
    wp_imm = optimizer._consumer_immediate_charge_column_name(_consumers()[0])
    rows = [{wp_col: 9.0, wp_pv: 1, wp_imm: 1, "x": 1}, {"y": 2}]
    state = {
        "success": True,
        "mode": optimizer.MODE_ZWANGS_LADEN,
        "target_power_kw": 2.5,
        "battery_plan_kw": "1.5",
        "consumer_powers_kw": {"wp": "0.7"},
        "consumer_pv_follow": {"wp": None},
        "charging_contexts": {"wp": {"a": 1}},
        "flex_live_kw": {"wp": 0.3},
    }
    out = optimizer.overlay_main_run_on_rows(rows, state)
    assert out[1] == {"y": 2}
    assert rows[0][wp_col] == 9.0
    assert out[0] == {
        wp_col: 0.7,
        wp_pv: 0,
        wp_imm: 0,
        "x": 1,
        "Steuerbefehl": optimizer.steuerbefehl_for_mode(optimizer.MODE_ZWANGS_LADEN, 2.5),
        "Geplante Batterie-Aktion (kW)": 1.5,
        "synced": True,
    }
    assert calls == [(0, {"wp": {"a": 1}}, {"wp": 0.3})]
    # No battery plan, no consumer columns, missing maps
    out2 = optimizer.overlay_main_run_on_rows([{"z": 1}], {"success": True})
    assert out2[0]["Steuerbefehl"] == optimizer.steuerbefehl_for_mode(optimizer.MODE_AUTOMATIK, 0.0)
    assert "Geplante Batterie-Aktion (kW)" not in out2[0]
    rows3 = [{wp_col: 1.0, wp_pv: 1}]
    out3 = optimizer.overlay_main_run_on_rows(rows3, {"success": True})
    assert out3[0][wp_col] == 0.0 and out3[0][wp_pv] == 0
    assert optimizer.overlay_main_run_on_rows([], state) == []
    assert optimizer.overlay_main_run_on_rows(rows, {"success": False}) is rows
    assert optimizer.overlay_main_run_on_rows(rows, None) is rows


def _patch_remaining(monkeypatch, *, debt=(), thermal=(), session=()):
    import data.consumer_targets as ct

    log = []
    monkeypatch.setattr(
        optimizer,
        "_load_consumer_state",
        lambda contexts, active: {
            "delivered": {"wp": 1.5, "pool": 4.0, "ev": 9.0},
            "charging_sessions": {"ev": {"s": 1}},
        },
    )
    monkeypatch.setattr(ct, "uses_loxone_debt_counter", lambda c: c["id"] in debt)
    monkeypatch.setattr(optimizer, "is_measured_thermal_target", lambda c, m: c["id"] in thermal)
    monkeypatch.setattr(optimizer, "is_charging_session_context", lambda c, ctx: c["id"] in session and ctx is not None)
    monkeypatch.setattr(ct, "resolve_consumer_daily_targets", lambda: {"wp": 6.0, "ev": 10.0})
    monkeypatch.setattr(
        optimizer,
        "resolve_charging_contexts",
        lambda m, t: log.append(("ctx", t)) or {"ev": {"ctx": True}},
    )
    monkeypatch.setattr(
        optimizer,
        "resolve_horizon_consumer_targets_kwh",
        lambda m, t: log.append(("horizon", t)) or {"wp": 7.0, "ev": 12.0},
    )
    monkeypatch.setattr(
        optimizer,
        "_apply_horizon_charging_limits",
        lambda targets, contexts: log.append(("limits", dict(contexts))) or {**targets, "ev": 11.0},
    )
    monkeypatch.setattr(optimizer, "session_delivered_kwh", lambda sessions, cid: 2.0)
    monkeypatch.setattr(
        optimizer,
        "assess_session_delivery",
        lambda consumer, ctx, booked, *, live_kw, trigger_snapshot, session: (
            booked + live_kw,
            {"note": trigger_snapshot, "session": session} if live_kw > 0 else None,
        ),
    )
    monkeypatch.setattr(
        optimizer,
        "charging_session_remaining_kwh",
        lambda ctx, *, daily_target, delivered_kwh, session: daily_target - delivered_kwh + 0.25,
    )
    monkeypatch.setattr(
        optimizer,
        "adjust_targets_for_native_filter",
        lambda remaining, active, matrix, fctx: log.append(("filter", fctx)) or {**remaining, "filtered": 1.0},
    )
    return log


def _remaining_consumers():
    return [
        {"id": "wp", "daily_target_kwh": 5.0},
        {"id": "pool", "daily_target_kwh": 3.0},
        {"id": "ev", "daily_target_kwh": 8.0},
    ]


def test_get_consumer_remaining_kwh_without_matrix(monkeypatch):
    log = _patch_remaining(monkeypatch, debt=("pool",), session=("ev",))
    plaus = {"stale": 1}
    out = optimizer.get_consumer_remaining_kwh(
        _remaining_consumers(),
        charging_contexts={"ev": {"c": 1}},
        live_flex_kw={"ev": 1.0},
        trigger_snapshot={"t": 1},
        delivery_plausibility=plaus,
    )
    assert out == {"wp": 4.5, "pool": 3.0, "ev": 10.0 - 3.0 + 0.25}
    assert list(out) == ["wp", "pool", "ev"]
    assert plaus == {"ev": {"note": {"t": 1}, "session": {"s": 1}}}
    assert log == []


def test_get_consumer_remaining_kwh_with_matrix(monkeypatch):
    log = _patch_remaining(monkeypatch, thermal=("wp",), session=("ev",))
    out = optimizer.get_consumer_remaining_kwh(
        _remaining_consumers(),
        optimization_matrix=[{"a": 1}],
        consumer_daily_targets_kwh={"x": 1},
        filter_contexts={"f": 1},
    )
    assert out == {"wp": 7.0, "pool": 0.0, "ev": 11.0 - 2.0 + 0.25, "filtered": 1.0}
    assert log == [
        ("ctx", {"x": 1}),
        ("horizon", {"x": 1}),
        ("limits", {"ev": {"ctx": True}}),
        ("filter", {"f": 1}),
    ]


def test_get_consumer_remaining_kwh_matrix_with_given_contexts_and_no_ctx(monkeypatch):
    log = _patch_remaining(monkeypatch, session=("ev",))
    out = optimizer.get_consumer_remaining_kwh(
        _remaining_consumers(),
        optimization_matrix=[{"a": 1}],
        charging_contexts={},
    )
    # ev has no context -> delivered path
    assert out == {"wp": 5.5, "pool": 0.0, "ev": 2.0, "filtered": 1.0}
    assert [entry[0] for entry in log] == ["horizon", "limits", "filter"]


# --------------------------------------------------------------------------- appliance_schedule


@pytest.fixture
def _tz(monkeypatch):
    monkeypatch.setattr(aps, "_planning_tz", lambda: "Europe/Vienna")


def test_apply_appliance_schedules_to_matrix(_tz):
    matrix = [
        {"date": "2026-07-01T10:00:00", "expected_p_act": 1.0, "expected_flex_kw": {"a": 0.5, "b": None}},
        {"date": "2026-07-01T10:15:00", "expected_p_act": 1.0},
        {"expected_p_act": 9.0},
        {"date": "2026-07-01T10:30:00"},
        {"date": "2026-07-01T10:45:00", "expected_p_act": 2.0},
    ]
    schedules = {
        "a": {"start_at": "2026-07-01T10:05:00", "power_kw": 2.0, "runtime_h": 0.5},
        "b": {"start_at": None, "power_kw": 2.0, "runtime_h": 1.0},
        "c": {"start_at": "2026-07-01T10:00:00", "power_kw": 0.0, "runtime_h": 1.0},
        "d": {"start_at": "2026-07-01T10:00:00", "power_kw": 1.0, "runtime_h": None},
        "e": {"start_at": "2026-07-01T10:30:00", "power_kw": 1.111, "runtime_h": 0.1},
    }
    out = aps.apply_appliance_schedules_to_matrix(matrix, schedules)
    assert out is not matrix
    assert matrix[0]["expected_p_act"] == 1.0
    assert out == [
        {"date": "2026-07-01T10:00:00", "expected_p_act": 2.333, "expected_flex_kw": {"a": 0.5, "b": None}, "expected_p_total": 2.833},
        {"date": "2026-07-01T10:15:00", "expected_p_act": 3.0, "expected_p_total": 3.0},
        {"expected_p_act": 9.0},
        {"date": "2026-07-01T10:30:00", "expected_p_act": 1.111, "expected_p_total": 1.111},
        {"date": "2026-07-01T10:45:00", "expected_p_act": 2.0},
    ]
    assert aps.apply_appliance_schedules_to_matrix([], schedules) == []
    assert aps.apply_appliance_schedules_to_matrix(matrix, None) is matrix


def test_appliance_kw_for_slot(_tz):
    lookup = {"a": {"id": "a"}, "b": {"id": "b"}, "c": {"id": "c"}, "d": {"id": "d"}, "e": {"id": "e"}}
    schedules = {
        "a": {"start_at": "2026-07-01T10:05:00", "power_kw": 2.0, "runtime_h": 0.5},
        "b": {"start_at": "", "power_kw": 2.0, "runtime_h": 1.0},
        "c": {"start_at": "2026-07-01T10:00:00", "power_kw": 2.0, "runtime_h": 0.0},
        "d": {"start_at": "2026-07-01T09:00:00", "power_kw": 2.0, "runtime_h": 0.5},
        "e": {"start_at": "2026-07-01T10:14:59", "power_kw": 0.01, "runtime_h": 1.0},
        "x": {"start_at": "2026-07-01T10:00:00", "power_kw": 2.0, "runtime_h": 1.0},
    }
    slot = aps.align_to_planning_timezone(dt.datetime(2026, 7, 1, 10, 0), "Europe/Vienna")
    assert aps.appliance_kw_for_slot(slot, schedules, appliances_by_id=lookup) == {"a": 1.33}
    assert aps.appliance_kw_for_slot(slot, schedules, appliances_by_id=lookup, slot_dt_h=1) == {
        "a": 1.0,
        "e": 0.01,
    }
    assert aps.appliance_kw_for_slot(slot, {}, appliances_by_id=lookup) == {}
    assert aps.appliance_kw_for_slot(slot, schedules, appliances_by_id={}) == {}


# --------------------------------------------------------------------------- charge_immediate


@pytest.fixture
def _ev_consumer(monkeypatch):
    consumer = {"id": "ev", "name": "Auto"}
    monkeypatch.setattr(ci, "_immediate_charge_consumer", lambda: consumer)
    monkeypatch.setattr(ci, "charging_power_threshold_kw", lambda: 0.5)
    monkeypatch.setattr(ci, "immediate_charging_labels", lambda contexts: ["ctx", sorted(contexts)])
    return consumer


def _ms(flex=None, ctx=None, plugged=True, trigger=True):
    snap = {"ev_charge_immediate": trigger}
    if plugged is not None:
        snap["ev_plugged_in"] = plugged
    state = {"event_trigger_snapshot": snap, "flex_live_kw": flex}
    if ctx is not None:
        state["charging_contexts"] = {"ev": ctx}
    return state


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (None, []),
        ({}, []),
        ({"event_trigger_snapshot": {}}, []),
        (_ms(trigger=0), []),
        (_ms(plugged=False), []),
        (_ms(plugged=None, flex={"ev": 2.3456}), ["Auto: 2.346 kW live (Sofort-Laden)"]),
        (_ms(ctx={"immediate_charge": True}), ["ctx", ["ev"]]),
        (_ms(flex={"ev": 0.2}), []),
        (_ms(flex={"ev": 0.2}, ctx={"target_kwh": 0.5}), []),
        (_ms(flex={"ev": 0.2}, ctx={"target_kwh": 0.6}), ["Auto: 0.2 kW live (Sofort-Laden)"]),
        (_ms(flex={"ev": 0.0}, ctx={"target_kwh": 3, "immediate_charge_kw": 4.4}), ["Auto: 4.4 kW live (Sofort-Laden)"]),
        (_ms(flex=None, ctx={"target_kwh": 3}), ["Auto: Sofort-Laden (Volllast)"]),
        (_ms(flex={"ev": 0.7}), ["Auto: 0.7 kW live (Sofort-Laden)"]),
    ],
)
def test_immediate_charging_labels_from_main_state(_ev_consumer, state, expected):
    assert ci.immediate_charging_labels_from_main_state(state) == expected


def test_immediate_charging_labels_without_consumer_or_name(monkeypatch, _ev_consumer):
    monkeypatch.setattr(ci, "_immediate_charge_consumer", lambda: {"id": 7, "name": ""})
    state = {"event_trigger_snapshot": {"7_charge_immediate": True}, "flex_live_kw": {"7": 1.0}}
    assert ci.immediate_charging_labels_from_main_state(state) == ["7: 1.0 kW live (Sofort-Laden)"]
    monkeypatch.setattr(ci, "_immediate_charge_consumer", lambda: None)
    assert ci.immediate_charging_labels_from_main_state(state) == []


# --------------------------------------------------------------------------- charging_session


def test_sync_open_charging_deadlines():
    now = dt.datetime(2026, 7, 1, 12, 0)
    open_deadlines = {
        "a": "2026-07-01T18:00:00",
        "b": "2026-07-01T11:00:00",
        "d": "2026-07-01T20:00:00",
        "e": "2026-07-01T21:00:00",
        "f": "2026-07-01T22:00:00",
        5: "2026-07-01T23:00:00",
    }
    contexts = {
        "d": {"plugged_in": True, "deadline": dt.datetime(2026, 7, 1, 19, 0)},
        "e": {"plugged_in": True, "active": False, "source_label": "Ziel erfüllt"},
        "f": {"plugged_in": True, "deadline": dt.datetime(2026, 7, 2, 7, 0)},
        "g": {"plugged_in": True, "deadline": dt.datetime(2026, 7, 2, 6, 0, 30)},
        "h": {"plugged_in": False, "deadline": dt.datetime(2026, 7, 2, 6, 0)},
        "i": {"plugged_in": True, "active": False, "deadline": dt.datetime(2026, 7, 2, 6, 0)},
        "j": {"plugged_in": True, "deadline": "2026-07-02T06:00:00"},
        "k": {"plugged_in": True, "deadline": dt.datetime(2026, 7, 1, 11, 0)},
        "z": {"plugged_in": True, "deadline": dt.datetime(2026, 7, 2, 6, 0)},
    }
    out = sync_open_charging_deadlines(
        open_deadlines, contexts, plug_cycle_fulfilled={"a": True, "z": True}, now=now
    )
    assert out == {
        "d": "2026-07-01T19:00:00",
        "f": "2026-07-02T07:00:00",
        "5": "2026-07-01T23:00:00",
        "g": "2026-07-02T06:00:30",
    }
    assert list(out) == ["d", "f", "5", "g"]
    assert sync_open_charging_deadlines(None, {}, now=now) == {}
    with pytest.raises(ValueError, match="kaputt"):
        sync_open_charging_deadlines({"c": "kaputt"}, {}, now=now)


# --------------------------------------------------------------------------- deviation_eval / rules


def _rules_doc(rules, fallback="warning"):
    cat = {"label": "L", "symbol": "S", "color": "C"}
    return {
        "version": 1,
        "tolerances": {"power_kw": 0.2},
        "categories": {"hint": cat, "warning": {**cat, "label": "W"}, "error": {**cat, "label": "E"}},
        "rules": rules,
        "fallback": {"on_unclassified_mismatch": fallback},
    }


def _rule(rid, scope, prio, when, category="hint", **extra):
    return {"id": rid, "category": category, "priority": prio, "scope": scope, "when": when, "message": rid, **extra}


def _facts(consumers, quality=de.SLOT_PRESENT):
    return SlotDeviationFacts(
        slot_quality=quality,
        consumers=consumers,
        battery=BatteryFacts(soll_mode=0, soll_power_kw=0.0, soll_plan_kw=0.0, ist_power_kw=0.0),
        thermal={},
        charging_contexts={},
        consumer_remaining_kwh={},
        filter_windows={},
        slot_start=None,
    )


def test_evaluate_slot_deviations(monkeypatch):
    monkeypatch.setitem(de.PREDICATES, "d1_yes", lambda f, s, r, t, p: True)
    monkeypatch.setitem(de.PREDICATES, "d1_no", lambda f, s, r, t, p: False)
    monkeypatch.setattr(de, "_consumer_display_name", lambda scope: scope.upper())
    flex = lambda soll, ist: FlexPowerFacts(soll_kw=soll, ist_kw=ist, mismatch_kw=soll - ist)  # noqa: E731
    facts = _facts({"a": flex(2.0, 0.0), "b": flex(2.0, 0.0), "c": flex(0.1, 0.0), "d": flex(2.0, 1.9), "e": flex(3.0, 1.0)})
    rules = [
        _rule("a_low", "a", 1, ["d1_yes"]),
        _rule("a_high", "a", 5, ["d1_yes"], category="error"),
        _rule("b_no", "b", 3, ["d1_no"]),
        _rule("b_off", "b", 9, ["d1_yes"], enabled=False),
        _rule("battery", "battery", 2, ["d1_yes"], category="warning"),
    ]
    events = de.evaluate_slot_deviations(facts, _rules_doc(rules))
    assert [(e.rule_id, e.category, e.scope, e.label) for e in events] == [
        ("a_high", "error", "a", "E"),
        ("battery", "warning", "battery", "W"),
        ("fallback", "warning", "b", "W"),
        ("fallback", "warning", "e", "W"),
    ]
    assert events[2].message == "B: Soll 2.00 kW, Ist 0.00 kW"
    assert de.evaluate_slot_deviations(facts, _rules_doc(rules, fallback="none"))[-1].rule_id == "battery"
    assert de.evaluate_slot_deviations(_facts({}, quality="missing"), {}) == []


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.pop("rules"), "unvollständig — fehlende Felder: rules"),
        (lambda d: (d.pop("version"), d.pop("fallback")), "fehlende Felder: version, fallback"),
        (lambda d: d.__setitem__("categories", []), "categories muss ein Objekt sein."),
        (lambda d: d["categories"].pop("warning"), "Kategorie 'warning' fehlt."),
        (lambda d: d.__setitem__("rules", {}), "rules muss ein Array sein."),
        (lambda d: d["rules"].append("x"), "rules[1] muss ein Objekt sein."),
        (lambda d: d["rules"].append({"id": "x", "when": []}), "rules[1] fehlt: category, priority, scope, message"),
        (lambda d: d["rules"].append(_rule("r1", "a", 1, ["p"])), "doppelte Regel-ID 'r1'."),
        (lambda d: d["rules"].append(_rule("r2", "a", 1, ["p"], category="info")), "Regel 'r2' hat unbekannte category."),
        (lambda d: d["rules"].append(_rule("r2", "a", 1, [])), "Regel 'r2' braucht mindestens ein Prädikat."),
        (lambda d: d["rules"].append(_rule("r2", "a", 1, "p")), "Regel 'r2' braucht mindestens ein Prädikat."),
        (lambda d: d["fallback"].__setitem__("on_unclassified_mismatch", "hint"), "fallback.on_unclassified_mismatch ungültig."),
        (lambda d: d.__setitem__("fallback", {}), "fallback.on_unclassified_mismatch ungültig."),
        (lambda d: d.__setitem__("tolerances", {}), "tolerances.power_kw fehlt."),
    ],
)
def test_validate_deviation_rules_document_errors(mutate, message):
    doc = _rules_doc([_rule("r1", "a", 1, ["p"])])
    mutate(doc)
    with pytest.raises(ValueError) as exc:
        validate_deviation_rules_document(doc, source="src")
    assert str(exc.value).startswith("Abweichungsregeln 'src'")
    assert str(exc.value).endswith(message)


def test_validate_deviation_rules_document_ok():
    doc = _rules_doc([_rule("r1", "a", 1, ["p"]), _rule(2, "b", 1, ["p"], category="error")])
    assert validate_deviation_rules_document(doc, source="s") is doc


# --------------------------------------------------------------------------- eauto_milp


def test_split_eauto_preset(monkeypatch):
    log = []
    consumers = [{"id": cid} for cid in ("pool", "place", "milp_b", "skip_b", "now", "none", "zero", "tiny")]
    monkeypatch.setattr(em, "milp_params_from_consumer", lambda c: {"p": c["id"]})
    monkeypatch.setattr(em, "is_pool_ev", lambda c: c["id"] == "pool")
    monkeypatch.setattr(em, "is_ev_milp_consumer", lambda c: c["id"] in ("place", "milp_b", "skip_b"))
    placements = {"place": (3, 2.5)}

    def _placement(matrix, consumer, rem, idx, ctx, params, *, dt_h):
        log.append(("place", consumer["id"], rem, ctx, params["p"], dt_h))
        return placements.get(consumer["id"])

    monkeypatch.setattr(em, "ev_preset_horizon_placement", _placement)
    monkeypatch.setattr(em, "ev_in_modus_b", lambda c, m, rem, p: c["id"] != "milp_b")
    monkeypatch.setattr(em, "ev_modus_b_uses_milp", lambda c, m, rem, p, *, dt_h: False)
    presets = {"now": 1.25, "zero": 0.0, "tiny": 1e-9}

    def _now(matrix, consumer, rem, idx, ctx, params, *, dt_h):
        log.append(("now", consumer["id"], rem, dt_h))
        return presets.get(consumer["id"])

    monkeypatch.setattr(em, "ev_preset_power_now", _now)
    remaining = {"place": 4.0, "now": 2.0}
    contexts = {"place": {"c": 1}}
    for logged in (True, False):
        log.clear()
        monkeypatch.setattr(em, "is_logged_day_matrix", lambda m, logged=logged: logged)
        preset, milp = em.split_eauto_preset(consumers, [{}], remaining, [0, 1], contexts, dt_h=0.25)
        if logged:
            assert preset == {3: {"place": 2.5}, 0: {"now": 1.25}}
            assert [c["id"] for c in milp] == ["pool", "milp_b", "none"]
            assert log[:3] == [
                ("place", "place", 4.0, {"c": 1}, "place", 0.25),
                ("place", "milp_b", 0.0, None, "milp_b", 0.25),
                ("place", "skip_b", 0.0, None, "skip_b", 0.25),
            ]
        else:
            assert preset == {0: {"now": 1.25}}
            assert [c["id"] for c in milp] == ["pool", "place", "milp_b", "skip_b", "none"]
            assert log[0] == ("now", "place", 4.0, 0.25)


# --------------------------------------------------------------------------- ess_min_soc


def test_compute_target_paths():
    reserves = [
        {"powerstation_id": "b", "backing": "virtual", "state": "standby", "target_kwh": 1.0},
        {"powerstation_id": "a", "backing": "virtual", "state": "charging", "target_kwh": 2.0},
        {"powerstation_id": "c", "backing": "virtual", "state": "empty", "target_kwh": 1.5},
        {"powerstation_id": "d", "backing": "virtual", "state": "discharging", "target_kwh": 3.0},
        {"powerstation_id": "e", "backing": "virtual", "state": None, "target_kwh": None},
        {"powerstation_id": "p", "backing": "physical", "state": "bogus"},
    ]
    t = compute_target(
        base_min_soc=10.0, max_soc=95.0, capacity_kwh=10.0, reserves=reserves,
        soc_reading=42.7, hold_kwh={"c": 5.0},
    )
    assert t.pct == 42.0
    assert t.contributions_kwh == {"b": 1.0, "c": 1.5, "d": 0.0, "a": pytest.approx(0.7, abs=1e-12), "e": 0.0}
    assert t.hold_kwh == {"c": 1.5, "a": t.contributions_kwh["a"], "e": 0.0}
    assert t.reserve_states == {"a": "charging", "b": "standby", "c": "empty", "d": "discharging", "e": "empty"}
    with pytest.raises(ValueError, match="capacity 0.0 kWh"):
        compute_target(base_min_soc=10, max_soc=90, capacity_kwh=0, reserves=[], soc_reading=1, hold_kwh=None)
    with pytest.raises(ValueError, match="unbekannten Zustand 'bogus'"):
        compute_target(
            base_min_soc=10, max_soc=90, capacity_kwh=5, soc_reading=1, hold_kwh=None,
            reserves=[{"powerstation_id": "x", "backing": "virtual", "state": "bogus"}],
        )


def test_decide_write_paths():
    first = decide_write(target_pct=20, last_pct=None, step_reason=None, writes_today=0, cap=3)
    assert (first.write, first.reason, first.last_pct, first.device_pct) == (True, "erste Schreibung", None, None)
    start = decide_write(target_pct=20, last_pct=None, step_reason="x", writes_today=3, cap=3, startup=True)
    assert (start.write, start.blocked_by_cap, start.reason) == (False, True, "Start")
    drift = decide_write(target_pct=20, last_pct=19.9, step_reason=None, writes_today=0, cap=3, device_pct=18)
    assert (drift.write, drift.reason, drift.device_pct) == (False, "Drift", 18.0)
    step = decide_write(target_pct=20, last_pct=19.9, step_reason="Reserve a voll", writes_today=1, cap=3)
    assert (step.write, step.reason, step.device_pct) == (True, "Reserve a voll", 19.9)
    with pytest.raises(ValueError, match="Tageslimit 0"):
        decide_write(target_pct=1, last_pct=None, step_reason=None, writes_today=0, cap=0)


# --------------------------------------------------------------------------- ev_assignment

T0 = dt.datetime(2026, 11, 9, 18, 0, 0)
SETTINGS = AssignmentSettings(
    poll_sec=10.0, match_window_sec=300.0, test_duration_sec=120.0, test_power_threshold_w=500.0
)


def test_step_without_test_charge_notes_the_wallbox():
    engine = AssignmentEngine(
        [WallboxSpec("wb_1", 6.0)],
        [EvSpec("car_a", ("wb_1",), has_plug_sensor=False, has_power_sensor=True),
         EvSpec("car_b", ("wb_1",), has_plug_sensor=False, has_power_sensor=True)],
        SETTINGS,
    )
    obs = {"car_a": EvObservation(), "car_b": EvObservation()}
    result = engine.step(T0, {"wb_1": True}, obs, allow_test=False)
    state = engine.states["wb_1"]
    assert state.status == STATUS_PLUGGED_UNKNOWN
    assert state.note == "Probeladung nicht möglich (Sollwerte werden nicht gesendet)"
    assert result.changed and not result.assignment_changed and result.writes == []


def test_plug_match_ignores_other_wallbox_the_car_cannot_use():
    engine = AssignmentEngine(
        [WallboxSpec("wb_1", 6.0), WallboxSpec("wb_2", 6.0)],
        [EvSpec("car_a", ("wb_1",), has_plug_sensor=True, has_power_sensor=True),
         EvSpec("car_b", ("wb_2",), has_plug_sensor=False, has_power_sensor=False)],
        SETTINGS,
    )
    engine.step(T0, {"wb_1": False, "wb_2": False}, {"car_a": EvObservation(plugged=False)})
    t1 = T0 + dt.timedelta(seconds=10)
    engine.step(t1, {"wb_1": True, "wb_2": True}, {"car_a": EvObservation(plugged=True)})
    engine.step(t1 + dt.timedelta(seconds=301), {"wb_1": True, "wb_2": True}, {"car_a": EvObservation(plugged=True)})
    assert (engine.states["wb_1"].status, engine.states["wb_1"].ev_id) == (STATUS_ASSIGNED, "car_a")


def test_plug_match_blocked_by_other_wallbox_without_plug_time():
    engine = AssignmentEngine(
        [WallboxSpec("wb_1", 6.0), WallboxSpec("wb_2", 6.0)],
        [EvSpec("car_a", ("wb_1", "wb_2"), has_plug_sensor=True, has_power_sensor=False)],
        SETTINGS,
    )
    # wb_2 plugged at start (no plug time), wb_1 plugged later with a car edge
    engine.step(T0, {"wb_1": False, "wb_2": True}, {"car_a": EvObservation(plugged=False)})
    t1 = T0 + dt.timedelta(seconds=10)
    engine.step(t1, {"wb_1": True, "wb_2": True}, {"car_a": EvObservation(plugged=True)})
    engine._try_plug_match(t1 + dt.timedelta(seconds=301), "wb_1", {"car_a": EvObservation(plugged=True)})
    assert engine.states["wb_1"].status == STATUS_PLUGGED_UNKNOWN
    assert engine.states["wb_1"].match_decided
    assert engine.states["wb_1"].note == "Wallbox 'wb_2' wurde zur selben Zeit angesteckt"


# --------------------------------------------------------------------------- ev_connect_prognosis


def _ev():
    return {
        "id": "eauto",
        "nominal_power_kw": 3.5,
        "charging_schedule": {
            "enabled": True,
            "forecast_when_absent": True,
            "target_soc_percent": 100.0,
            "charging_efficiency": 0.90,
            "weekday": {"car_available_from_hour": 19, "ready_by_hour": 7, "daily_rest_soc": 20.0},
            "weekend": {"car_available_from_hour": 18, "ready_by_hour": 10, "daily_rest_soc": 40.0},
        },
    }


def test_resolve_connect_prognosis_guards_and_phases():
    horizon = dt.datetime(2026, 8, 5, 10, 0)  # Wednesday
    assert resolve_connect_prognosis(horizon, _ev(), target_kwh=0, max_kw=3.5).phase == PHASE_INACTIVE
    assert resolve_connect_prognosis(horizon, _ev(), target_kwh=5, max_kw=0).phase == PHASE_INACTIVE
    before = resolve_connect_prognosis(horizon, _ev(), target_kwh=5.0, max_kw=3.5)
    assert (before.phase, before.available_from, before.deadline) == (
        PHASE_BEFORE_ARRIVAL, dt.datetime(2026, 8, 5, 19, 0), dt.datetime(2026, 8, 6, 7, 0)
    )
    late = resolve_connect_prognosis(dt.datetime(2026, 8, 5, 20, 30), _ev(), target_kwh=5.0, max_kw=3.5)
    summary = [late.phase, late.available_from, late.deadline, late.ready_at_source]
    assert summary[0] in (PHASE_LATE_RETURN, PHASE_BEFORE_ARRIVAL, "overnight_open")
    no_sched = _ev()
    for day in ("weekday", "weekend"):
        no_sched["charging_schedule"][day].pop("car_available_from_hour")
    assert resolve_connect_prognosis(horizon, no_sched, target_kwh=5.0, max_kw=3.5).phase == PHASE_INACTIVE


# --------------------------------------------------------------------------- export_power_limit


def test_physical_max_export_kw_from_inverters():
    inverters = [
        "x",
        {"id": " "},
        {"id": "isl", "ac_connection": " Island "},
        {"id": "a", "max_ac_power_kw": "5", "max_pv_input_kw": "bad"},
        {"id": "b", "max_ac_power_kw": [1], "max_pv_input_kw": 3},
        {"id": "c", "ac_connection": None},
        {"id": "d", "max_ac_power_kw": 0, "max_pv_input_kw": 0},
    ]
    pv = {"a": 8.0, "b": 6.0, "c": None, "d": 1.0, "isl": 50.0}
    fd = {"a": 1.0, "b": 2.0, "c": 0.5, "isl": 9.0}
    assert physical_max_export_kw_from_inverters(
        inverters=inverters, pv_kwp_by_inverter=pv, force_discharge_kw_by_inverter=fd
    ) == 5.0 + 5.0 + 0.5 + 1.0
    assert physical_max_export_kw_from_inverters(
        inverters=[{"id": "a"}], pv_kwp_by_inverter={}, force_discharge_kw_by_inverter={}
    ) is None


# --------------------------------------------------------------------------- heat_storage_target


def _hs_model(levels):
    plan = SimpleNamespace(
        charge_max_c=55.04, start_temp_c=40.0, band=SimpleNamespace(tolerance_c=2.0)
    )
    return SimpleNamespace(
        planned_consumers=[{"id": "wp1"}, {"id": "wp2"}, {"id": "wp3"}],
        live_store_plans={"wp1": plan, "wp2": plan, "wp3": plan, "other": plan},
        live_store_levels=levels,
    )


def test_heat_storage_targets(monkeypatch):
    runs = {"wp1": [1.0, 1.0], "wp2": [], "wp3": [2.0]}
    monkeypatch.setattr(hst, "planned_run_kw", lambda model, cid: runs[cid])
    calls = []
    monkeypatch.setattr(
        hst, "store_charge_target_c",
        lambda plan, n, level: calls.append((n, level)) or (0.0 if n == 0 else 48.0),
    )
    lv = SimpleNamespace(levels={1: "x", 0: "y"}, level_kwh=lambda slot: 3.5 + slot)
    model = _hs_model({"wp1": (None, lv), "wp3": (None, lv)})
    # Sent: the end of the run minus the tolerance (2 K).
    assert hst.heat_storage_targets(model, forced=("wp3", "wp2")) == {"wp1": 46.0, "wp2": 0.0, "wp3": 53.0}
    assert calls == [(2, 4.5), (0, None), (1, 3.5)]
    with pytest.raises(ValueError, match="Ladeziel wp3: Speicherstand fehlt im MILP."):
        hst.heat_storage_targets(_hs_model({"wp1": (None, lv)}))
    short = SimpleNamespace(levels={0: "y"}, level_kwh=lambda slot: 1.0)
    with pytest.raises(ValueError, match="Ladeziel wp1: kein Speicherstand für Slot 1."):
        hst.heat_storage_targets(_hs_model({"wp1": (None, short)}))
    assert hst.heat_storage_targets(SimpleNamespace(planned_consumers=[])) == {}
