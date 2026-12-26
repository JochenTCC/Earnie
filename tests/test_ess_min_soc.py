"""Device minimum SoC (``set_ess_min_soc``) holds the virtual reserve floor.

Design: internal doc ``ess-min-soc-reserve-hold``. Example battery: 15 kWh, ``min_soc`` 5 %,
virtual reserves A 0.6 kWh and B 0.5 kWh (full floor 12.33 % → 12.4 % on the device).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from optimizer.ess_min_soc import (
    DEVICE_MIN_SOC_KEY,
    apply_device_min_soc,
    change_reason,
    compute_target,
    decide_write,
    device_bound_kwh,
    hold_mode_with_device_floor,
)

_CAP = 15.0
_BASE = 5.0
_START = datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc)
_KW_TOL = 1e-6
_SOC_TOL = 0.05
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _state_file(tmp_path, monkeypatch):
    from runtime_store import ess_min_soc_state

    monkeypatch.setattr(ess_min_soc_state, "_path", lambda: str(tmp_path / "ess_min_soc_state.json"))


def _res(ps_id: str, state: str, target: float, stored: float | None = None) -> dict:
    stored = target if stored is None else stored
    return {
        "powerstation_id": ps_id,
        "backing": "virtual",
        "state": state,
        "target_kwh": target,
        "stored_kwh": stored,
        "protected_kwh": 0.0 if state == "discharging" else stored,
        "asap_charge_kwh": max(0.0, target - stored) if state in ("empty", "charging") else 0.0,
        "fill_basis_price": None,
        "fill_basis_at": None,
    }


def _target(reserves: list[dict], soc: float = 40.0, hold: dict | None = None):
    return compute_target(
        base_min_soc=_BASE,
        max_soc=100.0,
        capacity_kwh=_CAP,
        reserves=reserves,
        soc_reading=soc,
        hold_kwh=hold,
    )


# --- field registration ----------------------------------------------------------------------


def test_field_is_registered_as_optional_ess_setpoint() -> None:
    from ehal.ess_fields import ESS_BATTERY_MAPPING_KINDS_BASE, ess_field
    from ehal.field_catalog import HA_MAP_FIELDS, SETPOINT_FIELDS, STATIC_HUB_MAP_FIELDS
    from ehal.profiles import role_field_labels
    from integrations.ha_units import FIELD_QUANTITY
    from integrations.loxone_ehal_mapping import EHAL_TO_BLOCKS

    assert ess_field("house", "set_ess_min_soc") == "ess.house.set_ess_min_soc"
    assert "set_ess_min_soc" in ESS_BATTERY_MAPPING_KINDS_BASE
    assert "set_ess_min_soc" in SETPOINT_FIELDS
    assert "set_ess_min_soc" in HA_MAP_FIELDS and "set_ess_min_soc" in STATIC_HUB_MAP_FIELDS
    assert "Min-SoC" in role_field_labels()["set_ess_min_soc"]
    assert FIELD_QUANTITY["set_ess_min_soc"] == "percent"
    assert EHAL_TO_BLOCKS["set_ess_min_soc"] == "ess_min_soc_name"
    role = json.loads((REPO / "share/ehal/roles/ess.json").read_text(encoding="utf-8"))
    entry = next(f for f in role["ehal_fields"] if f["field"] == "set_ess_min_soc")
    assert entry["required"] is False and entry["loxone"]["unit"] == "%"


def test_setpoint_schema_accepts_the_field_alone() -> None:
    from ehal.validate import validate_setpoint

    doc = {"schema_version": 4, "ts": "2026-11-29T00:00:00Z", "adapter_id": "t", "set_ess_min_soc": 12.4}
    assert validate_setpoint(doc)["set_ess_min_soc"] == 12.4


def test_openems_reports_the_field_unconfigured() -> None:
    from integrations.openems_adapter import _OPENEMS_UNCONFIGURED_ESS_FIELDS

    assert "set_ess_min_soc" in _OPENEMS_UNCONFIGURED_ESS_FIELDS


def test_fail_safe_never_writes_the_device_min_soc() -> None:
    from integrations.ha_carrier_common import ehal_base_unit
    from integrations.ha_carrier_yaml import fail_safe_signals

    class _Sig:
        def __init__(self, ehal_id: str) -> None:
            self.ehal_id = ehal_id

    sigs = [_Sig("ess.house.set_ess_min_soc"), _Sig("ess.house.set_ess_charge_power_limit")]
    assert ehal_base_unit("ess.house.set_ess_min_soc") == "%"
    assert [s.ehal_id for s in fail_safe_signals(sigs, None)] == [
        "ess.house.set_ess_charge_power_limit"
    ]


# --- value -----------------------------------------------------------------------------------


def test_full_reserves_give_the_full_floor_rounded_up() -> None:
    target = _target([_res("A", "standby", 0.6), _res("B", "standby", 0.5)])
    assert target.pct == pytest.approx(12.4)  # 5 + 1.1 / 15 = 12.333 → 12.4


def test_start_releases_only_the_running_reserves_share() -> None:
    target = _target([_res("A", "discharging", 0.6, 0.6), _res("B", "standby", 0.5)])
    assert target.pct == pytest.approx(8.4)  # 5 + 0.5 / 15 = 8.33 → 8.4


def test_stop_latches_the_current_reading_at_most_the_target() -> None:
    # after A's run the reading is 9 %: 9 % of 15 kWh = 1.35 kWh, base 0.75, B 0.5 → A holds 0.1
    target = _target([_res("A", "empty", 0.6, 0.1), _res("B", "standby", 0.5)], soc=9.6)
    assert target.hold_kwh == {"A": pytest.approx(0.1)}
    assert target.pct == pytest.approx(9.0)
    # the latch stays while the reading rises during the refill
    later = _target([_res("A", "charging", 0.6, 0.4), _res("B", "standby", 0.5)], soc=11.0,
                    hold=target.hold_kwh)
    assert later.pct == pytest.approx(9.0)
    # a high reading never latches more than the reserve's target
    high = _target([_res("A", "empty", 0.6, 0.6), _res("B", "standby", 0.5)], soc=60.0)
    assert high.hold_kwh["A"] == pytest.approx(0.6)
    assert high.pct == pytest.approx(12.4)


def test_refill_done_restores_the_full_floor() -> None:
    target = _target([_res("A", "standby", 0.6), _res("B", "standby", 0.5)], hold={"A": 0.1})
    assert target.hold_kwh == {}
    assert target.pct == pytest.approx(12.4)


def test_both_reserves_running_release_both_shares() -> None:
    target = _target([_res("A", "discharging", 0.6), _res("B", "discharging", 0.5)])
    assert target.pct == pytest.approx(_BASE)


def test_reading_below_the_base_latches_nothing() -> None:
    target = _target([_res("A", "empty", 0.6, 0.0)], soc=4.0)
    assert target.hold_kwh == {"A": 0.0}
    assert target.pct == pytest.approx(_BASE)


def test_unknown_reserve_state_fails_loud() -> None:
    with pytest.raises(ValueError, match="unbekannten Zustand"):
        _target([_res("A", "weird", 0.6)])


def test_reason_names_the_state_change() -> None:
    target = _target([_res("A", "discharging", 0.6), _res("B", "standby", 0.5)])
    assert change_reason({"A": "standby", "B": "standby"}, target) == "Reserve A freigegeben"
    assert change_reason({"A": "discharging", "B": "standby"}, target) is None
    stopped = _target([_res("A", "empty", 0.6, 0.0), _res("B", "standby", 0.5)])
    assert change_reason({"A": "discharging", "B": "standby"}, stopped) == "Reserve A gehalten"


# --- write decision --------------------------------------------------------------------------


def test_no_write_without_change() -> None:
    d = decide_write(target_pct=12.4, last_pct=12.4, step_reason=None, writes_today=0, cap=6)
    assert not d.write and not d.blocked_by_cap and d.held_pct == 12.4


def test_drift_below_half_a_percent_is_bundled() -> None:
    small = decide_write(target_pct=12.8, last_pct=12.4, step_reason=None, writes_today=0, cap=6)
    big = decide_write(target_pct=12.9, last_pct=12.4, step_reason=None, writes_today=0, cap=6)
    assert not small.write and small.held_pct == 12.4
    assert big.write and big.reason == "Drift"
    # the raise is relied on from the next cycle (the write goes out after the solve)
    assert big.held_pct == 12.4


def test_state_change_writes_from_a_tenth() -> None:
    d = decide_write(target_pct=12.3, last_pct=12.4, step_reason="Reserve A", writes_today=0, cap=6)
    assert d.write and d.reason == "Reserve A"


def test_first_value_is_always_written() -> None:
    d = decide_write(target_pct=5.0, last_pct=None, step_reason=None, writes_today=0, cap=6,
                     startup=True)
    assert d.write and d.reason == "Start"


def test_cap_blocks_and_keeps_the_held_value() -> None:
    d = decide_write(target_pct=8.4, last_pct=12.4, step_reason="Reserve A", writes_today=6, cap=6)
    assert not d.write and d.blocked_by_cap and d.held_pct == 12.4


def test_cap_below_one_fails_loud() -> None:
    with pytest.raises(ValueError):
        decide_write(target_pct=8.4, last_pct=12.4, step_reason=None, writes_today=0, cap=0)


# --- live cycle (state file, cap counter) ----------------------------------------------------


_BAT = {
    "id": "house",
    "battery_capacity_kwh": _CAP,
    "min_soc": _BASE,
    "max_soc": 100.0,
    "max_charge_power_kw": 5.0,
    "max_discharge_power_kw": 5.0,
    "max_power_kw": 5.0,
    "efficiency": 0.94,
    "control": "full",
}


@pytest.fixture
def channel(monkeypatch):
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr(mod, "channel_binding", lambda: "ess.house.set_ess_min_soc")
    cap = {"value": 6}
    monkeypatch.setattr(mod, "max_writes_per_day", lambda: cap["value"])
    monkeypatch.setattr(mod.live.config, "get_planning_timezone", lambda: "Europe/Vienna")
    return cap


def _cycle(reserves, soc=40.0, *, now=_START, success=True):
    from integrations import ehal_live_ess_min_soc as mod

    cycle = mod.plan_cycle(dict(_BAT), reserves, soc, now=now)
    assert cycle is not None
    mod.finish_cycle(cycle, success=success if cycle.write_pct is not None else None, now=now)
    return cycle


def test_run_sequence_writes_three_times_and_persists(channel) -> None:
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    first = _cycle(full)
    assert first.write_pct == pytest.approx(12.4)
    assert _cycle(full).write_pct is None  # unchanged: no write
    start = _cycle([_res("A", "discharging", 0.6), _res("B", "standby", 0.5)])
    assert start.write_pct == pytest.approx(8.4)
    stop = _cycle([_res("A", "empty", 0.6, 0.1), _res("B", "standby", 0.5)], soc=9.0)
    assert stop.write_pct == pytest.approx(9.0)
    refill = _cycle([_res("A", "charging", 0.6, 0.5), _res("B", "standby", 0.5)], soc=12.0)
    assert refill.write_pct is None  # latched while refilling
    done = _cycle(full, soc=13.0)
    assert done.write_pct == pytest.approx(12.4)
    entry = load_min_soc_entry("house")
    assert entry["last_written_pct"] == pytest.approx(12.4)
    assert [w["pct"] for w in entry["writes"]] == [12.4, 8.4, 9.0, 12.4]
    assert entry["hold_kwh"] == {}


def test_simultaneous_starts_share_one_write(channel) -> None:
    _cycle([_res("A", "standby", 0.6), _res("B", "standby", 0.5)])
    both = _cycle([_res("A", "discharging", 0.6), _res("B", "discharging", 0.5)])
    assert both.write_pct == pytest.approx(_BASE)
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    assert len(load_min_soc_entry("house")["writes"]) == 2


def test_cap_warns_once_keeps_value_and_keeps_the_change_pending(channel, caplog) -> None:
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    channel["value"] = 1
    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    _cycle(full)
    running = [_res("A", "discharging", 0.6), _res("B", "standby", 0.5)]
    with caplog.at_level(logging.INFO, logger="integrations.ehal_live_ess_min_soc"):
        blocked = _cycle(running)
        again = _cycle(running)
    assert blocked.decision.blocked_by_cap and blocked.held_pct == pytest.approx(12.4)
    assert again.decision.blocked_by_cap
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "Tageslimit 1/1" in warnings[0].getMessage()
    entry = load_min_soc_entry("house")
    assert entry["reserve_states"]["A"] == "standby"  # change still pending
    # next local day: the pending change is written as a state change
    next_day = _START + timedelta(days=1)
    later = _cycle(running, now=next_day)
    assert later.write_pct == pytest.approx(8.4)
    assert later.decision.reason == "Reserve A freigegeben"
    entry = load_min_soc_entry("house")
    assert entry["day"] == "2026-11-30" and len(entry["writes"]) == 1


def test_failed_write_counts_and_retries(channel) -> None:
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    full = [_res("A", "standby", 0.6)]
    failed = _cycle(full, success=False)
    assert failed.write_pct is not None
    retry = _cycle(full)
    assert retry.write_pct is not None
    entry = load_min_soc_entry("house")
    assert [w["success"] for w in entry["writes"]] == [False, True]


def test_day_counter_survives_a_restart(channel) -> None:
    from runtime_store import ess_min_soc_state

    _cycle([_res("A", "standby", 0.6)])
    stored = json.loads(Path(ess_min_soc_state._path()).read_text(encoding="utf-8"))
    assert len(stored["house"]["writes"]) == 1 and stored["house"]["day"] == "2026-11-29"


def test_read_back_mismatch_warns_once(channel, caplog) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    full = [_res("A", "standby", 0.6)]
    _cycle(full)
    tel = {"ess.house.get_ess_soc_min": 20.0}
    later = _START + timedelta(minutes=25)  # past the confirm window
    with caplog.at_level(logging.WARNING, logger="integrations.ehal_live_ess_min_soc"):
        for _ in range(2):
            cycle = mod.plan_cycle(dict(_BAT), full, 40.0, telemetry=tel, now=later)
            mod.finish_cycle(cycle, success=None, now=later)
    hits = [r for r in caplog.records if "Gerät meldet Min-SoC" in r.getMessage()]
    assert len(hits) == 1


def test_inactive_channel_plans_nothing(monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr(mod, "channel_binding", lambda: "")
    assert mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0) is None


def test_openems_has_no_channel(monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr("integrations.ehal_live.is_ehal_network_backend", lambda: True)
    monkeypatch.setattr("integrations.ehal_live.is_ha_backend", lambda: False)
    assert mod.channel_binding() == ""


def test_max_writes_from_house_config(monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr("optimizer.live_export_limit.load_house_doc", lambda: {"plant": {}})
    assert mod.max_writes_per_day() == 6
    monkeypatch.setattr(
        "optimizer.live_export_limit.load_house_doc",
        lambda: {"plant": {"ess_min_soc_max_writes_per_day": 4}},
    )
    assert mod.max_writes_per_day() == 4
    monkeypatch.setattr(
        "optimizer.live_export_limit.load_house_doc",
        lambda: {"plant": {"ess_min_soc_max_writes_per_day": 0}},
    )
    with pytest.raises(ValueError):
        mod.max_writes_per_day()


def test_loxone_publish_writes_the_entity_scoped_field(channel, monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod
    from integrations.loxone_comm_trace import LoxoneWriteRecord

    sent: list[tuple[str, float]] = []

    def fake_publish(qid, value, *, io_name=""):
        sent.append((qid, value))
        return LoxoneWriteRecord(io_name=io_name, value=value, success=True, written_at="x")

    monkeypatch.setattr("integrations.loxone_writes._publish_setpoint_traced", fake_publish)
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    rows = mod.publish_loxone(cycle)
    assert sent == [("ess.house.set_ess_min_soc", pytest.approx(9.0))]
    assert rows and rows[0]["success"] is True
    # unchanged next cycle: nothing published
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    assert mod.publish_loxone(cycle) == [] and len(sent) == 1


def test_ha_result_is_taken_from_the_setpoint_rows(channel) -> None:
    from integrations import ehal_live_ess_min_soc as mod
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    mod.finish_from_ha_records(cycle, [{"field": "set_ess_min_soc", "success": False}])
    assert load_min_soc_entry("house")["last_written_pct"] is None
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    mod.finish_from_ha_records(cycle, [])
    assert load_min_soc_entry("house")["last_written_pct"] is None


# --- read-back loop: get_ess_soc_min must not raise min_soc ------------------------------------


def test_live_soc_min_is_ignored_when_earnie_writes_it(monkeypatch) -> None:
    from settings import ess_limits_resolve as res

    bat = dict(_BAT, limits_from_live=True)
    tel = {"ess.house.get_ess_soc_min": 12.4}
    monkeypatch.setattr(res, "_writes_device_min_soc", lambda ess_id, bat: False)
    assert res.resolve_effective_ess_limits(bat, telemetry=tel)["min_soc"] == pytest.approx(12.4)
    monkeypatch.setattr(res, "_writes_device_min_soc", lambda ess_id, bat: ess_id == "house")
    assert res.resolve_effective_ess_limits(bat, telemetry=tel)["min_soc"] == pytest.approx(_BASE)


@pytest.fixture
def mapped_primary(monkeypatch):
    """Loxone backend, primary battery ``house`` maps ``set_ess_min_soc``, Earnie writes."""
    from house_config import ess_bindings
    from integrations import ehal_live_ess_min_soc as mod

    house = {"id": "house", "type": "house", "ehal_bindings": {"ess.house.set_ess_min_soc": ""}}
    monkeypatch.setattr(ess_bindings, "mappable_batteries", lambda batteries=None: [house])
    monkeypatch.setattr(ess_bindings, "primary_battery", lambda batteries=None: house)
    monkeypatch.setattr("integrations.ehal_live.is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(mod.live.config, "is_loxone_silent_mode", lambda: False)
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    monkeypatch.setattr(mod, "_state_failure", None)
    monkeypatch.setattr(mod, "_state_failure_logged", False)
    return mod


def test_live_limit_stays_a_limit_where_earnie_does_not_write(mapped_primary, monkeypatch) -> None:
    """Review 2026-11-29 (5): silent, shadow, read_only, OpenEMS or another battery keep the limit."""
    from settings import ess_limits_resolve as res

    mod = mapped_primary
    bat = dict(_BAT, limits_from_live=True)
    tel = {"ess.house.get_ess_soc_min": 12.4}

    def min_soc(b=bat):
        return res.resolve_effective_ess_limits(b, telemetry=tel)["min_soc"]

    assert min_soc() == pytest.approx(_BASE)  # channel active: read-back only
    assert min_soc(dict(bat, control="read_only")) == pytest.approx(12.4)
    other = dict(bat, id="garage")
    assert res._writes_device_min_soc("garage", other) is False
    monkeypatch.setattr(mod.live.config, "is_loxone_silent_mode", lambda: True)
    assert min_soc() == pytest.approx(12.4)
    monkeypatch.setattr(mod.live.config, "is_loxone_silent_mode", lambda: False)
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    assert min_soc() == pytest.approx(12.4)
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    monkeypatch.setattr("integrations.ehal_live.is_ehal_network_backend", lambda: True)
    monkeypatch.setattr("integrations.ehal_live.is_ha_backend", lambda: False)
    assert min_soc() == pytest.approx(12.4)


def test_shadow_and_silent_switch_the_channel_off(mapped_primary, monkeypatch) -> None:
    """Review 2026-11-29 (1): no plan marking, no publish, no write count in shadow / silent."""
    import main
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    mod = mapped_primary
    monkeypatch.setattr(mod, "max_writes_per_day", lambda: 6)
    monkeypatch.setattr(mod.live.config, "get_planning_timezone", lambda: "Europe/Vienna")
    assert mod.channel_binding() == "ess.house.set_ess_min_soc"
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    assert mod.channel_binding() == ""
    cycle, params = main._plan_device_min_soc(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, None)
    assert cycle is None and DEVICE_MIN_SOC_KEY not in params
    assert mod.plan_startup_cycle() is None
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    monkeypatch.setattr(mod.live.config, "is_loxone_silent_mode", lambda: True)
    cycle, params = main._plan_device_min_soc(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, None)
    assert cycle is None and DEVICE_MIN_SOC_KEY not in params
    assert load_min_soc_entry("house")["writes"] == []


# --- plan: the device floor binds, the hold goes out as Automatik ------------------------------


def _matrix(prices: list[float], *, load_kw: float = 0.4) -> list[dict]:
    rows = []
    for t, price in enumerate(prices):
        dt = _START + timedelta(minutes=15 * t)
        rows.append(
            {
                "hour": dt.hour,
                "date": dt.date(),
                "slot_datetime": dt,
                "expected_p_pv": 0.0,
                "expected_p_act": load_kw,
                "k_act": price,
                "k_push_act": 5.0,
                "expected_flex_kw": {},
            }
        )
    return rows


def _held_battery(device_pct: float | None) -> dict:
    from optimizer.powerstation_reserve import prepare_battery_params_for_reserves

    reserve = _res("A", "standby", 1.1)
    reserve["fill_basis_price"] = 25.0
    reserve["fill_basis_at"] = _START.isoformat()
    bat = prepare_battery_params_for_reserves(dict(_BAT), [reserve])
    return apply_device_min_soc(bat, device_pct)


def _socs(battery: dict, soc: float, prices: list[float]) -> tuple[list[float], list[float]]:
    from optimizer.milp import milp_horizon_schedule

    matrix = _matrix(prices)
    schedule = milp_horizon_schedule(
        matrix, soc, battery_params=battery, k_push=5.0, verbose=False, consumers=[]
    )
    assert len(schedule) == len(matrix), "plan fell back (no optimal solve)"
    return (
        [float(s["planned_soc_percent"]) for s in schedule],
        [float(s["milp_plan"]["p_charge"]) for s in schedule],
    )


def test_cheap_phase_plan_keeps_the_device_floor() -> None:
    """P2 lets the plan use a full reserve in a cheap phase; the device would refuse it."""
    without, _ = _socs(_held_battery(None), 12.4, [20.0] * 16)
    assert min(without) < 12.33 - _SOC_TOL  # today's behaviour (no device floor)
    with_device, charge = _socs(_held_battery(12.4), 12.4, [20.0] * 16)
    assert min(with_device) >= 12.4 - _SOC_TOL
    assert max(charge) <= _KW_TOL


def test_start_below_the_device_floor_is_not_forced_up() -> None:
    socs, charge = _socs(_held_battery(12.4), 11.0, [20.0] * 16)
    assert charge[0] <= _KW_TOL
    assert min(socs) >= 11.0 - _SOC_TOL


def test_start_one_step_above_the_device_floor_may_be_used() -> None:
    """The P3 band holds a start one reading step above the floor; the device floor does not.

    Without a device floor the plan keeps 13.0 % (no Automatik release one step above the
    floor). With the device holding 12.4 % the energy above it is free: the plan covers the
    expensive load from it down to the device floor.
    """
    prices = [45.0] * 16
    without, _ = _socs(_held_battery(None), 13.0, prices)
    assert min(without) >= 13.0 - _SOC_TOL  # P3 hold without a device floor
    with_device, charge = _socs(_held_battery(12.4), 13.0, prices)
    assert min(with_device) <= 12.4 + _SOC_TOL
    assert min(with_device) >= 12.4 - _SOC_TOL
    assert max(charge) <= _KW_TOL


@pytest.mark.parametrize(("device_pct", "soc"), [(12.0, 13.0), (12.4, 12.4)])
def test_band_hold_stays_without_a_covering_device_floor_or_at_the_floor(
    device_pct: float, soc: float
) -> None:
    """Device floor below the reserve floor, or a start at the device floor: nothing released."""
    socs, charge = _socs(_held_battery(device_pct), soc, [45.0] * 16)
    assert min(socs) >= soc - _SOC_TOL
    assert max(charge) <= _KW_TOL


def test_device_floor_without_reserve_bounds_the_plan() -> None:
    """Cap blocked a release: the device still holds 12.4 % although no reserve is held."""
    bat = apply_device_min_soc(dict(_BAT), 12.4)
    socs, _ = _socs(bat, 30.0, [40.0] * 16)
    assert min(socs) >= 12.4 - _SOC_TOL
    assert device_bound_kwh(bat, 1.0) == pytest.approx(1.0)


def test_automatik_cap_is_off_when_the_device_holds_the_floor() -> None:
    from optimizer.powerstation_reserve import reserve_floor_discharge_cap_kw

    matrix = _matrix([45.0] * 16)
    assert reserve_floor_discharge_cap_kw(_held_battery(None), 13.0, dt_h=0.25, matrix=matrix) == (
        pytest.approx(0.0)
    )
    assert reserve_floor_discharge_cap_kw(_held_battery(12.4), 13.0, dt_h=0.25, matrix=matrix) is None
    # device below the reserve floor (refill pending / cap): the cap stays
    assert reserve_floor_discharge_cap_kw(_held_battery(9.0), 13.0, dt_h=0.25, matrix=matrix) == (
        pytest.approx(0.0)
    )


def test_hold_at_the_device_floor_goes_out_as_automatik() -> None:
    matrix = _matrix([45.0] * 16)
    hold = (2, 0.0, 13.0)
    out, converted = hold_mode_with_device_floor(
        hold, soc_reading=13.0, battery_params=_held_battery(12.4), matrix=matrix, dt_h=0.25
    )
    assert converted and out == (0, 0.0, 99.0)
    # above the band: a price-driven hold stays Entladesperre
    out, converted = hold_mode_with_device_floor(
        hold, soc_reading=40.0, battery_params=_held_battery(12.4), matrix=matrix, dt_h=0.25
    )
    assert not converted and out == hold
    # device below the reserve floor: Entladesperre holds the gap
    out, converted = hold_mode_with_device_floor(
        hold, soc_reading=10.0, battery_params=_held_battery(9.5), matrix=matrix, dt_h=0.25
    )
    assert not converted
    # without the channel nothing changes
    out, converted = hold_mode_with_device_floor(
        hold, soc_reading=13.0, battery_params=_held_battery(None), matrix=matrix, dt_h=0.25
    )
    assert not converted and DEVICE_MIN_SOC_KEY not in _held_battery(None)


def test_forced_modes_are_never_converted() -> None:
    matrix = _matrix([45.0] * 16)
    for control in ((1, 2.0, 20.0), (3, 2.0, 12.4), (0, 0.0, 99.0)):
        out, converted = hold_mode_with_device_floor(
            control, soc_reading=12.0, battery_params=_held_battery(12.4), matrix=matrix, dt_h=0.25
        )
        assert not converted and out == control


# --- HA write path ---------------------------------------------------------------------------


@pytest.fixture
def ha(monkeypatch):
    from integrations import ehal_live
    from integrations.ha_adapter import HaAdapter, HaConfig

    def install(*, mapped: bool):
        keys = [
            "set_ess_active_power",
            "set_ess_charge_power_limit",
            "set_ess_discharge_power_limit",
            "set_ess_mode",
        ] + (["set_ess_min_soc"] if mapped else [])
        entities = {f"ess.house.{k}": "" for k in keys}
        adapter = HaAdapter(
            HaConfig(
                base_url="http://ha:8123",
                token="t",
                adapter_id="test",
                entities=entities,
                setpoint_qids={k: k for k in entities},
            )
        )
        monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
        monkeypatch.setattr(ehal_live, "get_network_adapter", lambda: adapter)
        monkeypatch.setattr(ehal_live.config, "get_battery_params", lambda: dict(_BAT))
        return adapter

    return install


def test_ha_publishes_the_min_soc_only_in_a_write_cycle(ha) -> None:
    from integrations import ehal_live
    from integrations.ehal_write import load_published

    ha(mapped=True)
    error, rows = ehal_live.write_ess_setpoints_from_control(0, 0.0, min_soc_pct=12.4)
    assert error is None
    assert load_published()["ess.house.set_ess_min_soc"] == pytest.approx(12.4)
    assert any(r["field"] == "set_ess_min_soc" and r["success"] for r in rows)
    _error, rows = ehal_live.write_ess_setpoints_from_control(0, 0.0)
    assert not any(r["field"] == "set_ess_min_soc" for r in rows)


def test_ha_skips_the_min_soc_when_not_mapped(ha) -> None:
    from integrations import ehal_live
    from integrations.ehal_write import load_published

    ha(mapped=False)
    _error, rows = ehal_live.write_ess_setpoints_from_control(0, 0.0, min_soc_pct=12.4)
    assert "ess.house.set_ess_min_soc" not in load_published()
    assert not any(r["field"] == "set_ess_min_soc" and r.get("success") for r in rows)


# --- main.py: decision before the solve ------------------------------------------------------


def test_cycle_decision_marks_the_battery_params(channel, monkeypatch) -> None:
    import main
    from integrations import ehal_live_ess_min_soc as mod

    reserves = [_res("A", "standby", 0.6)]
    cycle, params = main._plan_device_min_soc(dict(_BAT), reserves, 40.0, None)
    assert cycle is not None and cycle.write_pct == pytest.approx(9.0)
    # nothing written yet: the plan keeps the old reserve hold in this cycle
    assert DEVICE_MIN_SOC_KEY not in params
    mod.finish_cycle(cycle, success=True)
    cycle, params = main._plan_device_min_soc(dict(_BAT), reserves, 40.0, None)
    assert cycle.write_pct is None
    assert params[DEVICE_MIN_SOC_KEY] == pytest.approx(9.0)


# --- review 2026-11-29 (2): the plan relies only on what the device surely holds ------------


def test_plan_relies_on_the_lower_value_in_a_write_cycle(channel) -> None:
    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    _cycle(full)
    release = _cycle([_res("A", "discharging", 0.6), _res("B", "standby", 0.5)])
    assert release.write_pct == pytest.approx(8.4) and release.held_pct == pytest.approx(8.4)
    raise_ = _cycle(full, success=False)
    assert raise_.write_pct == pytest.approx(12.4)
    assert raise_.held_pct == pytest.approx(8.4)  # write may fail: the old value is sure
    retry = _cycle(full)
    assert retry.held_pct == pytest.approx(8.4)  # the failed write left 8.4 on the device
    after = _cycle(full)
    assert after.write_pct is None and after.held_pct == pytest.approx(12.4)


def test_refused_value_is_planned_with_the_read_back(channel, caplog) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    big = [_res("A", "standby", 4.5)]  # 5 % + 30 % → 35 %: outside a 0–20 % cutoff range
    _cycle(big)
    tel = {"ess.house.get_ess_soc_min": 20.0}
    later = _START + timedelta(minutes=25)  # past the confirm window
    with caplog.at_level(logging.WARNING, logger="integrations.ehal_live_ess_min_soc"):
        for _ in range(2):
            cycle = mod.plan_cycle(dict(_BAT), big, 60.0, telemetry=tel, now=later)
            assert cycle.write_pct is None  # no rewrite of the refused value
            assert cycle.held_pct == pytest.approx(20.0)
            mod.finish_cycle(cycle, success=None, now=later)
    assert len([r for r in caplog.records if "Gerät meldet Min-SoC" in r.getMessage()]) == 1
    # the device below the reserve floor: the old mechanism holds the rest
    from optimizer.ess_min_soc import device_holds_floor

    bat = apply_device_min_soc(dict(_BAT), cycle.held_pct)
    assert not device_holds_floor(bat, 0.35 * _CAP)


# --- review 2026-11-29 (3): HA package writes the field only on a new value --------------------


def test_ha_package_never_reasserts_the_device_min_soc() -> None:
    from ehal.push_signals import Signal
    from integrations.ha_carrier_automations import _setpoint_automation

    def lines(ehal_id: str) -> str:
        sig = Signal(group="ESS", ehal_id=ehal_id, old_name="", title="", digital=False)
        return "\n".join(_setpoint_automation(sig, skip_active_power=False, repeat_s=30.0))

    min_soc = lines("ess.house.set_ess_min_soc")
    assert "trigger: state" in min_soc
    assert "time_pattern" not in min_soc and "event: start" not in min_soc
    limit = lines("ess.house.set_ess_charge_power_limit")
    assert "time_pattern" in limit and "event: start" in limit


# --- review 2026-11-29 (4): the min-SoC write never stops the other writes --------------------


def test_loxone_publish_error_is_logged_not_raised(channel, monkeypatch, caplog) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    def broken(*a, **kw):
        raise ConnectionError("ledger down")

    monkeypatch.setattr("integrations.loxone_writes._publish_setpoint_traced", broken)
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    with caplog.at_level(logging.ERROR, logger="integrations.ehal_live_ess_min_soc"):
        assert mod.publish_loxone(cycle) == []
    assert any("Loxone-Schreiben fehlgeschlagen" in r.getMessage() for r in caplog.records)


def test_unsaved_state_switches_the_channel_off(mapped_primary, monkeypatch, caplog) -> None:
    from runtime_store import ess_min_soc_state

    mod = mapped_primary
    monkeypatch.setattr(mod, "max_writes_per_day", lambda: 6)
    monkeypatch.setattr(mod.live.config, "get_planning_timezone", lambda: "Europe/Vienna")

    def broken(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(ess_min_soc_state, "save_min_soc_entry", broken)
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    with caplog.at_level(logging.ERROR, logger="integrations.ehal_live_ess_min_soc"):
        mod.finish_cycle(cycle, success=True, now=_START)  # does not raise
        assert mod.channel_binding() == ""
        assert mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START) is None
        mod.channel_binding()
    off = [r for r in caplog.records if "Zustandsdatei nicht speicherbar" in r.getMessage()]
    assert len(off) == 1  # logged once, not on every call
    # re-review N1: the device still holds Earnie's floor, so the live minimum (same register)
    # must not become the base min_soc while the channel is off
    from settings import ess_limits_resolve as res

    bat = dict(_BAT, limits_from_live=True)
    tel = {"ess.house.get_ess_soc_min": 12.4}
    assert res.resolve_effective_ess_limits(bat, telemetry=tel)["min_soc"] == pytest.approx(_BASE)


def test_value_missing_from_the_ha_document_is_not_counted(channel, caplog) -> None:
    from integrations import ehal_live_ess_min_soc as mod
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 0.6)], 40.0, now=_START)
    with caplog.at_level(logging.ERROR, logger="integrations.ehal_live_ess_min_soc"):
        mod.finish_from_ha_records(cycle, [])  # does not raise
    assert load_min_soc_entry("house")["writes"] == []
    assert any("nicht im HA-Sollwertdokument" in r.getMessage() for r in caplog.records)


def test_failed_decision_is_logged_and_keeps_the_old_hold(channel, monkeypatch, caplog) -> None:
    import main
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr(
        "runtime_store.shadow.hooks.should_invoke_setpoint_writes", lambda silent: True
    )

    def broken():
        raise ValueError("plant.ess_min_soc_max_writes_per_day muss ...")

    monkeypatch.setattr(mod, "max_writes_per_day", broken)
    with caplog.at_level(logging.ERROR):
        cycle, params = main._plan_device_min_soc(
            dict(_BAT), [_res("A", "standby", 0.6)], 40.0, None
        )
    assert cycle is None and DEVICE_MIN_SOC_KEY not in params
    assert any("set_ess_min_soc" in r.getMessage() for r in caplog.records)


def test_startup_writes_once_and_not_again_after_a_restart(channel, monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: 40.0)
    monkeypatch.setattr(mod.live.config, "get_battery_params", lambda: dict(_BAT))
    monkeypatch.setattr(
        "optimizer.powerstation_live.load_active_reserves", lambda: [_res("A", "standby", 0.6)]
    )
    first = mod.plan_startup_cycle()
    assert first is not None and first.write_pct == pytest.approx(9.0)
    assert first.decision.reason == "Start"
    mod.finish_cycle(first, success=True)
    second = mod.plan_startup_cycle()
    assert second is not None and second.write_pct is None


def test_startup_leaves_a_changed_reserve_state_to_the_first_cycle(channel, monkeypatch) -> None:
    """Production 2026-11-30: a restart during an appliance run wrote a hold and a release.

    The last cycle saw the reserve released (``discharging``, triggers synced from telemetry);
    the slot advance then booked it empty. The startup reads the stored state without the
    trigger sync, so it saw ``empty`` and latched a hold (5.7 → 7.0 %), and the first cycle,
    with the appliance still running, released it again (7.0 → 5.7 %): two writes for nothing.
    """
    from integrations import ehal_live_ess_min_soc as mod

    released = _cycle([_res("A", "discharging", 0.6, stored=0.3)], soc=30.0)
    assert released.write_pct == pytest.approx(5.0)
    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: 7.0)
    monkeypatch.setattr(mod.live.config, "get_battery_params", lambda: dict(_BAT))
    monkeypatch.setattr(
        "optimizer.powerstation_live.load_active_reserves",
        lambda: [_res("A", "empty", 0.6, stored=0.0)],
    )
    assert mod.plan_startup_cycle() is None


def test_startup_without_soc_defers_to_the_first_cycle(channel, monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    monkeypatch.setattr("integrations.ehal_live.read_ess_soc", lambda: None)
    assert mod.plan_startup_cycle() is None


def test_mapping_on_a_secondary_battery_warns(monkeypatch, caplog) -> None:
    from house_config import ess_bindings
    from integrations import ehal_live_ess_min_soc as mod

    house = {"id": "house", "type": "house", "ehal_bindings": {}}
    second = {"id": "garage", "type": "house", "ehal_bindings": {"ess.garage.set_ess_min_soc": ""}}
    monkeypatch.setattr(ess_bindings, "mappable_batteries", lambda batteries=None: [house, second])
    monkeypatch.setattr(ess_bindings, "primary_battery", lambda batteries=None: house)
    monkeypatch.setattr(mod, "_warned_secondary", set())
    monkeypatch.setattr("integrations.ehal_live.is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(mod.live.config, "is_loxone_silent_mode", lambda: False)
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    with caplog.at_level(logging.WARNING, logger="integrations.ehal_live_ess_min_soc"):
        assert mod.channel_binding() == ""
        mod.channel_binding()
    hits = [r for r in caplog.records if "garage" in r.getMessage()]
    assert len(hits) == 1


# --- live page 2026-11-29: written value vs. device value ---------------------------------------


def _written_then_read_back(read_back: float):
    from integrations import ehal_live_ess_min_soc as mod

    big = [_res("A", "standby", 4.5)]
    first = _cycle(big)
    later = _START + timedelta(minutes=25)  # past the confirm window
    tel = {"ess.house.get_ess_soc_min": read_back}
    cycle = mod.plan_cycle(dict(_BAT), big, 60.0, telemetry=tel, now=later)
    mod.finish_cycle(cycle, success=None, now=later)
    return mod, first.write_pct


def test_status_names_a_device_value_that_differs_from_the_written_one(channel, monkeypatch) -> None:
    mod, written = _written_then_read_back(20.0)
    # The writes were counted on the test's day; "today" must be that day, not the real one.
    test_day = mod.local_today(_START + timedelta(minutes=15))
    monkeypatch.setattr(mod, "local_today", lambda now=None: test_day)
    text = mod.status_text("house")
    assert f"Sollwert {written:.1f} %" in text
    assert "Gerät meldet 20.0 %" in text
    assert "nicht übernommen" in text
    assert "Schreibvorgänge heute 1 / 6" in text


def test_status_with_a_matching_device_value(channel) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    big = [_res("A", "standby", 4.5)]
    written = _cycle(big).write_pct
    later = _START + timedelta(minutes=15)
    tel = {"ess.house.get_ess_soc_min": written}
    cycle = mod.plan_cycle(dict(_BAT), big, 60.0, telemetry=tel, now=later)
    mod.finish_cycle(cycle, success=None, now=later)
    text = mod.status_text("house")
    assert f"Gerät meldet {written:.1f} %" in text
    assert "nicht übernommen" not in text


def test_hold_note_for_the_write_table_when_nothing_was_written(channel) -> None:
    mod, written = _written_then_read_back(20.0)
    note = mod.min_soc_hold_note("house")
    assert note.startswith("Kein Schreiben nötig")
    assert f"Sollwert {written:.1f} %" in note
    assert "zuletzt geschrieben 01:00" in note  # 00:00 UTC = 01:00 Vienna
    assert "Gerät meldet 20.0 %" in note


def test_write_table_uses_the_hold_note_for_set_ess_min_soc(monkeypatch) -> None:
    from integrations import ehal_live_ess_min_soc as mod
    import ui.loxone_debug  # noqa: F401 — loads loxone_debug_rows in the app's import order
    from ui import loxone_debug_rows as rows

    monkeypatch.setattr(mod, "min_soc_hold_note", lambda battery_id=None: "Kein Schreiben nötig — X")
    assert rows.not_in_last_run_message("set_ess_min_soc", "Merker") == "Kein Schreiben nötig — X"
    assert rows.not_in_last_run_message("set_ess_mode", "Merker") == "Nicht im letzten Lauf"
    assert rows.not_in_last_run_message("set_ess_min_soc", "") == ""


def test_status_right_after_a_new_write_waits_for_the_device(channel) -> None:
    """A read-back from before this cycle's write is no answer to the new value."""
    from integrations import ehal_live_ess_min_soc as mod

    old = _cycle([_res("A", "standby", 4.5)]).write_pct
    tel = {"ess.house.get_ess_soc_min": old}
    later = _START + timedelta(minutes=15)
    first = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 4.5)], 60.0, telemetry=tel, now=later)
    mod.finish_cycle(first, success=None, now=later)
    again = _START + timedelta(minutes=30)
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 2.0)], 60.0, telemetry=tel, now=again)
    assert cycle.write_pct is not None and abs(cycle.write_pct - old) > 1.0
    mod.finish_cycle(cycle, success=True, now=again)
    text = mod.status_text("house")
    assert f"Sollwert {cycle.write_pct:.1f} %" in text
    assert "nicht übernommen" not in text
    assert "noch keine Rückmeldung" in text


def test_status_drops_a_device_value_that_is_no_longer_reported(channel) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    _written_then_read_back(20.0)
    later = _START + timedelta(minutes=30)
    cycle = mod.plan_cycle(dict(_BAT), [_res("A", "standby", 4.5)], 60.0, telemetry={}, now=later)
    mod.finish_cycle(cycle, success=None, now=later)
    text = mod.status_text("house")
    assert "Gerät meldet 20.0 %" not in text
    assert "Gerät meldet keinen Wert" in text


def test_held_device_min_soc_is_the_read_back_after_the_write(channel) -> None:
    mod, written = _written_then_read_back(20.0)
    assert mod.held_device_min_soc_pct("house") == pytest.approx(20.0)


def test_held_device_min_soc_right_after_a_write_is_the_written_value(channel) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    written = _cycle([_res("A", "standby", 4.5)]).write_pct
    assert mod.held_device_min_soc_pct("house") == pytest.approx(written)


# --- live 2026-12-01: the inverter takes a new value only after minutes -----------------------


def test_slow_device_is_planned_with_its_read_back_without_a_warning(channel, caplog) -> None:
    """NAS log 2026-12-02: 47082 took a new value 11 min after the write. Until the device
    confirms, the plan uses what it reports (the old value), and nothing warns."""
    from integrations import ehal_live_ess_min_soc as mod

    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    written = _cycle(full).write_pct
    tel = {"ess.house.get_ess_soc_min": 5.0}  # still the old value
    with caplog.at_level(logging.WARNING, logger="integrations.ehal_live_ess_min_soc"):
        for minutes in (1, 5, 11):
            now = _START + timedelta(minutes=minutes)
            cycle = mod.plan_cycle(dict(_BAT), full, 40.0, telemetry=tel, now=now)
            assert cycle.write_pct is None
            assert cycle.held_pct == pytest.approx(5.0)
            mod.finish_cycle(cycle, success=None, now=now)
        now = _START + timedelta(minutes=12)
        confirmed = {"ess.house.get_ess_soc_min": written}
        cycle = mod.plan_cycle(dict(_BAT), full, 40.0, telemetry=confirmed, now=now)
        assert cycle.held_pct == pytest.approx(written)
        mod.finish_cycle(cycle, success=None, now=now)
    assert not [r for r in caplog.records if "Gerät meldet Min-SoC" in r.getMessage()]


def test_lost_write_warns_after_the_confirm_window(channel, caplog) -> None:
    """NAS log 2026-12-01 21:45: the hub sends only on a change, the write was lost and the
    device kept 5.0 %. The warning comes once the confirm window has passed."""
    from integrations import ehal_live_ess_min_soc as mod

    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    _cycle(full)
    tel = {"ess.house.get_ess_soc_min": 5.0}
    with caplog.at_level(logging.WARNING, logger="integrations.ehal_live_ess_min_soc"):
        for minutes in (15, 19):
            now = _START + timedelta(minutes=minutes)
            cycle = mod.plan_cycle(dict(_BAT), full, 40.0, telemetry=tel, now=now)
            mod.finish_cycle(cycle, success=None, now=now)
        assert not [r for r in caplog.records if "Gerät meldet Min-SoC" in r.getMessage()]
        now = _START + timedelta(minutes=21)
        cycle = mod.plan_cycle(dict(_BAT), full, 40.0, telemetry=tel, now=now)
        assert cycle.held_pct == pytest.approx(5.0)
        mod.finish_cycle(cycle, success=None, now=now)
    assert len([r for r in caplog.records if "Gerät meldet Min-SoC" in r.getMessage()]) == 1


def test_status_while_the_device_has_not_taken_the_new_value_yet(channel) -> None:
    from integrations import ehal_live_ess_min_soc as mod

    full = [_res("A", "standby", 0.6), _res("B", "standby", 0.5)]
    _cycle(full)
    now = _START + timedelta(minutes=5)
    cycle = mod.plan_cycle(
        dict(_BAT), full, 40.0, telemetry={"ess.house.get_ess_soc_min": 5.0}, now=now
    )
    mod.finish_cycle(cycle, success=None, now=now)
    text = mod.status_text("house")
    assert "Gerät meldet 5.0 %" in text
    assert "neuer Wert noch nicht übernommen" in text
    assert "Earnie hält die Reserve per Entladesperre" in text
    assert "— nicht übernommen" not in text
