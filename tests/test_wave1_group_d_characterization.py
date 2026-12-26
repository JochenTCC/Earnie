"""Characterization tests for the wave-1 complexity splits, group D (internal doc complexity-gate-15).

They pin today's behaviour of branches the module tests do not reach: reserve trigger sync and
release, fill basis, reserve price floor checks, reference-flex block move, recorder dump
selection, push inbox reads, snow state validation, savings ledger chain start.
"""
from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from optimizer import powerstation_live as live
from optimizer import reserve_price_floor as rpf
from optimizer import sim_reference_flex as srf
from runtime_store import cycle_recorder
from runtime_store import ehal_push_inbox as inbox
from runtime_store import pv_snow_state
from runtime_store import savings_ledger_daemon as hook
from tests.test_savings_ledger_daemon import _closed, _cycle, ledger  # noqa: F401

T0 = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)


# --- powerstation_live.sync_triggers_from_telemetry -------------------------------------------


@pytest.fixture
def sync_env(monkeypatch):
    calls: dict[str, list] = {"signal": [], "trigger": [], "confirm": []}
    kinds: dict[str, str | None] = {}
    confirm = {"value": False}
    monkeypatch.setattr(live, "_consumers_by_id", lambda *_a: {"c": {}})

    def fake_signal(appliance_id, *, telemetry, consumers_by_id, on_read_error=None):
        calls["signal"].append(appliance_id)
        return kinds.get(appliance_id)

    def fake_confirm(ps_id, *, now=None):
        calls["confirm"].append(ps_id)
        return confirm["value"]

    monkeypatch.setattr(live, "appliance_run_signal_kind", fake_signal)
    monkeypatch.setattr(live, "confirm_power_signal", fake_confirm)
    monkeypatch.setattr(
        live, "set_trigger", lambda ps_id, *, active, now=None: calls["trigger"].append(ps_id)
    )
    return SimpleNamespace(calls=calls, kinds=kinds, confirm=confirm)


def test_sync_skips_reserve_without_powerstation_id(sync_env):
    live.sync_triggers_from_telemetry(None, [{"appliance_ids": ["wm"]}], now=T0)
    assert sync_env.calls == {"signal": [], "trigger": [], "confirm": []}


def test_sync_reads_singular_appliance_id_when_list_is_empty(sync_env):
    sync_env.kinds["wm"] = live.SIGNAL_DIGITAL
    live.sync_triggers_from_telemetry(
        None,
        [{"powerstation_id": "vps", "appliance_ids": [" ", None], "appliance_id": " wm "}],
        now=T0,
    )
    assert sync_env.calls["signal"] == ["wm"]
    assert sync_env.calls["trigger"] == ["vps"]
    assert sync_env.calls["confirm"] == []


def test_sync_digital_wins_over_power(sync_env):
    sync_env.kinds.update({"a": live.SIGNAL_POWER, "b": live.SIGNAL_DIGITAL})
    live.sync_triggers_from_telemetry(
        None, [{"powerstation_id": "vps", "appliance_ids": ["a", "b"]}], now=T0
    )
    assert sync_env.calls["trigger"] == ["vps"]
    assert sync_env.calls["confirm"] == []


def test_sync_power_waits_for_confirmation_then_pack_power_releases(sync_env):
    sync_env.kinds["a"] = live.SIGNAL_POWER
    reserves = [{"powerstation_id": "vps", "appliance_ids": ["a"]}]
    live.sync_triggers_from_telemetry({}, reserves, now=T0)
    assert sync_env.calls["confirm"] == ["vps"]
    assert sync_env.calls["trigger"] == []
    live.sync_triggers_from_telemetry({"ess.vps.sens_ess_power": 5000.0}, reserves, now=T0)
    assert sync_env.calls["trigger"] == ["vps"]
    sync_env.confirm["value"] = True
    live.sync_triggers_from_telemetry({}, reserves, now=T0)
    assert sync_env.calls["trigger"] == ["vps", "vps"]


def test_sync_running_reserve_keeps_run_without_confirmation(sync_env):
    sync_env.kinds["a"] = live.SIGNAL_POWER
    live.sync_triggers_from_telemetry(
        {}, [{"powerstation_id": "vps", "appliance_ids": ["a"], "state": "discharging"}], now=T0
    )
    assert sync_env.calls["confirm"] == []
    assert sync_env.calls["trigger"] == ["vps"]


# --- powerstation_live.release_virtual_reserves_on_appliance_start ---------------------------


@pytest.fixture
def release_env(monkeypatch):
    calls: dict[str, list] = {"consumers": [], "signal": [], "trigger": [], "note": []}
    powerstations = [
        {"id": "v1", "backing": "virtual"},
        {"id": "v2"},
        {"id": "p1", "backing": "physical"},
    ]
    groups = {
        "v1": [{"id": ""}, {"id": "wm"}, {"id": "dw"}],
        "v2": [{"id": "dryer"}],
        "p1": [{"id": "pump"}],
    }
    states = {
        "v1": {"trigger_active": False, "kwh": 1.0},
        "v2": {"trigger_active": True, "kwh": 0.0},
        "p1": {"trigger_active": False, "kwh": 1.0},
    }
    kinds = {"wm": live.SIGNAL_DIGITAL, "dw": live.SIGNAL_DIGITAL, "dryer": live.SIGNAL_DIGITAL}
    monkeypatch.setattr(live, "_planning_powerstations", lambda *_a: powerstations)
    monkeypatch.setattr(live, "_reserve_appliances", lambda *_a: [])
    monkeypatch.setattr(live, "_group_reserve_appliances", lambda *_a, **_k: groups)
    monkeypatch.setattr(live, "load_reserve_states", lambda: states)
    monkeypatch.setattr(live, "protected_kwh_from_state", lambda entry: entry["kwh"])

    def fake_consumers(*_a):
        calls["consumers"].append(1)
        return {}

    def fake_signal(appliance_id, *, telemetry, consumers_by_id, on_read_error=None):
        calls["signal"].append(appliance_id)
        return kinds.get(appliance_id)

    monkeypatch.setattr(live, "_consumers_by_id", fake_consumers)
    monkeypatch.setattr(live, "appliance_run_signal_kind", fake_signal)
    monkeypatch.setattr(
        live, "set_trigger", lambda ps_id, *, active, now=None: calls["trigger"].append(ps_id)
    )
    monkeypatch.setattr(
        live, "note_run_signal", lambda ps_id, *, now=None: calls["note"].append(ps_id)
    )
    return SimpleNamespace(calls=calls, states=states, groups=groups)


def test_release_checks_each_virtual_reserve_once_and_stops_at_first_signal(release_env):
    assert live.release_virtual_reserves_on_appliance_start(now=T0) == ["v1"]
    calls = release_env.calls
    # Consumers are read once for all reserves; the appliance without id is not read.
    assert calls["consumers"] == [1]
    assert calls["signal"] == ["wm", "dryer"]
    assert calls["trigger"] == ["v1"]
    # The latched reserve v2 only stamps its run.
    assert calls["note"] == ["v2"]


def test_release_skips_empty_unlatched_reserve_and_missing_state(release_env):
    release_env.states["v1"]["kwh"] = 0.0
    del release_env.states["v2"]
    assert live.release_virtual_reserves_on_appliance_start(now=T0) == []
    assert release_env.calls["consumers"] == []
    assert release_env.calls["signal"] == []


def test_release_without_any_signal_latches_nothing(release_env):
    release_env.groups["v1"] = [{"id": "quiet"}]
    release_env.groups["v2"] = [{"id": "quiet"}]
    assert live.release_virtual_reserves_on_appliance_start(now=T0) == []
    assert release_env.calls["signal"] == ["quiet", "quiet"]
    assert release_env.calls["trigger"] == []
    assert release_env.calls["note"] == []


# --- powerstation_live.update_reserve_fill_basis ---------------------------------------------


@pytest.fixture
def basis_env(monkeypatch):
    from runtime_store import powerstation_reserves as store

    calls: dict[str, list] = {"clear": [], "set": [], "save": []}
    states = {"v1": {"name": "v1"}, "v2": {"name": "v2"}}
    plan = {"value": None}
    monkeypatch.setattr(live, "load_reserve_states", lambda: states)
    monkeypatch.setattr(store, "clear_fill_basis", lambda entry: calls["clear"].append(entry["name"]))
    monkeypatch.setattr(
        store,
        "set_fill_basis",
        lambda entry, *, price, at: calls["set"].append((entry["name"], price, at)),
    )
    monkeypatch.setattr(store, "save_reserve_states", lambda s: calls["save"].append(sorted(s)))
    monkeypatch.setattr(rpf, "reserve_price_floor", lambda *_a, **_k: plan["value"])
    return SimpleNamespace(calls=calls, plan=plan, states=states)


def _fake_plan(pays, price, at):
    return rpf.ReserveFloorPlan(
        base_kwh=0.0,
        reserve_floor_kwh=1.0,
        reserve_kwh=1.0,
        pays=pays,
        fill_price=[price] * len(pays),
        fill_at=[at] * len(pays),
        floor_kwh=[0.0] * len(pays),
    )


_MATRIX = [{"slot_datetime": T0}, {"slot_datetime": T0 + timedelta(minutes=15)}]
_VIRTUAL = [
    {"powerstation_id": "v1", "backing": "virtual"},
    {"powerstation_id": "v3", "backing": "virtual"},
    {"powerstation_id": "p1", "backing": "physical"},
]


def test_fill_basis_without_virtual_reserve_does_nothing(basis_env):
    live.update_reserve_fill_basis({"x": 1}, _MATRIX, [{"powerstation_id": "p1"}], dt_h=0.25)
    assert basis_env.calls == {"clear": [], "set": [], "save": []}


def test_fill_basis_cleared_without_primary_or_paying_slot(basis_env):
    live.update_reserve_fill_basis([{}], _MATRIX, _VIRTUAL, dt_h=0.25)
    basis_env.plan["value"] = _fake_plan([False, False], None, None)
    live.update_reserve_fill_basis({"x": 1}, _MATRIX, _VIRTUAL, dt_h=0.25)
    assert basis_env.calls["clear"] == ["v1", "v1"]
    assert basis_env.calls["set"] == []
    assert basis_env.calls["save"] == [["v1", "v2"], ["v1", "v2"]]


def test_fill_basis_set_from_past_source_cleared_for_future_source(basis_env, caplog):
    basis_env.plan["value"] = _fake_plan([False, True], 12, T0 - timedelta(hours=1))
    with caplog.at_level("INFO", logger=live.logger.name):
        live.update_reserve_fill_basis([{"x": 1}], _MATRIX, _VIRTUAL, dt_h=0.25)
    assert basis_env.calls["set"] == [("v1", 12.0, T0 - timedelta(hours=1))]
    assert isinstance(basis_env.calls["set"][0][1], float)
    assert "Füllbasis 12.000" in caplog.text
    basis_env.plan["value"] = _fake_plan([True], 12.0, T0 + timedelta(minutes=15))
    live.update_reserve_fill_basis({"x": 1}, _MATRIX, _VIRTUAL, dt_h=0.25)
    assert basis_env.calls["clear"] == ["v1"]


def test_fill_basis_paying_slot_without_fill_price_fails_loud(basis_env):
    basis_env.plan["value"] = _fake_plan([False, True], None, T0)
    with pytest.raises(ValueError, match="Slot 1 lohnt sich ohne Füllpreis"):
        live.update_reserve_fill_basis({"x": 1}, _MATRIX, _VIRTUAL, dt_h=0.25)
    assert basis_env.calls["save"] == []


# --- reserve_price_floor -----------------------------------------------------------------------


def _bat(**extra):
    bat = {
        "battery_capacity_kwh": 10.0,
        "efficiency": 0.95,
        rpf.RESERVE_KWH_KEY: 2.0,
        rpf.FLOOR_SOC_KEY: 30.0,
        rpf.BASE_MIN_SOC_KEY: 10.0,
    }
    bat.update(extra)
    return bat


def _price_matrix(prices):
    return [
        {"slot_datetime": T0 + timedelta(minutes=15 * t), "k_act": p} for t, p in enumerate(prices)
    ]


@pytest.mark.parametrize(
    ("bat", "dt_h", "match"),
    [
        (_bat(), 0.0, "dt_h must be > 0"),
        ({k: v for k, v in _bat().items() if k != "efficiency"}, 0.25, "ohne efficiency"),
        (_bat(efficiency=1.5), 0.25, "außerhalb"),
        (_bat(**{rpf.BASIS_PRICE_KEY: 5.0, rpf.BASIS_AT_KEY: "2026-11-02T10:00:00"}), 0.25, "ohne Zeitzone"),
    ],
)
def test_reserve_price_floor_fails_loud(bat, dt_h, match):
    with pytest.raises(ValueError, match=match):
        rpf.reserve_price_floor(bat, _price_matrix([10.0, 30.0]), horizon=2, dt_h=dt_h)


def test_reserve_price_floor_without_reserve_is_none():
    assert rpf.reserve_price_floor(_bat(**{rpf.RESERVE_KWH_KEY: 0}), [], horizon=0, dt_h=0.0) is None


def test_reserve_price_floor_basis_and_slot_sources():
    at = "2026-11-02T10:00:00Z"
    bat = _bat(**{rpf.BASIS_PRICE_KEY: 20.0, rpf.BASIS_AT_KEY: at, "idle_drain_kw": 0.02})
    plan = rpf.reserve_price_floor(bat, _price_matrix([25.0, 5.0, 40.0, 30.0]), horizon=9, dt_h=0.25)
    assert plan.pays == [True, False, True, True]
    assert plan.fill_price == [20.0, None, 5.0, 5.0]
    basis_at = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    assert plan.fill_at == [basis_at, None, T0 + timedelta(minutes=15), T0 + timedelta(minutes=15)]
    assert plan.floor_kwh == [3.0, 3.0, 3.0, 3.0]
    assert plan.base_kwh == 1.0


# --- sim_reference_flex._move_to_cheapest_block ---------------------------------------------


def test_move_to_cheapest_block_without_active_slot_keeps_plan():
    planned = [0.0, 0.0]
    assert srf._move_to_cheapest_block(planned, [0, 1], [], {}) is True
    assert planned == [0.0, 0.0]


def test_move_to_cheapest_block_missing_price_fails_loud():
    day = datetime(2026, 6, 1)
    matrix = [{"slot_datetime": day + timedelta(minutes=15 * t)} for t in range(4)]
    prices = {matrix[t]["slot_datetime"]: 10.0 for t in (0, 1, 3)}
    with pytest.raises(ValueError, match="günstigsten Block"):
        srf._move_to_cheapest_block([1.0, 0.0, 0.0, 0.0], [0, 1, 2, 3], matrix, prices)


def test_move_to_cheapest_block_moves_to_cheaper_start_and_keeps_tie():
    day = datetime(2026, 6, 1)
    matrix = [{"slot_datetime": day + timedelta(minutes=15 * t)} for t in range(5)]
    prices = {row["slot_datetime"]: p for row, p in zip(matrix, [30.0, 20.0, 5.0, 5.0, 30.0])}
    planned = [2.0, 1.0, 0.0, 0.0, 0.0]
    assert srf._move_to_cheapest_block(planned, [0, 1, 2, 3, 4], matrix, prices) is True
    assert planned == [0.0, 0.0, 2.0, 1.0, 0.0]
    assert srf._move_to_cheapest_block(planned, [0, 1, 2, 3, 4], matrix, prices) is True
    assert planned == [0.0, 0.0, 2.0, 1.0, 0.0]


def test_move_to_cheapest_block_unpublished_window_reports_false():
    day = datetime(2026, 6, 1, 23, 0)
    matrix = [{"slot_datetime": day + timedelta(minutes=15 * t)} for t in range(8)]
    prices = {row["slot_datetime"]: 10.0 for row in matrix}
    # Window starts after the day-ahead publication: the next day counts as published.
    assert srf._move_to_cheapest_block([1.0] * 8, list(range(8)), matrix, prices) is True
    early = [{"slot_datetime": datetime(2026, 6, 1, 11, 0) + timedelta(hours=t)} for t in range(14)]
    early_prices = {row["slot_datetime"]: 10.0 for row in early}
    planned = [1.0] * 14
    assert srf._move_to_cheapest_block(planned, list(range(14)), early, early_prices) is False


def test_shaped_flex_without_shape_starts_at_first_eligible_slot():
    result = srf.build_shaped_flex_kw_per_slot(
        3,
        [{"id": "a", "nominal_power_kw": 2.0}, {"id": "b", "nominal_power_kw": 2.0}],
        {"a": 0.25, "b": 0.0},
        {"a": [0.0, 0.0, 0.0]},
        {"a": [1, 2], "b": []},
    )
    assert result.no_shape_ids == ["a"]
    assert result.per_slot == [{"a": 0.0, "b": 0.0}, {"a": 1.0, "b": 0.0}, {"a": 0.0, "b": 0.0}]


# --- cycle_recorder.collect_recorder_dump_payload --------------------------------------------


def _segment(root, day: date, entries) -> None:
    path = root / f"cycles_{day.isoformat()}.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry) + "\n\n")


def test_recorder_dump_selects_recent_segments_and_known_configs(tmp_path):
    today = date.today()
    _segment(tmp_path, today, [{"timestamp": "b", "config_hash": "h1"}, {"config_hash": ""}])
    _segment(tmp_path, today - timedelta(days=1), [{"timestamp": "a", "config_hash": "h2"}, {}])
    _segment(tmp_path, today - timedelta(days=5), [{"timestamp": "0", "config_hash": "h3"}])
    (tmp_path / "cycles_2026-02-31.jsonl.gz").write_bytes(gzip.compress(b"{}\n"))
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "h1.json").write_text("{}", encoding="utf-8")

    payload = cycle_recorder.collect_recorder_dump_payload(retention=2, recorder_root=tmp_path)

    names = [arc for _src, arc in payload["files"]]
    assert names == [
        f"recorder/cycles_{(today - timedelta(days=1)).isoformat()}.jsonl.gz",
        f"recorder/cycles_{today.isoformat()}.jsonl.gz",
        "recorder/configs/h1.json",
    ]
    assert payload["manifest"] == {
        "from": "a",
        "to": "b",
        "cycle_count": 4,
        "config_hashes": ["h1", "h2"],
    }


def test_recorder_dump_empty_without_segments_or_recent_ones(tmp_path):
    empty = {"files": [], "manifest": None}
    assert cycle_recorder.collect_recorder_dump_payload(recorder_root=tmp_path / "x") == empty
    _segment(tmp_path, date.today() - timedelta(days=9), [{"timestamp": "a"}])
    assert cycle_recorder.collect_recorder_dump_payload(retention=0, recorder_root=tmp_path) == empty


# --- ehal_push_inbox ---------------------------------------------------------------------------


def _row(value, age_s, *, parse_ok=True):
    return {
        "value": value,
        "parse_ok": parse_ok,
        "last_ts": (T0 - timedelta(seconds=age_s)).isoformat(),
    }


@pytest.mark.parametrize(
    ("ehal_id", "row", "link", "silent_zero", "held", "expected"),
    [
        ("sens_grid_energy_import", _row(5.0, 900), True, True, None, (inbox.STATE_READ_ERROR, None)),
        ("sens_grid_energy_import", _row(None, 5), True, True, (1.0, T0), (inbox.STATE_READ_ERROR, None)),
        ("sens_grid_energy_import", None, True, True, (1.0, T0), (inbox.STATE_READ_ERROR, None)),
        ("sens_ess_soc", _row(None, 5, parse_ok=False), True, True, (40.0, T0), (inbox.STATE_LAST_KNOWN, 40.0)),
        ("sens_ess_soc", _row(40.0, 900), True, True, None, (inbox.STATE_READ_ERROR, None)),
        ("sens_ess_soc", _row(0.0, 900), False, True, None, (inbox.STATE_ZERO_HELD_NO_LINK, 0.0)),
        ("sens_ess_soc", _row(40.0, 2), False, True, None, (inbox.STATE_OK, 40.0)),
        ("sens_ess_soc", None, True, True, None, (inbox.STATE_READ_ERROR, None)),
        ("sens_grid_power_active", _row(1.0, 900), True, False, (1.0, T0), (inbox.STATE_LAST_KNOWN, 1.0)),
        ("sens_grid_power_active", None, True, True, None, (inbox.STATE_ZERO_ASSUMED_NEVER, 0.0)),
        ("sens_grid_power_active", None, False, True, None, (inbox.STATE_READ_ERROR, None)),
        ("sens_absent_mode", None, False, True, None, (inbox.STATE_READ_ERROR, None)),
    ],
)
def test_resolve_push_read_table(ehal_id, row, link, silent_zero, held, expected):
    got = inbox.resolve_push_read(
        ehal_id, row, link=link, repeat_s=10.0, now=T0, last_known=held, silent_zero=silent_zero
    )
    assert got == expected


@pytest.mark.parametrize(
    ("ehal_id", "row", "link", "silent_zero", "expected"),
    [
        ("sens_ess_soc", None, True, True, (inbox.STATE_UNKNOWN, None)),
        ("sens_grid_power_active", None, True, False, (inbox.STATE_UNKNOWN, None)),
        ("sens_grid_power_active", None, True, True, (inbox.STATE_ZERO_ASSUMED_NEVER, 0.0)),
        ("sens_absent_mode", None, False, True, (inbox.STATE_UNKNOWN, None)),
        ("sens_ess_soc", _row(None, 5), True, True, (inbox.STATE_UNREADABLE, None)),
        ("sens_ess_soc", _row(0.0, 5), False, True, (inbox.STATE_ZERO_HELD_NO_LINK, 0.0)),
        ("sens_ess_soc", _row(40.0, 900), True, True, (inbox.STATE_READ_ERROR, None)),
        ("sens_absent_mode", _row(1.0, 900), True, True, (inbox.STATE_DIGITAL_HELD, 1.0)),
        ("sens_grid_power_active", _row(1.0, 900), False, True, (inbox.STATE_UNKNOWN, None)),
    ],
)
def test_derive_state_table(ehal_id, row, link, silent_zero, expected):
    got = inbox.derive_state(ehal_id, row, link=link, repeat_s=10.0, now=T0, silent_zero=silent_zero)
    assert got == expected


@pytest.fixture
def fresh_inbox():
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()


def test_record_push_rejects_and_interval_ema(fresh_inbox, monkeypatch):
    assert inbox.record_push("not a valid id!", "1") == "bad_id"
    assert inbox.record_push("ess.house.sens_ess_soc", "   ") == "bad_raw"
    assert inbox.record_push("ess.house.sens_ess_soc", "x" * (inbox.MAX_RAW_LEN + 1)) == "bad_raw"

    assert inbox.record_push("ess.house.sens_ess_soc", "40", "peer", now=T0) == "new"
    assert inbox.record_push("ess.house.sens_ess_soc", "41", now=T0 + timedelta(seconds=10)) == "ok"
    row = inbox.memory_snapshot()["ess.house.sens_ess_soc"]
    assert row["interval_ema_s"] == 10.0
    assert row["count"] == 2
    assert row["peer"] == "?"
    assert inbox.record_push("ess.house.sens_ess_soc", "41", now=T0 + timedelta(seconds=30)) == "ok"
    assert inbox.memory_snapshot()["ess.house.sens_ess_soc"]["interval_ema_s"] == 13.0
    # Outside the EMA window (> 1 h): the smoothed interval stays.
    assert inbox.record_push("ess.house.sens_ess_soc", "42", now=T0 + timedelta(hours=2)) == "ok"
    assert inbox.memory_snapshot()["ess.house.sens_ess_soc"]["interval_ema_s"] == 13.0

    monkeypatch.setattr(inbox, "MAX_IDS", 1)
    assert inbox.record_push("ess.house.sens_ess_power", "1", now=T0) == "full"


# --- pv_snow_state._validate --------------------------------------------------------------------


def _snow_entry(**extra):
    entry = {
        "factor": 0.0,
        "since": "2026-11-28T08:10:00+01:00",
        "until": "2026-12-12T08:10:00+01:00",
        "good_cycles": 0,
        "last_counted_slot": None,
        "frost_day": None,
        "last_temp_slot": None,
        "planned_end": None,
        "planned_end_reason": None,
    }
    entry.update(extra)
    return entry


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ([], "muss ein Objekt sein"),
        ({"planes": {}, "history": None}, "'planes' \\(Objekt\\) und 'history'"),
        ({"planes": {"p": 1}, "history": []}, "Eintrag 'p' muss ein Objekt sein"),
        ({"planes": {"p": _snow_entry(factor=1.5)}, "history": []}, "Faktor von 'p'"),
        ({"planes": {"p": _snow_entry(factor="0")}, "history": []}, "Faktor von 'p'"),
        ({"planes": {"p": _snow_entry(until="2026-12-12T08:10:00")}, "history": []}, "ohne Zeitzone"),
        ({"planes": {"p": _snow_entry(good_cycles=None)}, "history": []}, "'good_cycles' von 'p'"),
        ({"planes": {"p": _snow_entry(planned_end="")}, "history": []}, "ohne 'planned_end'"),
        (
            {"planes": {"p": _snow_entry(frost_day={"date": "x", "frost": 1, "samples": 2})}, "history": []},
            "braucht date, frost, samples",
        ),
        (
            {"planes": {"p": _snow_entry(frost_day={"date": "2026-13-01", "frost": True, "samples": 2})}, "history": []},
            "kein ISO-Datum",
        ),
    ],
)
def test_snow_state_validation_errors(raw, match):
    with pytest.raises(ValueError, match=match):
        pv_snow_state._validate(raw)


def test_snow_state_validation_keeps_entries_and_history():
    frost = {"date": "2026-11-29", "frost": False, "samples": 4}
    raw = {"planes": {"p": _snow_entry(frost_day=frost)}, "history": ({"a": 1},)}
    with pytest.raises(ValueError):
        pv_snow_state._validate(raw)  # history must be a list
    raw["history"] = [{"a": 1}]
    out = pv_snow_state._validate(raw)
    assert out == {"planes": {"p": _snow_entry(frost_day=frost)}, "history": [{"a": 1}]}
    assert out["planes"]["p"] is not raw["planes"]["p"]


# --- savings_ledger_daemon._on_cycle -----------------------------------------------------------


def test_first_slot_without_chain_keeps_prices_until_the_chain_starts(ledger, monkeypatch):  # noqa: F811
    state_path, _ = ledger
    from runtime_store import savings_ledger as sl

    started: list[bool] = []
    real_start = sl.start_chain

    def start_once_allowed(*args, **kwargs):
        if not started:
            started.append(True)
            return None
        return real_start(*args, **kwargs)

    monkeypatch.setattr(sl, "start_chain", start_once_allowed)
    assert _cycle("2026-11-02T10:00:01", _closed("2026-11-02T09:45:00")) is None
    assert not state_path.exists()
    assert hook._pending_without_chain is not None
    assert hook._pending_without_chain["slot_start"] is not None
    assert _cycle("2026-11-02T10:15:01", _closed("2026-11-02T10:00:00")) is None
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert [s["counted"] for s in saved["slots"]] == [True]
