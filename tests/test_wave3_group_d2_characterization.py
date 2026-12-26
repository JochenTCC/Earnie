"""Characterization tests for the wave-3 complexity splits, group D2 (internal doc complexity-gate-15).

They pin today's behaviour of the split optimizer helpers: inverter AC limit allocation, planned
discharge per inverter, feasible-consumer filter, MILP plan extraction, reserve grouping and
runtime specs, virtual reserve SoC step, powerstation cycle fields, Chart1 SoC advance, booking
rows and the house heat-loss calibration.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from optimizer import inv_ac_power_limit as ial
from optimizer import milp_consumer_delivery as mcd
from optimizer import milp_result as mres
from optimizer import powerstation_reserve as psr
from optimizer import powerstation_soc_chart as pssc
from optimizer import powerstation_writes as psw
from optimizer import sim_horizon_chart_soc as hcs
from optimizer import sim_horizon_run as hrun
from optimizer import thermal_house_rc as thr

# --- scenarios (each returns today's output; shared with the scratch snapshot script) --------


def scenario_allocate_limits(mp, curtail: float):
    mp.setattr(
        ial,
        "raw_pv_kw_by_inverter",
        lambda _row, *, inverters, pv_systems: {"a": 8.0, "b": 4.0, "c": 3.0, "d": 2.0, "h": 1.0},
    )
    inverters = [
        "junk",
        {"id": "a", "max_ac_power_kw": 10.0, "efficiency": 0.95},
        {"id": "b", "efficiency": 0.9},
        {"id": "c", "type": "battery", "max_ac_power_kw": 5.0, "efficiency": 0.95},
        {"id": "d", "max_ac_power_kw": 4.0, "efficiency": 0.95},
        {"id": "e", "efficiency": 0.95},
        {"id": ""},
        {"id": "f", "ac_connection": "island", "max_ac_power_kw": 3.0, "efficiency": 0.95},
        {"id": "g", "max_ac_power_kw": 1.0, "efficiency": 0.97},
        {"id": "h", "efficiency": 0.9},
    ]
    return ial.allocate_inv_ac_limits_kw(
        inverters=inverters,
        writable_ids={"a", "b", "c", "e", "f", "g", "h"},
        plant_curtail_kw=curtail,
        matrix_row={},
        pv_systems=[],
        pv_kwp_by_inverter={"b": 6.0, "g": 2.0},
        force_discharge_kw_by_inverter={"b": 1.0, "c": 2.0},
        planned_discharge_by_inverter={"a": 1.5, "b": 0.5, "g": -1.0},
        planned_charge_by_inverter={},
    )


def scenario_planned_discharge(plan):
    battery_params = [
        "junk",
        {"id": "b1", "inverter_id": "i1"},
        {"id": "b2", "inverter_id": "i1"},
        {"id": "b3", "inverter_id": ""},
        {"id": " b4 ", "inverter_id": "i2"},
        {"id": "", "inverter_id": "i3"},
    ]
    return ial.planned_discharge_kw_by_inverter(plan, battery_params=battery_params)


PLAN_ESS = {
    "ess": {
        "b1": {"p_discharge": 2.0},
        "b2": {"p_discharge": -1.0},
        "b3": {"p_discharge": 5.0},
        "b4 ": {"p_discharge": 1.5},
        "bx": {"p_discharge": 9.0},
        "b5": "junk",
        "b1x": {"p_discharge": None},
    }
}


def scenario_filter_feasible(mp, *, verbose: bool, with_contexts: bool, dt_h: float):
    mp.setattr(
        mcd,
        "schedule_indices_for_consumer",
        lambda matrix, horizon, schedule_indices, consumer, ctx: list(
            consumer.get("_sched", schedule_indices)
        ),
    )
    mp.setattr(
        mcd,
        "consumer_flex_eligible_indices",
        lambda matrix, consumer, indices, ctx, flt: list(consumer.get("_elig", [])),
    )
    mp.setattr(mcd, "deliverable_indices", lambda consumer, indices: list(indices))
    mp.setattr(mcd, "power_limits_kw", lambda consumer: (0.0, float(consumer["max_kw"])))
    mp.setattr(mcd, "charging_schedule_enabled", lambda consumer: bool(consumer.get("_sch_on")))
    consumers = [
        {"id": "zero", "name": "Zero", "max_kw": 1.0},
        {"id": "off", "name": "Off", "max_kw": 1.0},
        {"id": "ok", "name": "Ok", "max_kw": 2.0, "_elig": [0, 1]},
        {"id": "short", "name": "Short", "max_kw": 1.0, "_elig": [2], "_sch_on": True},
        {"id": "filt", "name": "Filt", "max_kw": 1.0, "_elig": [1]},
        {"id": "therm", "name": "Therm", "max_kw": 0.5, "daily_target_source": "thermal_annual"},
        {"id": "noelig", "name": "NoElig", "max_kw": 1.0, "_sched": [0, 1, 2]},
        {"id": "plain", "name": "Plain", "max_kw": 0.1},
    ]
    remaining = {"off": 1.0, "ok": 3.0, "short": 5.0, "filt": 4.0, "therm": 9.0, "noelig": 2.0, "plain": 7.0}
    contexts = {"off": {"active": False}, "ok": {"active": True}} if with_contexts else None
    filters = {"filt": {"blocked_indices": [0]}} if with_contexts else None
    out = mcd.filter_feasible_consumers(
        consumers,
        remaining,
        [{}, {}, {}, {}],
        [0, 1, 2, 3],
        verbose,
        contexts,
        filters,
        dt_h=dt_h,
    )
    return [c["id"] for c in out]


class _V:
    def __init__(self, value):
        self.varValue = value


def scenario_extract_plan(variant: str):
    base = SimpleNamespace(
        p_grid_buy=[_V(1.0), _V(None)],
        p_grid_sell=[_V(0.0), _V(2.0)],
        p_charge=[_V(None), _V(3.0)],
        p_discharge=[_V(4.0), _V(0.5)],
    )
    if variant == "full":
        base.p_pv_curtail = [_V(0.25), _V(None)]
        base.import_cap_slack = [None, _V(0.7)]
        base.import_cap_limits = [3.0, 4]
        base.ess_ids = ["e1", "e2", "e3"]
        base.p_charge_by_ess = {"e1": [_V(1.0), _V(2.0)], "e2": [_V(5.0), _V(6.0)], "e3": []}
        base.p_discharge_by_ess = {"e1": [_V(None), _V(0.1)], "e3": [_V(1.0), _V(1.0)]}
    elif variant == "ess_all_missing":
        base.p_pv_curtail = []
        base.import_cap_slack = []
        base.ess_ids = ["e1"]
        base.p_charge_by_ess = {"e1": []}
        base.p_discharge_by_ess = {"e2": [_V(1.0)]}
    elif variant == "no_discharge_map":
        base.ess_ids = ["e1"]
        base.p_charge_by_ess = {"e1": [_V(1.0), _V(1.0)]}
        base.p_discharge_by_ess = None
    return {h: mres._extract_milp_plan_at(base, h) for h in (0, 1)}


def scenario_group_reserves(warn: bool):
    ps_by_id = {
        "ps1": {"id": "ps1", "type": "powerstation"},
        "ps2": {"id": "ps2", "type": "powerstation", "role": "standby_backup"},
        "house": {"id": "house", "type": "house"},
        "ps3": {"id": "ps3", "type": "powerstation", "role": ""},
    }
    appliances = [
        {"id": "a1", "mode": "reserve", "powerstation_id": " ps1 "},
        {"id": "a2", "mode": "auto", "powerstation_id": "ps1"},
        {"id": "a3", "mode": "reserve", "powerstation_id": ""},
        {"id": "a4", "mode": "reserve", "powerstation_id": "missing"},
        {"id": "a5", "mode": "reserve", "powerstation_id": "house"},
        {"id": "a6", "mode": "reserve", "powerstation_id": "ps2"},
        {"id": "a7", "mode": "reserve", "powerstation_id": "ps3"},
        {"id": "a8", "mode": "reserve", "powerstation_id": "ps1"},
        {"id": "a9", "mode": None, "powerstation_id": "ps1"},
    ]
    groups = psr._group_reserve_appliances(appliances, ps_by_id, warn=warn)
    return {k: [a["id"] for a in v] for k, v in groups.items()}


def scenario_collect_reserves(mp, *, as_dict: bool, learned):
    states = {
        "ps1": {
            "state": "standby",
            "stored_kwh": 1.0,
            "target_kwh": 2.0,
            "trigger_active": True,
            "refill_opened_at": "2026-11-01T00:00:00+00:00",
            "learned_kwh": 1.5,
            "fill_basis_price": 0.2,
            "fill_basis_at": "2026-11-01T01:00:00+00:00",
        },
        "ps3": {
            "state": "charging",
            "stored_kwh": 0.5,
            "target_kwh": 1.0,
            "refill_opened_at": "2026-11-01T00:00:00+00:00",
        },
    }
    saved: list[dict] = []
    mp.setattr(psr, "load_reserve_states", lambda: states)
    mp.setattr(psr, "save_reserve_states", lambda s: saved.append(s))
    powerstations = [
        {"id": "ps1", "type": "powerstation", "backing": "physical", "battery_capacity_kwh": 1.2,
         "battery_max_charge_power_kw": 0.8},
        {"id": "ps3", "type": "powerstation", "max_charge_power_kw": 0.4},
        {"id": "ps4", "type": "powerstation", "role": "single_use"},
        "junk",
    ]
    appliances = [
        {"id": "a1", "mode": "reserve", "powerstation_id": "ps1", "default_power_kw": 2.0,
         "default_runtime_h": 1.0},
        {"id": "a3", "mode": "reserve", "powerstation_id": "ps3", "default_power_kw": 1.0,
         "default_runtime_h": 0.5},
        {"id": "", "mode": "reserve", "powerstation_id": "ps3", "default_power_kw": 1.0,
         "default_runtime_h": 1.0},
        {"mode": "reserve", "powerstation_id": "ps4", "default_power_kw": 0.5,
         "default_runtime_h": 2.0},
    ]
    if as_dict:
        ps_arg = {str(p["id"]): p for p in powerstations if isinstance(p, dict)}
    else:
        ps_arg = powerstations
    active = psr.collect_active_reserves(
        appliances=appliances, powerstations=ps_arg, learned_kwh_by_ps=learned
    )
    for spec in active:
        if spec["powerstation_id"] == "ps4":
            assert isinstance(spec["refill_opened_at"], str)
            spec["refill_opened_at"] = "<now>"
    return active, len(saved)


def scenario_collect_reserves_empty(mp):
    saved: list[dict] = []
    mp.setattr(psr, "load_reserve_states", lambda: {})
    mp.setattr(psr, "save_reserve_states", lambda s: saved.append(s))
    return psr.collect_active_reserves(appliances=[], powerstations=[]), len(saved)


def _virtual_entries():
    return [
        {"powerstation_id": "v1", "state": "charging", "stored_kwh": 0.5, "target_kwh": 2.0,
         "capacity_kwh": 4.0, "asap_charge_kwh": 1.5},
        {"powerstation_id": "v2", "state": "empty", "stored_kwh": 0.0, "target_kwh": 1.0,
         "capacity_kwh": 2.0, "asap_charge_kwh": 1.0},
        {"powerstation_id": "v3", "state": "discharging", "stored_kwh": 1.0, "target_kwh": 1.5,
         "capacity_kwh": 3.0, "asap_charge_kwh": 0.0},
        {"powerstation_id": "v4", "state": "standby", "stored_kwh": 2.0, "target_kwh": 2.0,
         "capacity_kwh": 0.0, "asap_charge_kwh": 0.0, "trigger_active": True},
        {"powerstation_id": "v5", "state": "standby", "stored_kwh": 1.0, "target_kwh": 1.0,
         "capacity_kwh": 3.0, "asap_charge_kwh": None},
    ]


def scenario_virtual_soc(plan_kw: float, dt_h: float, entries=None):
    entries = _virtual_entries() if entries is None else entries
    soc = pssc.simulate_virtual_reserve_soc_after_slot(
        battery_plan_kw=plan_kw, dt_h=dt_h, virtual_entries=entries
    )
    return soc, entries


def scenario_cycle_fields(mp, charge, sources, bound: dict[str, set[str]]):
    mp.setattr(psw, "_physical_powerstation_ids", lambda: ["p2", "p1"])
    mp.setattr(
        psw, "_binding_for_ps", lambda ps_id, kind: "x" if kind in bound.get(ps_id, set()) else ""
    )
    return psw.build_cycle_powerstation_fields(charge, sources)


_ALL_KINDS = {
    "set_ess_charge_power_limit",
    "set_ess_discharge_power_limit",
    "set_ess_mode",
    "set_ess_active_power",
    "set_ess_source_select",
}


def scenario_chart_soc(mp, *, batteries, slot, chart_row, soc_by_ess, end_soc=None,
                       house_soc=None, standby=False, virtual=False):
    calls: list = []

    def fake_standby(soc, *, plans, packs_by_id, slot_index, dt_h):
        calls.append(("standby", dict(soc), plans, packs_by_id, slot_index, dt_h))
        soc["standby"] = 42.0

    def fake_virtual(*, battery_plan_kw, dt_h, virtual_entries):
        calls.append(("virtual", battery_plan_kw, dt_h, len(virtual_entries)))
        return {"v1": 12.5}

    import optimizer.powerstation_soc_chart as soc_chart
    import optimizer.powerstation_standby as standby_mod

    mp.setattr(standby_mod, "advance_physical_standby_soc_after_slot", fake_standby)
    mp.setattr(soc_chart, "simulate_virtual_reserve_soc_after_slot", fake_virtual)
    setup = SimpleNamespace(
        batteries=batteries,
        standby_plans=["plan"] if standby else [],
        standby_packs_by_id=None,
    )
    hcs._advance_chart_soc_after_slot(
        setup,
        chart_row,
        soc_by_ess,
        slot=slot,
        slot_index=3,
        virtual_entries=[{"x": 1}] if virtual else [],
        end_soc=end_soc,
        house_soc=house_soc,
    )
    return soc_by_ess, calls


def _booking_inputs():
    raw = [
        {"slot_datetime": f"s{i}", "expected_p_act": 1.0, "expected_p_total": 2.0,
         "expected_p_pv": 0.5, "k_act": 0.1}
        for i in range(4)
    ]
    prepared = [dict(r) for r in raw]
    prepared[1]["expected_p_act"] = 1.75
    prepared[2]["expected_p_total"] = 2.5
    prepared[1]["extra"] = "keep"
    actual = [
        {"slot_datetime": f"s{i}", "expected_p_act": 3.0 + i, "expected_p_total": 4,
         "price_buy": 0.3 + i, "k_act": 0.2, "price_source": "epex"}
        for i in range(4)
    ]
    actual[0]["k_push_act"] = 0.05
    return raw, prepared, actual


def scenario_booking(start: int, hours):
    raw, prepared, actual = _booking_inputs()
    options = SimpleNamespace(flex_book_start=start, flex_book_hours=hours)
    return hrun._booking_rows(raw, prepared, actual, options)


# --- tests -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("curtail", "expected"),
    [
        (0.0, None),
        (None, None),
        (3.0, None),
        (50.0, None),
    ],
)
def test_allocate_inv_ac_limits(monkeypatch, curtail, expected):
    got = scenario_allocate_limits(monkeypatch, curtail)
    if expected is None:
        expected = EXPECTED_ALLOCATE[curtail]
    assert got == expected
    assert list(got) == list(expected)


EXPECTED_ALLOCATE: dict = {0.0: {'a': 10.0, 'b': 7.0, 'c': 5.0, 'e': 1000.0, 'f': 3.0, 'g': 1.0, 'h': 1000.0},
 None: {'a': 10.0, 'b': 7.0, 'c': 5.0, 'e': 1000.0, 'f': 3.0, 'g': 1.0, 'h': 1000.0},
 3.0: {'a': 7.215702479338843,
       'b': 3.2074380165289256,
       'c': 5.0,
       'e': 1000.0,
       'f': 3.0,
       'g': 1.0,
       'h': 0.6768595041322314},
 50.0: {'a': 1.5, 'b': 0.5, 'c': 5.0, 'e': 1000.0, 'f': 3.0, 'g': 1.0, 'h': 0.0}}


def test_planned_discharge_by_inverter():
    assert scenario_planned_discharge(None) == {}
    assert scenario_planned_discharge({"ess": "x"}) == {}
    assert scenario_planned_discharge({}) == {}
    got = scenario_planned_discharge(PLAN_ESS)
    assert got == {"i1": 2.0, "i2": 1.5}
    assert list(got) == ["i1", "i2"]


@pytest.mark.parametrize(
    ("verbose", "with_contexts", "dt_h", "ids", "warned"),
    [
        (True, True, 1.0, ["ok", "short", "filt", "therm", "noelig", "plain"], None),
        (False, True, 1.0, ["ok", "short", "filt", "therm", "noelig", "plain"], []),
        (True, False, 0.25, ["off", "ok", "short", "filt", "therm", "noelig", "plain"], None),
    ],
)
def test_filter_feasible_consumers(monkeypatch, caplog, verbose, with_contexts, dt_h, ids, warned):
    with caplog.at_level(logging.WARNING, logger=mcd.logger.name):
        got = scenario_filter_feasible(
            monkeypatch, verbose=verbose, with_contexts=with_contexts, dt_h=dt_h
        )
    assert got == ids
    messages = [r.getMessage() for r in caplog.records if r.name == mcd.logger.name]
    if warned is None:
        warned = EXPECTED_FILTER_WARNINGS[(with_contexts, dt_h)]
    assert messages == warned


EXPECTED_FILTER_WARNINGS: dict = {(True, 1.0): ['Short: Ziel (5.00 kWh) nicht vollständig erreichbar mit 1 h à 1.00 kW (1 h im '
               'Ladezeitfenster) – lade mit Best-Effort.',
               'Filt: Ziel (4.00 kWh) nicht vollständig erreichbar mit 1 h à 1.00 kW (1 h '
               'außerhalb nativem Filterfenster) – lade mit Best-Effort.',
               'Plain: Ziel (7.00 kWh) nicht vollständig erreichbar mit 4 h à 0.10 kW – lade mit '
               'Best-Effort.'],
 (False, 0.25): ['Ok: Ziel (3.00 kWh) nicht vollständig erreichbar mit 2 h à 2.00 kW – lade mit '
                 'Best-Effort.',
                 'Short: Ziel (5.00 kWh) nicht vollständig erreichbar mit 1 h à 1.00 kW (1 h im '
                 'Ladezeitfenster) – lade mit Best-Effort.',
                 'Filt: Ziel (4.00 kWh) nicht vollständig erreichbar mit 1 h à 1.00 kW – lade mit '
                 'Best-Effort.',
                 'NoElig: Ziel (2.00 kWh) nicht vollständig erreichbar mit 3 h à 1.00 kW – lade '
                 'mit Best-Effort.',
                 'Plain: Ziel (7.00 kWh) nicht vollständig erreichbar mit 4 h à 0.10 kW – lade mit '
                 'Best-Effort.']}


@pytest.mark.parametrize("variant", ["minimal", "full", "ess_all_missing", "no_discharge_map"])
def test_extract_milp_plan_at(variant):
    got = scenario_extract_plan(variant)
    assert got == EXPECTED_PLAN[variant]
    for hour, plan in got.items():
        assert list(plan) == list(EXPECTED_PLAN[variant][hour])


EXPECTED_PLAN: dict = {'minimal': {0: {'p_grid_buy': 1.0, 'p_grid_sell': 0.0, 'p_charge': 0.0, 'p_discharge': 4.0},
             1: {'p_grid_buy': 0.0, 'p_grid_sell': 2.0, 'p_charge': 3.0, 'p_discharge': 0.5}},
 'full': {0: {'p_grid_buy': 1.0,
              'p_grid_sell': 0.0,
              'p_charge': 0.0,
              'p_discharge': 4.0,
              'p_pv_curtail': 0.25,
              'ess': {'e1': {'p_charge': 1.0, 'p_discharge': 0.0}}},
          1: {'p_grid_buy': 0.0,
              'p_grid_sell': 2.0,
              'p_charge': 3.0,
              'p_discharge': 0.5,
              'p_pv_curtail': 0.0,
              'import_cap_slack_kw': 0.7,
              'import_cap_limit_kw': 4.0,
              'ess': {'e1': {'p_charge': 2.0, 'p_discharge': 0.1}}}},
 'ess_all_missing': {0: {'p_grid_buy': 1.0,
                         'p_grid_sell': 0.0,
                         'p_charge': 0.0,
                         'p_discharge': 4.0},
                     1: {'p_grid_buy': 0.0,
                         'p_grid_sell': 2.0,
                         'p_charge': 3.0,
                         'p_discharge': 0.5}},
 'no_discharge_map': {0: {'p_grid_buy': 1.0,
                          'p_grid_sell': 0.0,
                          'p_charge': 0.0,
                          'p_discharge': 4.0},
                      1: {'p_grid_buy': 0.0,
                          'p_grid_sell': 2.0,
                          'p_charge': 3.0,
                          'p_discharge': 0.5}}}


@pytest.mark.parametrize("warn", [True, False])
def test_group_reserve_appliances(caplog, warn):
    with caplog.at_level(logging.WARNING, logger=psr.logger.name):
        got = scenario_group_reserves(warn)
    assert got == {"ps1": ["a1", "a8"], "ps3": ["a7"]}
    messages = [r.getMessage() for r in caplog.records if r.name == psr.logger.name]
    if warn:
        assert messages == [
            "Reserve appliance a4: powerstation_id 'missing' fehlt oder ist keine Powerstation.",
            "Reserve appliance a5: powerstation_id 'house' fehlt oder ist keine Powerstation.",
        ]
    else:
        assert messages == []


@pytest.mark.parametrize("as_dict", [False, True])
@pytest.mark.parametrize("learned", [None, {"ps1": 0.9, "ps3": 7.0}])
def test_collect_active_reserves(monkeypatch, as_dict, learned):
    active, saves = scenario_collect_reserves(monkeypatch, as_dict=as_dict, learned=learned)
    assert saves == 1
    key = "learned" if learned else "none"
    assert active == EXPECTED_COLLECT[key]
    for spec, exp in zip(active, EXPECTED_COLLECT[key]):
        assert list(spec) == list(exp)


EXPECTED_COLLECT: dict = {'none': [{'powerstation_id': 'ps1',
           'appliance_id': 'a1',
           'appliance_ids': ['a1'],
           'backing': 'physical',
           'role': 'single_use',
           'state': 'standby',
           'stored_kwh': 1.0,
           'target_kwh': 1.2,
           'trigger_active': True,
           'protected_kwh': 1.2,
           'asap_charge_kwh': 0.0,
           'refill_kwh': 0.0,
           'refill_opened_at': '2026-11-01T00:00:00+00:00',
           'fill_basis_price': 0.2,
           'fill_basis_at': '2026-11-01T01:00:00+00:00',
           'max_charge_power_kw': 0.8},
          {'powerstation_id': 'ps3',
           'appliance_id': 'a3',
           'appliance_ids': ['a3'],
           'backing': 'virtual',
           'role': 'single_use',
           'state': 'charging',
           'stored_kwh': 0.5,
           'target_kwh': 1.5,
           'trigger_active': False,
           'protected_kwh': 0.5,
           'asap_charge_kwh': 1.0,
           'refill_kwh': 1.0,
           'refill_opened_at': '2026-11-01T00:00:00+00:00',
           'fill_basis_price': None,
           'fill_basis_at': None,
           'max_charge_power_kw': 0.4},
          {'powerstation_id': 'ps4',
           'appliance_id': '',
           'appliance_ids': [],
           'backing': 'virtual',
           'role': 'single_use',
           'state': 'empty',
           'stored_kwh': 0.0,
           'target_kwh': 1.0,
           'trigger_active': False,
           'protected_kwh': 0.0,
           'asap_charge_kwh': 1.0,
           'refill_kwh': 1.0,
           'refill_opened_at': '<now>',
           'fill_basis_price': None,
           'fill_basis_at': None,
           'max_charge_power_kw': 0.0}],
 'learned': [{'powerstation_id': 'ps1',
              'appliance_id': 'a1',
              'appliance_ids': ['a1'],
              'backing': 'physical',
              'role': 'single_use',
              'state': 'standby',
              'stored_kwh': 1.0,
              'target_kwh': 0.9,
              'trigger_active': True,
              'protected_kwh': 0.9,
              'asap_charge_kwh': 0.0,
              'refill_kwh': 0.0,
              'refill_opened_at': '2026-11-01T00:00:00+00:00',
              'fill_basis_price': 0.2,
              'fill_basis_at': '2026-11-01T01:00:00+00:00',
              'max_charge_power_kw': 0.8},
             {'powerstation_id': 'ps3',
              'appliance_id': 'a3',
              'appliance_ids': ['a3'],
              'backing': 'virtual',
              'role': 'single_use',
              'state': 'charging',
              'stored_kwh': 0.5,
              'target_kwh': 1.5,
              'trigger_active': False,
              'protected_kwh': 0.5,
              'asap_charge_kwh': 1.0,
              'refill_kwh': 1.0,
              'refill_opened_at': '2026-11-01T00:00:00+00:00',
              'fill_basis_price': None,
              'fill_basis_at': None,
              'max_charge_power_kw': 0.4},
             {'powerstation_id': 'ps4',
              'appliance_id': '',
              'appliance_ids': [],
              'backing': 'virtual',
              'role': 'single_use',
              'state': 'empty',
              'stored_kwh': 0.0,
              'target_kwh': 1.0,
              'trigger_active': False,
              'protected_kwh': 0.0,
              'asap_charge_kwh': 1.0,
              'refill_kwh': 1.0,
              'refill_opened_at': '<now>',
              'fill_basis_price': None,
              'fill_basis_at': None,
              'max_charge_power_kw': 0.0}]}


def test_collect_active_reserves_empty_does_not_save(monkeypatch):
    assert scenario_collect_reserves_empty(monkeypatch) == ([], 0)


@pytest.mark.parametrize(
    ("plan_kw", "dt_h"), [(4.0, 0.25), (-2.0, 0.5), (0.0, 0.25), (0.0, 2.0), (1e-9, 1.0)]
)
def test_simulate_virtual_reserve_soc(plan_kw, dt_h):
    soc, entries = scenario_virtual_soc(plan_kw, dt_h)
    exp_soc, exp_entries = EXPECTED_VSOC[(plan_kw, dt_h)]
    assert soc == exp_soc
    assert list(soc) == list(exp_soc)
    assert entries == exp_entries


EXPECTED_VSOC: dict = {(4.0, 0.25): ({'v1': 25.0, 'v2': 25.0, 'v3': 20.8, 'v4': 0.0, 'v5': 33.3},
               [{'powerstation_id': 'v1',
                 'state': 'charging',
                 'stored_kwh': 1.0,
                 'target_kwh': 2.0,
                 'capacity_kwh': 4.0,
                 'asap_charge_kwh': 1.0},
                {'powerstation_id': 'v2',
                 'state': 'charging',
                 'stored_kwh': 0.5,
                 'target_kwh': 1.0,
                 'capacity_kwh': 2.0,
                 'asap_charge_kwh': 0.5},
                {'powerstation_id': 'v3',
                 'state': 'discharging',
                 'stored_kwh': 0.625,
                 'target_kwh': 1.5,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': 0.0},
                {'powerstation_id': 'v4',
                 'state': 'discharging',
                 'stored_kwh': 1.5,
                 'target_kwh': 2.0,
                 'capacity_kwh': 0.0,
                 'asap_charge_kwh': 0.0,
                 'trigger_active': True},
                {'powerstation_id': 'v5',
                 'state': 'standby',
                 'stored_kwh': 1.0,
                 'target_kwh': 1.0,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': None}]),
 (-2.0, 0.5): ({'v1': 12.5, 'v2': 0.0, 'v3': 16.7, 'v4': 0.0, 'v5': 33.3},
               [{'powerstation_id': 'v1',
                 'state': 'charging',
                 'stored_kwh': 0.5,
                 'target_kwh': 2.0,
                 'capacity_kwh': 4.0,
                 'asap_charge_kwh': 1.5},
                {'powerstation_id': 'v2',
                 'state': 'empty',
                 'stored_kwh': 0.0,
                 'target_kwh': 1.0,
                 'capacity_kwh': 2.0,
                 'asap_charge_kwh': 1.0},
                {'powerstation_id': 'v3',
                 'state': 'discharging',
                 'stored_kwh': 0.5,
                 'target_kwh': 1.5,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': 0.0},
                {'powerstation_id': 'v4',
                 'state': 'discharging',
                 'stored_kwh': 1.5,
                 'target_kwh': 2.0,
                 'capacity_kwh': 0.0,
                 'asap_charge_kwh': 0.0,
                 'trigger_active': True},
                {'powerstation_id': 'v5',
                 'state': 'standby',
                 'stored_kwh': 1.0,
                 'target_kwh': 1.0,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': None}]),
 (0.0, 0.25): ({'v1': 12.5, 'v2': 0.0, 'v3': 20.8, 'v4': 0.0, 'v5': 33.3},
               [{'powerstation_id': 'v1',
                 'state': 'charging',
                 'stored_kwh': 0.5,
                 'target_kwh': 2.0,
                 'capacity_kwh': 4.0,
                 'asap_charge_kwh': 1.5},
                {'powerstation_id': 'v2',
                 'state': 'empty',
                 'stored_kwh': 0.0,
                 'target_kwh': 1.0,
                 'capacity_kwh': 2.0,
                 'asap_charge_kwh': 1.0},
                {'powerstation_id': 'v3',
                 'state': 'discharging',
                 'stored_kwh': 0.625,
                 'target_kwh': 1.5,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': 0.0},
                {'powerstation_id': 'v4',
                 'state': 'discharging',
                 'stored_kwh': 1.5,
                 'target_kwh': 2.0,
                 'capacity_kwh': 0.0,
                 'asap_charge_kwh': 0.0,
                 'trigger_active': True},
                {'powerstation_id': 'v5',
                 'state': 'standby',
                 'stored_kwh': 1.0,
                 'target_kwh': 1.0,
                 'capacity_kwh': 3.0,
                 'asap_charge_kwh': None}]),
 (0.0, 2.0): ({'v1': 12.5, 'v2': 0.0, 'v3': 0.0, 'v4': 0.0, 'v5': 33.3},
              [{'powerstation_id': 'v1',
                'state': 'charging',
                'stored_kwh': 0.5,
                'target_kwh': 2.0,
                'capacity_kwh': 4.0,
                'asap_charge_kwh': 1.5},
               {'powerstation_id': 'v2',
                'state': 'empty',
                'stored_kwh': 0.0,
                'target_kwh': 1.0,
                'capacity_kwh': 2.0,
                'asap_charge_kwh': 1.0},
               {'powerstation_id': 'v3',
                'state': 'empty',
                'stored_kwh': 0.0,
                'target_kwh': 1.5,
                'capacity_kwh': 3.0,
                'asap_charge_kwh': 1.5,
                'trigger_active': False},
               {'powerstation_id': 'v4',
                'state': 'empty',
                'stored_kwh': 0.0,
                'target_kwh': 2.0,
                'capacity_kwh': 0.0,
                'asap_charge_kwh': 2.0,
                'trigger_active': False},
               {'powerstation_id': 'v5',
                'state': 'standby',
                'stored_kwh': 1.0,
                'target_kwh': 1.0,
                'capacity_kwh': 3.0,
                'asap_charge_kwh': None}]),
 (1e-09, 1.0): ({'v1': 12.5, 'v2': 0.0, 'v3': 0.0, 'v4': 0.0, 'v5': 33.3},
                [{'powerstation_id': 'v1',
                  'state': 'charging',
                  'stored_kwh': 0.5,
                  'target_kwh': 2.0,
                  'capacity_kwh': 4.0,
                  'asap_charge_kwh': 1.5},
                 {'powerstation_id': 'v2',
                  'state': 'empty',
                  'stored_kwh': 0.0,
                  'target_kwh': 1.0,
                  'capacity_kwh': 2.0,
                  'asap_charge_kwh': 1.0},
                 {'powerstation_id': 'v3',
                  'state': 'empty',
                  'stored_kwh': 0.0,
                  'target_kwh': 1.5,
                  'capacity_kwh': 3.0,
                  'asap_charge_kwh': 1.5,
                  'trigger_active': False},
                 {'powerstation_id': 'v4',
                  'state': 'empty',
                  'stored_kwh': 0.0,
                  'target_kwh': 2.0,
                  'capacity_kwh': 0.0,
                  'asap_charge_kwh': 2.0,
                  'trigger_active': False},
                 {'powerstation_id': 'v5',
                  'state': 'standby',
                  'stored_kwh': 1.0,
                  'target_kwh': 1.0,
                  'capacity_kwh': 3.0,
                  'asap_charge_kwh': None}]),
 'zero_target': ({'z': 50.0},
                 [{'powerstation_id': 'z',
                   'state': 'discharging',
                   'stored_kwh': 0.5,
                   'target_kwh': 0.0,
                   'capacity_kwh': 1.0,
                   'asap_charge_kwh': 0.0}])}


def test_simulate_virtual_reserve_soc_empty():
    assert scenario_virtual_soc(5.0, 0.25, entries=[]) == ({}, [])


def test_simulate_virtual_reserve_soc_without_discharging_reserves():
    entries = [e for e in _virtual_entries() if e["powerstation_id"] in ("v1", "v5")]
    soc, entries = scenario_virtual_soc(-3.0, 0.25, entries=entries)
    assert soc == {"v1": 12.5, "v5": 33.3}
    assert entries == [e for e in _virtual_entries() if e["powerstation_id"] in ("v1", "v5")]


def test_simulate_virtual_reserve_soc_zero_target_discharging():
    entries = [{"powerstation_id": "z", "state": "discharging", "stored_kwh": 0.5,
                "target_kwh": 0.0, "capacity_kwh": 1.0}]
    soc, entries = scenario_virtual_soc(0.0, 0.25, entries=entries)
    assert soc == EXPECTED_VSOC["zero_target"][0]
    assert entries == EXPECTED_VSOC["zero_target"][1]


@pytest.mark.parametrize(
    ("charge", "sources", "bound"),
    [
        ({"p1": 1.5, " p3 ": 0.2, "": 9.0}, {"p4": 2, " ": 1}, "all"),
        ({"p1": -1.0}, None, "partial"),
        ({}, {"p2": 1}, "none"),
    ],
)
def test_build_cycle_powerstation_fields(monkeypatch, charge, sources, bound):
    if bound == "all":
        bindings = {k: set(_ALL_KINDS) for k in ("p1", "p2", "p3", "p4", " p3 ")}
    elif bound == "partial":
        bindings = {
            "p1": {"set_ess_charge_power_limit", "set_ess_source_select"},
            "p2": {"set_ess_mode", "set_ess_active_power"},
        }
    else:
        bindings = {}
    got = scenario_cycle_fields(monkeypatch, charge, sources, bindings)
    exp = EXPECTED_FIELDS[bound]
    assert got == exp
    assert list(got) == list(exp)


EXPECTED_FIELDS: dict = {'all': {'ess.p1.set_ess_charge_power_limit': 1500.0,
         'ess.p1.set_ess_discharge_power_limit': 0.0,
         'ess.p1.set_ess_mode': 0.0,
         'ess.p1.set_ess_active_power': 0.0,
         'ess.p1.set_ess_source_select': 0.0,
         'ess.p2.set_ess_charge_power_limit': 0.0,
         'ess.p2.set_ess_discharge_power_limit': 0.0,
         'ess.p2.set_ess_mode': 0.0,
         'ess.p2.set_ess_active_power': 0.0,
         'ess.p2.set_ess_source_select': 0.0,
         'ess.p3.set_ess_charge_power_limit': 0.0,
         'ess.p3.set_ess_discharge_power_limit': 0.0,
         'ess.p3.set_ess_mode': 0.0,
         'ess.p3.set_ess_active_power': 0.0,
         'ess.p3.set_ess_source_select': 0.0,
         'ess.p4.set_ess_charge_power_limit': 0.0,
         'ess.p4.set_ess_discharge_power_limit': 0.0,
         'ess.p4.set_ess_mode': 0.0,
         'ess.p4.set_ess_active_power': 0.0,
         'ess.p4.set_ess_source_select': 1.0},
 'partial': {'ess.p1.set_ess_charge_power_limit': 0.0,
             'ess.p1.set_ess_source_select': 0.0,
             'ess.p2.set_ess_mode': 0.0,
             'ess.p2.set_ess_active_power': 0.0},
 'none': {}}


def test_build_cycle_powerstation_fields_p3_raw_key_charge(monkeypatch):
    """Stripped id ``p3`` does not find the raw key ``' p3 '``: charge 0 W."""
    got = scenario_cycle_fields(
        monkeypatch, {" p3 ": 0.2}, None, {"p3": {"set_ess_charge_power_limit"}}
    )
    assert got == {"ess.p3.set_ess_charge_power_limit": 0.0}


_ONE_BAT = [{"id": "h1"}]
_TWO_BAT = [{"id": "h1"}, {"id": " h2 "}, {"id": ""}, {}]


@pytest.mark.parametrize(
    "case",
    [
        "house_soc",
        "planned",
        "end_soc",
        "chart_col",
        "chart_col_known",
        "no_col",
        "two_batteries",
        "standby_virtual",
        "slot_none",
    ],
)
def test_advance_chart_soc_after_slot(monkeypatch, case):
    col_soc = hcs.COL_SOC
    col_act = hcs.COL_BATTERIE_AKTION
    kwargs = {
        "house_soc": dict(batteries=_ONE_BAT, slot={"planned_soc_by_ess": {"h1": 50}},
                          chart_row={col_soc: 10}, soc_by_ess={"h1": 1.0},
                          house_soc={"h1": 77.0, "h9": 5.0}),
        "planned": dict(batteries=_ONE_BAT, slot={"planned_soc_by_ess": {"h1": 50, 7: "60.5"}},
                        chart_row={col_soc: 10}, soc_by_ess={}, end_soc=99.0),
        "end_soc": dict(batteries=_ONE_BAT, slot={"planned_soc_by_ess": {}},
                        chart_row={col_soc: 10}, soc_by_ess={"h1": 3.0}, end_soc=55),
        "chart_col": dict(batteries=_ONE_BAT, slot={}, chart_row={col_soc: "11.5"}, soc_by_ess={}),
        "chart_col_known": dict(batteries=_ONE_BAT, slot={}, chart_row={col_soc: 11.5},
                                soc_by_ess={"h1": 4.0}),
        "no_col": dict(batteries=_ONE_BAT, slot={}, chart_row={}, soc_by_ess={}),
        "two_batteries": dict(batteries=_TWO_BAT, slot={}, chart_row={col_soc: 10},
                              soc_by_ess={}, end_soc=50.0),
        "standby_virtual": dict(batteries=[], slot=None, chart_row={col_act: "-1.5"},
                                soc_by_ess={"x": 1.0}, standby=True, virtual=True),
        "slot_none": dict(batteries=_ONE_BAT, slot=None, chart_row={col_act: None},
                          soc_by_ess={}, end_soc=12.0, virtual=True),
    }[case]
    soc, calls = scenario_chart_soc(monkeypatch, **kwargs)
    exp_soc, exp_calls = EXPECTED_CHART[case]
    assert soc == exp_soc
    assert list(soc) == list(exp_soc)
    assert calls == exp_calls


EXPECTED_CHART: dict = {'house_soc': ({'h1': 77.0, 'h9': 5.0}, []),
 'planned': ({'h1': 50.0, '7': 60.5}, []),
 'end_soc': ({'h1': 55.0}, []),
 'chart_col': ({'h1': 11.5}, []),
 'chart_col_known': ({'h1': 4.0}, []),
 'no_col': ({}, []),
 'two_batteries': ({}, []),
 'standby_virtual': ({'x': 1.0, 'standby': 42.0, 'v1': 12.5},
                     [('standby', {'x': 1.0}, ['plan'], {}, 3, 0.25), ('virtual', -1.5, 0.25, 1)]),
 'slot_none': ({'h1': 12.0, 'v1': 12.5}, [('virtual', 0.0, 0.25, 1)])}


@pytest.mark.parametrize(("start", "hours"), [(0, None), (1, 2), (3, 5), (0, 0)])
def test_booking_rows(start, hours):
    got = scenario_booking(start, hours)
    exp = EXPECTED_BOOKING[(start, hours)]
    assert got == exp
    for row, exp_row in zip(got, exp):
        assert list(row) == list(exp_row)
        for key, value in row.items():
            assert type(value) is type(exp_row[key])


EXPECTED_BOOKING: dict = {(0, None): [{'slot_datetime': 's0',
              'expected_p_act': 3.0,
              'expected_p_total': 4,
              'expected_p_pv': 0.5,
              'k_act': 0.2,
              'price_buy': 0.3,
              'price_source': 'epex',
              'k_push_act': 0.05},
             {'slot_datetime': 's1',
              'expected_p_act': 4.75,
              'expected_p_total': 4,
              'expected_p_pv': 0.5,
              'k_act': 0.2,
              'extra': 'keep',
              'price_buy': 1.3,
              'price_source': 'epex'},
             {'slot_datetime': 's2',
              'expected_p_act': 5.0,
              'expected_p_total': 4.5,
              'expected_p_pv': 0.5,
              'k_act': 0.2,
              'price_buy': 2.3,
              'price_source': 'epex'},
             {'slot_datetime': 's3',
              'expected_p_act': 6.0,
              'expected_p_total': 4,
              'expected_p_pv': 0.5,
              'k_act': 0.2,
              'price_buy': 3.3,
              'price_source': 'epex'}],
 (1, 2): [{'slot_datetime': 's0',
           'expected_p_act': 1.0,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1},
          {'slot_datetime': 's1',
           'expected_p_act': 4.75,
           'expected_p_total': 4,
           'expected_p_pv': 0.5,
           'k_act': 0.2,
           'extra': 'keep',
           'price_buy': 1.3,
           'price_source': 'epex'},
          {'slot_datetime': 's2',
           'expected_p_act': 5.0,
           'expected_p_total': 4.5,
           'expected_p_pv': 0.5,
           'k_act': 0.2,
           'price_buy': 2.3,
           'price_source': 'epex'},
          {'slot_datetime': 's3',
           'expected_p_act': 1.0,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1}],
 (3, 5): [{'slot_datetime': 's0',
           'expected_p_act': 1.0,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1},
          {'slot_datetime': 's1',
           'expected_p_act': 1.75,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1,
           'extra': 'keep'},
          {'slot_datetime': 's2',
           'expected_p_act': 1.0,
           'expected_p_total': 2.5,
           'expected_p_pv': 0.5,
           'k_act': 0.1},
          {'slot_datetime': 's3',
           'expected_p_act': 6.0,
           'expected_p_total': 4,
           'expected_p_pv': 0.5,
           'k_act': 0.2,
           'price_buy': 3.3,
           'price_source': 'epex'}],
 (0, 0): [{'slot_datetime': 's0',
           'expected_p_act': 1.0,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1},
          {'slot_datetime': 's1',
           'expected_p_act': 1.75,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1,
           'extra': 'keep'},
          {'slot_datetime': 's2',
           'expected_p_act': 1.0,
           'expected_p_total': 2.5,
           'expected_p_pv': 0.5,
           'k_act': 0.1},
          {'slot_datetime': 's3',
           'expected_p_act': 1.0,
           'expected_p_total': 2.0,
           'expected_p_pv': 0.5,
           'k_act': 0.1}]}


def test_booking_rows_length_mismatch():
    raw, prepared, actual = _booking_inputs()
    options = SimpleNamespace(flex_book_start=0, flex_book_hours=None)
    with pytest.raises(ValueError, match=r"^Buchungsmatrix passt nicht zum Plan: 3 Zeilen, Plan 4\.$"):
        hrun._booking_rows(raw, prepared, actual[:3], options)
    with pytest.raises(ValueError, match="Buchungsmatrix passt nicht"):
        hrun._booking_rows(raw[:3], prepared, actual, options)


def test_booking_rows_slot_mismatch():
    raw, prepared, actual = _booking_inputs()
    actual[2]["slot_datetime"] = "zz"
    options = SimpleNamespace(flex_book_start=0, flex_book_hours=None)
    with pytest.raises(ValueError, match=r"^Buchungsmatrix Zeile 2: Slot zz statt s2\.$"):
        hrun._booking_rows(raw, prepared, actual, options)


def _ambient():
    return [(-5.0 + 15.0 * ((h % 24) / 24.0)) - 10.0 * ((h // 24) % 2) for h in range(24 * 20)]


@pytest.mark.parametrize(
    ("annual", "start_h"),
    [(0.0, 0.2), (-5.0, 0.2), (3000.0, 0.2), (3000.0, 0.01), (3000.0, 0.0), (500.0, 5.0),
     (8000.0, 0.0001)],
)
def test_calibrate_house_heat_loss_with_gains(annual, start_h):
    amb = _ambient()
    gains = [0.3 + 0.2 * (h % 3) for h in range(len(amb))]
    got = thr.calibrate_house_heat_loss_with_gains(
        annual, amb, gains, capacity_kwh_per_k=8.0, target_temp_c=20.0, start_h=start_h
    )
    assert got == EXPECTED_CALIB[(annual, start_h)]


EXPECTED_CALIB: dict = {(0.0, 0.2): 0.0,
 (-5.0, 0.2): 0.0,
 (3000.0, 0.2): 0.2958904109589041,
 (3000.0, 0.01): 0.2958904109589041,
 (3000.0, 0.0): 0.295890410958904,
 (500.0, 5.0): 0.06757863432754942,
 (8000.0, 0.0001): 0.7525114155251126,
 'low_bound': 1.0,
 'midpoint': 0.7}


def test_calibrate_house_heat_loss_fails_when_climate_too_warm():
    with pytest.raises(RuntimeError, match=r"kein Verlustkoeffizient H erreicht 1000 kWh"):
        thr.calibrate_house_heat_loss_with_gains(
            1000.0, [25.0] * 24, [0.0] * 24, capacity_kwh_per_k=8.0, target_temp_c=20.0,
            start_h=0.1,
        )


def test_calibrate_house_heat_loss_returns_low_bound(monkeypatch):
    """Exact hit on the low bracket end returns ``lo_h`` (fake heat curve)."""
    values = {0.0: 0.0, 1.0: 99.95, 2.0: 400.0}

    def fake_heat(h, *_a, **_k):
        return values.get(h, h * 100.0)

    monkeypatch.setattr(thr, "ideal_space_heat_kwh", fake_heat)
    got = thr.calibrate_house_heat_loss_with_gains(
        100.0, [], [], capacity_kwh_per_k=1.0, target_temp_c=20.0, start_h=1.0
    )
    assert got == EXPECTED_CALIB["low_bound"]


def test_calibrate_house_heat_loss_never_converges(monkeypatch):
    """A flat step curve: 60 iterations, then the bracket midpoint."""
    monkeypatch.setattr(
        thr, "ideal_space_heat_kwh", lambda h, *_a, **_k: 0.0 if h < 0.7 else 1000.0
    )
    got = thr.calibrate_house_heat_loss_with_gains(
        100.0, [], [], capacity_kwh_per_k=1.0, target_temp_c=20.0, start_h=1.0
    )
    assert got == EXPECTED_CALIB["midpoint"]
