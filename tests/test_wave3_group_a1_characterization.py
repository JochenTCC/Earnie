"""Characterization tests for the wave-3 complexity splits of group A1 (pure refactor).

Each test pins today's output of a branch the existing tests did not cover, so the
splits of the functions in ``docs/dev/complexity-gate-15.md`` (wave 3) keep behaviour.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import pytest

from house_config.import_cap import ImportCap
from optimizer.import_cap_report import (
    CAUSE_BASE_LOAD,
    CAUSE_BATTERY_ENERGY,
    NOT_PLANNED_TRIVIAL,
)
from runtime_store.capacity_peak_store import MonthPeak


class _Ctx:
    def __init__(self, log: list, name: str) -> None:
        self._log = log
        self._name = name

    def __enter__(self) -> "_Ctx":
        self._log.append((f"enter:{self._name}",))
        return self

    def __exit__(self, *exc: Any) -> None:
        self._log.append((f"exit:{self._name}",))


class FakeSt:
    """Records every Streamlit call in order; buttons answer from ``buttons``."""

    def __init__(self, buttons: dict[str, bool] | None = None) -> None:
        self.log: list[tuple] = []
        self.session_state: dict = {}
        self.buttons = dict(buttons or {})

    def _rec(self, name: str, *args: Any, **kwargs: Any) -> None:
        def norm(value: Any) -> Any:
            if isinstance(value, pd.DataFrame):
                return ("df", value.to_dict(orient="records"))
            return value

        self.log.append(
            (name, tuple(norm(a) for a in args), {k: norm(v) for k, v in kwargs.items()})
        )

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> None:
            self._rec(name, *args, **kwargs)

        return call

    def expander(self, label: str, *args: Any, **kwargs: Any) -> _Ctx:
        self._rec("expander", label, *args, **kwargs)
        return _Ctx(self.log, label)

    def columns(self, spec: Any, *args: Any, **kwargs: Any) -> list[_Ctx]:
        self._rec("columns", spec, *args, **kwargs)
        count = spec if isinstance(spec, int) else len(spec)
        return [_Ctx(self.log, f"col{i}") for i in range(count)]

    def button(self, label: str, *args: Any, key: str | None = None, **kwargs: Any) -> bool:
        self._rec("button", label, *args, key=key, **kwargs)
        return bool(self.buttons.get(key or label, False))

    def rerun(self) -> None:
        self._rec("rerun")


# --- ui/capacity_charge_panel.py: _render_cap, _render_report -------------------------


def _peak(kw: float) -> MonthPeak:
    return MonthPeak(
        month="2027-03",
        peak_kw=kw,
        peak_slot="2027-03-10T18:00",
        peak_source="measured",
        first_slot="2027-03-01T00:00",
        last_slot="2027-03-15T12:00",
        slots_logged=100,
        slots_missing=0,
    )


def _cap_panel(**overrides: Any):
    from ui.capacity_charge_panel import CapacityPanel

    base: dict[str, Any] = {
        "month": "2027-03",
        "cap": ImportCap(cap_kw=5.0, margin_kw=0.3),
        "has_grid_area": True,
        "cap_errors": (),
        "cap_notes": (),
        "charge": object(),
        "peak": None,
        "billed_kw": None,
        "gross_eur": None,
        "minimum_gross_eur": None,
        "next_kw_gross_eur": None,
        "planning_limit_kw": 4.7,
        "plan_report": None,
        "measured": (),
    }
    base.update(overrides)
    return CapacityPanel(**base)


@pytest.fixture
def fake_cap_st(monkeypatch) -> FakeSt:
    from ui import capacity_charge_panel as mod

    fake = FakeSt()
    monkeypatch.setattr(mod, "st", fake)
    return fake


@pytest.mark.parametrize(
    "overrides",
    [
        {"mode": "observe", "cap_errors": ("Fehler A",), "cap_notes": ("Notiz",)},
        {"mode": "optimize", "cap_errors": ("Fehler A", "Fehler B"), "has_grid_area": False},
        {"mode": "optimize", "cap_errors": ("Fehler A",), "planning_limit_kw": None},
        {"mode": "optimize", "peak": _peak(6.0)},
        {"mode": "optimize", "peak": _peak(4.0)},
        {"mode": "observe", "observe_peak": _peak(6.0), "peak": _peak(1.0)},
        {"mode": "observe", "observe_peak": None, "peak": _peak(9.0)},
        {"mode": None},
    ],
)
def test_render_cap_calls(fake_cap_st: FakeSt, overrides: dict, snapshot_calls) -> None:
    from ui.capacity_charge_panel import _render_cap

    _render_cap(_cap_panel(**overrides))
    snapshot_calls(fake_cap_st.log)


_PLAN_SLOT = {
    "slot": "2027-03-15T12:15",
    "import_kw": 5.5,
    "limit_kw": 4.7,
    "over_kw": 0.8,
    "cause": CAUSE_BASE_LOAD,
    "causes": [CAUSE_BASE_LOAD, CAUSE_BATTERY_ENERGY],
    "consumers_kw": {"wallbox": 3.2},
}
_MEASURED = {
    "slot": "2027-03-12T18:00",
    "import_kw": 6.0,
    "measured_kw": 6.4,
    "threshold_kw": 5.0,
    "over_kw": 1.0,
    "cause": CAUSE_BATTERY_ENERGY,
}
_INTERVENTION = {
    "slot": "2027-03-12T19:00",
    "measured_kw": 6.5,
    "hypothetical_kw": 5.0,
    "delta_kw": -1.5,
    "executed": {"battery_kw": 0.0, "consumers_kw": {"wallbox": 3.7}},
    "shadow": {"battery_kw": 1.0, "consumers_kw": {"wallbox": 3.2}},
    "cause": None,
}


def _report(mode: str = "optimize", **kw: Any) -> dict:
    report = {"mode": mode, "planned": True, "reason": None, "first_slot": "2027-03-15T12:00", "slots": []}
    report.update(kw)
    return report


@pytest.mark.parametrize(
    "overrides",
    [
        {"mode": "optimize", "plan_report": None},
        {"mode": "observe", "plan_report": _report("optimize")},
        {"mode": "optimize", "plan_report": _report(planned=False, reason=NOT_PLANNED_TRIVIAL)},
        {"mode": "optimize", "plan_report": _report(slots=[_PLAN_SLOT])},
        {"mode": "optimize", "plan_report": _report()},
        {"mode": "observe", "plan_report": _report("observe", slots=[_PLAN_SLOT])},
        {"mode": "optimize", "plan_report": _report(), "measured": (_MEASURED,)},
        {"mode": "observe", "plan_report": _report("observe"), "measured": (_MEASURED,)},
        {
            "mode": "observe",
            "plan_report": _report("observe", slots=[_PLAN_SLOT]),
            "measured": (_MEASURED,),
            "interventions": (_INTERVENTION,),
        },
        {"mode": "observe", "plan_report": None, "interventions": (_INTERVENTION,)},
        {"mode": "optimize", "plan_report": None, "measured": (_MEASURED, _MEASURED)},
    ],
)
def test_render_report_calls(fake_cap_st: FakeSt, overrides: dict, snapshot_calls) -> None:
    from ui.capacity_charge_panel import _render_report

    _render_report(_cap_panel(**overrides))
    snapshot_calls(fake_cap_st.log)


# --- snapshot helper -------------------------------------------------------------------

@pytest.fixture
def snapshot_calls(request):
    """Compare the call log with the recorded expectation in ``_EXPECTED`` (by test id)."""

    def check(log: list) -> None:
        key = request.node.name
        expected = _EXPECTED.get(key)
        if expected is None:
            pytest.fail(f"no expectation for {key!r}: {log!r}")
        assert log == expected

    return check


# --- ui/chart_account_render.py: _add_ledger_labels ------------------------------------


def _times() -> list[datetime]:
    start = datetime(2027, 3, 14, 12, 0)
    return [start + timedelta(hours=k) for k in range(25)]


def _ledger(**kw: Any) -> dict:
    ledger = {
        "closed_days": [
            {"day_start": "2027-03-14T00:00", "day_end": "2027-03-15T00:00",
             "saving_adjusted_eur": 1.25, "incomplete": False},
            {"day_start": "2027-03-15T00:00", "day_end": "2027-03-15T06:00",
             "saving_adjusted_eur": -0.5, "incomplete": True},
            {"day_start": "2027-03-16T00:00", "day_end": "2027-03-17T00:00",
             "saving_adjusted_eur": 2.0, "incomplete": True},
        ],
        "soc_correction_euro": 0.3,
        "open_day_start": "2027-03-15T06:00",
        "open_day_end": "2027-03-16T06:00",
    }
    ledger.update(kw)
    return ledger


def _annotations(fig: go.Figure) -> list[dict]:
    return [a.to_plotly_json() for a in fig.layout.annotations]


@pytest.mark.parametrize(
    ("ledger", "view", "period", "count"),
    [
        (None, (True, True, 3), False, 0),
        ({}, (True, True, 3), False, 0),
        (_ledger(), (True, True, 3), False, 3),
        (_ledger(), (True, False, 3), False, 3),
        (_ledger(), (False, True, 3), False, 2),
        (_ledger(), (True, True, 3), True, 1),
        (_ledger(soc_correction_euro=None), (True, True, 3), False, 2),
        (_ledger(open_day_start=None), (True, True, 3), False, 2),
        (_ledger(open_day_start="2027-03-16T00:00", open_day_end="2027-03-17T00:00"),
         (True, True, 3), False, 2),
        (_ledger(open_day_start="2027-03-10T00:00", open_day_end="2027-03-14T12:00"),
         (True, True, 3), False, 2),
        (_ledger(closed_days=None), (True, True, 3), False, 1),
    ],
)
def test_add_ledger_labels(ledger, view, period, count) -> None:
    from ui.chart_account_render import _add_ledger_labels
    from ui.saving_text import saving_text, soc_correction_text

    has_past, has_future, anchor = view
    fig = go.Figure()
    times = _times()
    ns = SimpleNamespace(has_past=has_past, has_future=has_future, anchor=anchor)
    _add_ledger_labels(fig, ledger, times, ns, period=period)
    notes = _annotations(fig)
    assert len(notes) == count
    if not notes:
        return
    if period:
        assert notes[0]["text"] == "unvollständig"
        assert notes[0]["textangle"] == -90
        assert notes[0]["x"] == datetime(2027, 3, 15, 3, 0)
        return
    days = [n for n in notes if n["y"] == 1.0]
    if ledger.get("closed_days"):
        assert days[0]["text"] == f"Ergebnis: {saving_text(1.25)}"
        assert days[0]["x"] == datetime(2027, 3, 14, 18, 0)
        assert days[1]["text"] == f"Ergebnis: {saving_text(-0.5)} · unvollständig"
    soc = [n for n in notes if n["y"] == 0.93]
    if soc:
        assert soc[0]["text"] == f"SoC: {soc_correction_text(0.3)}"
        assert soc[0]["x"] == times[anchor]
        assert soc[0]["xanchor"] == ("left" if has_future else "right")


# --- ui/chart_context.py: align_hourly_increments_to_display_slots ---------------------


def test_align_increments_skips_rows_without_values_or_slot_and_drops_uncovered_rows() -> None:
    from ui.chart_context import align_hourly_increments_to_display_slots

    tz = timezone.utc
    t0 = datetime(2027, 3, 15, 12, 0, tzinfo=tz)
    q = timedelta(minutes=15)
    chart = SimpleNamespace(slot_datetimes=(t0,), start=t0, end=t0 + 8 * q)
    matrix = [
        {"slot_datetime": t0 + q},  # covers no display start, not inside [t0, t0+15)
        {"slot_datetime": t0},
        {"Uhrzeit": "x"},  # no slot
        {"slot_datetime": t0 - q},  # before the window
        {"slot_datetime": t0 + 2 * q},  # index beyond the values
    ]
    assert align_hourly_increments_to_display_slots([5.0, 2.0, 7.0, 9.0], matrix, chart, (t0,)) == [2.0]
    assert align_hourly_increments_to_display_slots([], matrix, chart, (t0,)) == [0.0]
    assert align_hourly_increments_to_display_slots([1.0], [], chart, ()) == []


def test_align_increments_coarse_display_takes_whole_rows() -> None:
    from ui.chart_context import align_hourly_increments_to_display_slots

    tz = timezone.utc
    t0 = datetime(2027, 3, 15, 12, 0, tzinfo=tz)
    q = timedelta(minutes=15)
    hour = timedelta(hours=1)
    chart = SimpleNamespace(slot_datetimes=(t0, t0 + hour), start=t0, end=t0 + 2 * hour)
    matrix = [{"slot_datetime": t0 + k * q} for k in range(8)]
    out = align_hourly_increments_to_display_slots(
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0], matrix, chart, (t0, t0 + hour)
    )
    assert out == [10.0, 26.0]


# --- ui/chart_flow_traces.py: flow_balance_plotly_trace_specs (slot start) -----------


def test_flow_balance_slot_start_fallbacks(monkeypatch) -> None:
    from ui import chart_flow_traces as mod

    seen: list[Any] = []

    def fake_accumulate(buckets, slot, x_val, time_label, **kw):
        seen.append((slot, x_val, time_label, kw["row"] is None, kw["bar_width_ms"], kw["slot_start"]))

    monkeypatch.setattr(mod, "_accumulate_slot_traces", fake_accumulate)
    monkeypatch.setattr(mod, "_bucket_specs_to_trace_specs", lambda buckets: ["specs", buckets])
    monkeypatch.setattr(mod, "parse_chart_row_slot_datetime", lambda row: None)

    plain = datetime(2027, 3, 15, 12, 0)
    ts = pd.Timestamp("2027-03-15 12:15")
    df = pd.DataFrame({"slot_datetime": [plain, ts, "nope", plain]})
    df["slot_datetime"] = df["slot_datetime"].astype(object)
    axis = SimpleNamespace(bar_width_ms=lambda fraction, index: float(index) * 10.0)
    out = mod.flow_balance_plotly_trace_specs(
        ["s0", "s1", "s2", "s3"], x_values=["x1", "x2"], uhrzeit=["u1", "u2"],
        start=1, end=3, df=df, axis=axis,
    )
    assert out == ["specs", {}]
    assert seen == [
        ("s1", "x1", "u1", False, 10.0, ts.to_pydatetime()),
        ("s2", "x2", "u2", False, 20.0, None),
    ]
    assert isinstance(seen[0][5], datetime)

    seen.clear()
    monkeypatch.setattr(mod, "parse_chart_row_slot_datetime", lambda row: "parsed")
    mod.flow_balance_plotly_trace_specs(
        ["s0", "s1"], x_values=["x0", "x1"], uhrzeit=["u0", "u1"], start=0, end=2, df=df
    )
    assert seen == [
        ("s0", "x0", "u0", False, 0.0, "parsed"),
        ("s1", "x1", "u1", False, 0.0, "parsed"),
    ]

    seen.clear()
    mod.flow_balance_plotly_trace_specs(
        ["s0"], x_values=["x0"], uhrzeit=["u0"], start=0, end=1, df=pd.DataFrame({"a": [1]})
    )
    mod.flow_balance_plotly_trace_specs(["s0"], x_values=["x0"], uhrzeit=["u0"], start=0, end=1)
    assert seen == [("s0", "x0", "u0", False, 0.0, None), ("s0", "x0", "u0", True, 0.0, None)]

    seen.clear()
    monkeypatch.setattr(mod, "parse_chart_row_slot_datetime", lambda row: None)
    mod.flow_balance_plotly_trace_specs(
        ["s0"], x_values=["x0"], uhrzeit=["u0"], start=0, end=1, df=df
    )
    assert seen == [("s0", "x0", "u0", False, 0.0, plain)]


# --- ui/consumption_display/adapters.py -------------------------------------------------


def _pv(pv_id: str) -> dict:
    return {"id": pv_id}


def test_scenario_settings_for_pv() -> None:
    from ui.consumption_display.adapters import _scenario_settings_for_pv as find

    a = {"_planning_pv_systems": [_pv("p1"), "junk", {"id": " p2 "}]}
    b = {"_planning_pv_systems": [_pv("p2"), _pv("p3")]}
    scenarios = {"bad": "x", "nolist": {"_planning_pv_systems": "x"}, "a": a, "b": b}
    assert find(scenarios, "p2", prefer_scenario_id=None) is a
    assert find(scenarios, "p2", prefer_scenario_id="b") is b
    assert find(scenarios, "p3", prefer_scenario_id="a") is b
    assert find(scenarios, "p1", prefer_scenario_id="bad") is a
    assert find(scenarios, "p1", prefer_scenario_id="missing") is a
    assert find(scenarios, "p1", prefer_scenario_id="nolist") is a
    assert find(scenarios, "p9", prefer_scenario_id="a") is None
    assert find({}, "p1", prefer_scenario_id="") is None


def test_resolve_pv_profile_csv_path() -> None:
    from ui.consumption_display.adapters import _resolve_pv_profile_csv_path as resolve

    scen = {
        "x": "junk",
        "y": {"_house_profile": "junk"},
        "z": {"_house_profile": {"pv_profile_csv": "  "}},
        "w": {"_house_profile": {"pv_profile_csv": " w.csv "}},
        "v": {"_house_profile": {"pv_profile_csv": "v.csv"}},
    }
    assert resolve({"pv_profile_csv": " own.csv "}, scen) == "own.csv"
    assert resolve({"pv_profile_csv": None}, scen) == "w.csv"
    assert resolve("junk", scen) == "w.csv"  # type: ignore[arg-type]
    assert resolve(None, None) == ""
    assert resolve(None, {}) == ""
    assert resolve({}, {"z": scen["z"]}) == ""


class _FakeClimate:
    calls: list = []
    missing: set = set()

    def __init__(self, scenario: dict) -> None:
        self.scenario = scenario

    @classmethod
    def from_scenario(cls, scenario: dict) -> "_FakeClimate":
        cls.calls.append(scenario)
        return cls(scenario)

    def pv_kw_by_system_for_slots(self, slots):
        pv = self.scenario["_planning_pv_systems"][0]
        if pv["id"] in self.missing:
            return {}
        return {pv["id"]: [float(pv.get("kw", 1.0)) * (k + 1) for k in range(len(slots))]}


def _bundle(timestamps: list[str]):
    from ui.consumption_display.types import ConsumptionSeriesBundle

    return ConsumptionSeriesBundle(timestamps=timestamps, consumer_series={}, baseload=[])


def test_with_modeled_pv_from_all_scenarios(monkeypatch) -> None:
    import data.modeled_climate as mc
    from ui.consumption_display import adapters

    monkeypatch.setattr(mc, "ModeledClimateContext", _FakeClimate)
    _FakeClimate.calls = []
    _FakeClimate.missing = set()
    p1 = {"id": "p1", "label": "Süd", "kw": 1.0}
    p2 = {"id": "p2", "kw": 2.0}
    s1 = {"_planning_pv_systems": [p1], "x": 1}
    s2 = {"_planning_pv_systems": [p1, p2], "x": 2}
    scenarios = {"s1": s1, "s2": s2}
    stamps = ["2027-03-15 12:00:00", "2027-03-15 13:00:00"]
    bundle = _bundle(stamps)

    assert adapters.with_modeled_pv_from_all_scenarios(bundle, None) is bundle
    assert adapters.with_modeled_pv_from_all_scenarios(_bundle([]), scenarios).timestamps == []
    assert adapters.with_modeled_pv_from_all_scenarios(bundle, {"e": {}}) is bundle

    out = adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios, live_scenario_id="s2")
    assert out.pv_by_system == {"p1": [1.0, 2.0], "p2": [2.0, 4.0]}
    assert out.pv_system_labels == {"p1": "Süd", "p2": "p2"}
    assert sorted(out.pv_by_config.values()) == [[1.0, 2.0], [3.0, 6.0]]
    assert sorted(out.pv_config_labels.values()) == sorted(
        [adapters.joined_pv_config_label(frozenset({"p1"}), out.pv_system_labels),
         adapters.joined_pv_config_label(frozenset({"p1", "p2"}), out.pv_system_labels)]
    )
    assert [c["x"] for c in _FakeClimate.calls] == [2, 2]
    snapshot = (dict(out.pv_by_config), dict(out.pv_config_labels))
    again = adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios, live_scenario_id="s2")
    assert (dict(again.pv_by_config), dict(again.pv_config_labels)) == snapshot
    assert list(again.pv_by_config) == list(out.pv_by_config)

    _FakeClimate.calls = []
    adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios)
    assert [c["x"] for c in _FakeClimate.calls] == [1, 2]

    _FakeClimate.missing = {"p2"}
    with pytest.raises(ValueError, match="PV-Feld 'p2': keine modellierte PV-Leistung berechnet."):
        adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios)
    _FakeClimate.missing = set()

    monkeypatch.setattr(adapters, "collect_unique_planning_pv", lambda s: [{"id": " "}, {"id": "p1"}])
    monkeypatch.setattr(adapters, "_scenario_settings_for_pv", lambda *a, **k: None)
    with pytest.raises(ValueError, match="PV-Feld 'p1': in keinem Szenario aufgelöst."):
        adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios)

    monkeypatch.setattr(adapters, "collect_unique_planning_pv", lambda s: [{"id": ""}])
    assert adapters.with_modeled_pv_from_all_scenarios(bundle, scenarios) is bundle

    monkeypatch.undo()
    monkeypatch.setattr(mc, "ModeledClimateContext", _FakeClimate)
    monkeypatch.setattr(adapters, "collect_unique_pv_configs", lambda s: [("p9",), ("p1",)])
    out = adapters.with_modeled_pv_from_all_scenarios(bundle, {"s1": s1})
    assert list(out.pv_by_config.values()) == [[1.0, 2.0]]


# --- ui/consumption_display/heat_content_history.py -----------------------------------


def test_measured_heat_content_for_timestamps(monkeypatch) -> None:
    from ui.consumption_display import heat_content_history as mod

    windows: list = []
    h12 = datetime(2027, 3, 15, 12, 0)

    def fake_load(start, end):
        windows.append((start, end))
        return {h12: {"a": {"q_meas": 4.5, "q_sim": 1.0}, "b": {"q_sim": 2.0}}}

    monkeypatch.setattr(mod, "_load_entries_by_hour", fake_load)
    f = mod.measured_heat_content_for_timestamps
    assert f([], series_keys=["a"]) == {"a": []}
    assert f(["2027-03-15 12:00:00"], series_keys=None) == {}
    assert f(["2027-03-15 12:00:00"], series_keys=[]) == {}
    assert f(["kaputt", "auch"], series_keys=["a"]) == {"a": [None, None]}
    assert windows == []
    out = f(
        ["2027-03-15 12:30:00", "kaputt", "2027-03-15 13:00:00"], series_keys=["a", "b", "c"]
    )
    assert out == {"a": [4.5, None, None], "b": [None, None, None], "c": [None, None, None]}
    assert windows == [(h12, datetime(2027, 3, 15, 13, 59, 59, 999999))]


# --- ui/ehal_write_test.py: _execute_pending -------------------------------------------


@pytest.fixture
def ewt(monkeypatch):
    from ui import ehal_write_test as mod

    state: dict = {}
    monkeypatch.setattr(mod.st, "session_state", state)
    monkeypatch.setattr(mod, "default_ev_nominal_a", lambda: 16.0)
    monkeypatch.setattr(mod.config, "get_battery_params", lambda: {"max_power_kw": None})
    return mod, state


def test_execute_pending_manual_ok_and_error(ewt, monkeypatch) -> None:
    import integrations.ehal_write as ew

    mod, state = ewt
    calls: list = []

    def fake_write(values, **kw):
        calls.append((values, kw))
        return None, {"a": 1, "b": "x"}

    monkeypatch.setattr(mod, "write_probes", fake_write)
    monkeypatch.setattr(ew, "published_fetched_at", lambda: "12:00:01")
    mod._queue_action("manual", values={"a": 1}, force=True, wait_s=2.0)
    mod._execute_pending()
    assert calls == [({"a": 1}, {"force_ess_active": True, "max_power_kw": 0.0, "ev_nominal_a": 16.0})]
    assert state[mod._SESSION_RESULT] == {
        "kind": "manual_ok",
        "values": {"a": 1, "b": "x"},
        "message": "Schreiben OK (published): a=1, b='x'; Miniserver fetched at 12:00:01",
    }
    monkeypatch.setattr(ew, "published_fetched_at", lambda: None)
    mod._execute_pending()
    assert state[mod._SESSION_RESULT]["message"] == "Schreiben OK (published): a=1, b='x'"

    monkeypatch.setattr(mod, "write_probes", lambda values, **kw: ({"message": "kaputt"}, {"a": 0}))
    mod._execute_pending()
    assert state[mod._SESSION_RESULT] == {"kind": "manual_err", "values": {"a": 0}, "message": "kaputt"}
    monkeypatch.setattr(mod, "write_probes", lambda values, **kw: ({"code": 3}, {}))
    mod._execute_pending()
    assert state[mod._SESSION_RESULT] == {"kind": "manual_err", "values": {}, "message": "{'code': 3}"}


def test_execute_pending_roundtrip_and_errors(ewt, monkeypatch) -> None:
    from integrations.ehal_write_test import RoundtripStatus

    mod, state = ewt
    seen: list = []

    def fake_roundtrip(values, **kw):
        seen.append((values, kw))
        return SimpleNamespace(
            status=RoundtripStatus.PASS, written={"w": 1}, echoes={"w": 1}, message="ok"
        )

    monkeypatch.setattr(mod, "roundtrip_batch", fake_roundtrip)
    state[mod._SESSION_PENDING] = {"action": "roundtrip", "values": "nodict", "force": 0}
    mod._execute_pending()
    assert seen == [({}, {
        "force_ess_active": False, "wait_s": float(mod.DEFAULT_ROUNDTRIP_WAIT_S), "restore": True,
        "max_power_kw": 0.0, "ev_nominal_a": 16.0,
    })]
    assert state[mod._SESSION_RESULT] == {
        "kind": f"roundtrip_{RoundtripStatus.PASS.value}", "values": {"w": 1},
        "echoes": {"w": 1}, "message": "ok",
    }

    state.pop(mod._SESSION_RESULT)
    state[mod._SESSION_PENDING] = {"action": "other"}
    mod._execute_pending()
    assert mod._SESSION_RESULT not in state
    state.pop(mod._SESSION_PENDING)
    mod._execute_pending()
    assert mod._SESSION_RESULT not in state

    for exc, kind in (
        (mod.WriteTestSilentError("still"), "silent"),
        (mod.WriteTestClampError("clamp"), "clamp"),
        (OSError("os"), "error"),
        (TypeError("type"), "error"),
    ):
        def boom(values, _exc=exc, **kw):
            raise _exc

        monkeypatch.setattr(mod, "roundtrip_batch", boom)
        mod._queue_action("roundtrip", values={}, force=False, wait_s=1.0)
        mod._execute_pending()
        assert state[mod._SESSION_RESULT] == {"kind": kind, "message": str(exc)}
    monkeypatch.setattr(mod, "write_probes", lambda *a, **k: (_ for _ in ()).throw(KeyError("k")))
    mod._queue_action("manual", values={}, force=False, wait_s=1.0)
    with pytest.raises(KeyError):
        mod._execute_pending()


# --- ui/house_config_io.py: _scenario_ids_using_house_profile ---------------------------


def test_scenario_ids_using_house_profile(monkeypatch) -> None:
    from ui import house_config_io as mod

    doc = {
        "scenarios": [
            "junk",
            {"id": "live", "settings": {"house_profile_id": " h1 "}},
            {"id": "", "settings": {"house_profile_id": "h1"}},
            {"id": "other", "settings": {"house_profile_id": "h2"}},
            {"id": "nos", "settings": "junk"},
            {"id": "b", "settings": {"house_profile_id": "h1"}},
        ]
    }
    monkeypatch.setattr(mod, "load_backtesting_scenarios_raw", lambda: doc)
    monkeypatch.setattr(mod.config, "get_live_scenario_id", lambda: " live ")
    assert mod._scenario_ids_using_house_profile(" h1") == (["live", "?", "b"], True)
    assert mod._scenario_ids_using_house_profile("h2") == (["other"], False)
    assert mod._scenario_ids_using_house_profile("") == (["nos"], False)
    monkeypatch.setattr(mod.config, "get_live_scenario_id", lambda: None)
    assert mod._scenario_ids_using_house_profile("h1") == (["live", "?", "b"], False)
    monkeypatch.setattr(mod.config, "get_live_scenario_id", lambda: "?")
    assert mod._scenario_ids_using_house_profile("h1") == (["live", "?", "b"], True)
    monkeypatch.setattr(mod, "load_backtesting_scenarios_raw", lambda: {"scenarios": None})
    assert mod._scenario_ids_using_house_profile("h1") == ([], False)


# --- ui/backtesting_run.py: _warn_if_house_profile_imports_short_for_se ----------------


@pytest.fixture
def warn_env(monkeypatch):
    import house_config.consumption_csv as cc
    import ui.backtesting  # noqa: F401  (loads ui.backtesting_run without the import cycle)
    from ui import backtesting_run as mod
    from ui import house_config_io

    fake = FakeSt()
    monkeypatch.setattr(mod, "st", fake)
    env: dict[str, Any] = {
        "scenarios": ({}, None),
        "live": "live",
        "profiles": {},
        "adequate": {},
        "rows": {},
        "span": 9000,
        "loaded": [],
    }
    monkeypatch.setattr(mod, "try_get_backtesting_scenarios", lambda: env["scenarios"])
    monkeypatch.setattr(mod.config, "get_live_scenario_id", lambda: env["live"])
    monkeypatch.setattr(house_config_io, "load_house_profiles", lambda: {"profiles": env["profiles"]})
    monkeypatch.setattr(cc, "profile_csv_adequate_for_se", lambda p: env["adequate"].get(p, True))

    def load(path):
        env["loaded"].append(path)
        value = env["rows"].get(path, [path])
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(cc, "load_hourly_profile_csv", load)

    def span(v_rows, p_rows):
        env["span_args"] = (v_rows, p_rows)
        return env["span"]

    monkeypatch.setattr(cc, "shared_import_span_hours", span)
    return mod, fake, env


_SHORT_PV = (
    "Hausprofil-PV-Import ist kürzer als 12 Monate — Szenario-Explorer "
    "nutzt synthetisches PV (Open-Meteo), CSV nur zur visuellen Kontrolle."
)
_SHORT_CSV = (
    "Hausprofil-CSV-Import kürzer als 12 Monate — nur visuelle Kontrolle; "
    "Szenario-Explorer rechnet mit synthetischen Werten."
)


def test_warn_short_imports_live_not_a_dict_raises_today(warn_env) -> None:
    mod, fake, env = warn_env
    env["scenarios"] = ({"a": "junk"}, None)
    env["live"] = "a"
    with pytest.raises(AttributeError):
        mod._warn_if_house_profile_imports_short_for_se()
    assert fake.log == []


def test_warn_short_imports_no_scenarios(warn_env) -> None:
    mod, fake, env = warn_env
    env["scenarios"] = ({"live": {}}, "boom")
    mod._warn_if_house_profile_imports_short_for_se()
    env["scenarios"] = ({}, None)
    mod._warn_if_house_profile_imports_short_for_se()
    assert fake.log == []


@pytest.mark.parametrize(
    ("scenarios", "live", "profiles", "adequate", "rows", "span", "expected", "loaded"),
    [
        # inline profile of the Live scenario, both paths, long enough
        ({"live": {"_house_profile": {"total_profile_csv": " v.csv ", "pv_profile_csv": "p.csv"}}},
         "live", {}, {}, {}, 8760, [], ["v.csv", "p.csv"]),
        # short shared span
        ({"live": {"_house_profile": {"total_profile_csv": "v.csv"}}},
         "live", {}, {}, {}, 8759, [("caption", (_SHORT_CSV,), {})], ["v.csv"]),
        # PV path too short for SE
        ({"live": {"_house_profile": {"total_profile_csv": "v.csv", "pv_profile_csv": "p.csv"}}},
         "live", {}, {"p.csv": False}, {}, 9000, [("caption", (_SHORT_PV,), {})], []),
        # only a PV path, adequate -> nothing
        ({"live": {"_house_profile": {"pv_profile_csv": "p.csv"}}},
         "live", {}, {}, {}, 9000, [], []),
        # no paths
        ({"live": {"_house_profile": {"total_profile_csv": " "}}},
         "live", {}, {}, {}, 9000, [], []),
        # profile looked up by id (live id missing -> first scenario)
        ({"a": {"house_profile_id": " h1 "}}, "nope",
         {"h1": {"total_profile_csv": "v.csv"}}, {}, {}, 100, [("caption", (_SHORT_CSV,), {})], ["v.csv"]),
        # id unknown -> empty dict -> no paths
        ({"a": {"house_profile_id": "hx"}}, "a", {"h1": {"total_profile_csv": "v.csv"}}, {}, {}, 1, [], []),
        # no id -> {}
        ({"a": {"house_profile_id": None}}, "a", {"": {"total_profile_csv": "v.csv"}}, {}, {}, 1, [], []),
        # profile entry is not a dict
        ({"a": {"house_profile_id": "h1"}}, "a", {"h1": "junk"}, {}, {}, 1, [], []),
        # live is falsy -> profile looked up with an empty id
        ({"a": {}}, "a", {"": {"total_profile_csv": "v.csv"}}, {}, {}, 1, [], []),
        # unreadable CSV
        ({"live": {"_house_profile": {"total_profile_csv": "v.csv", "pv_profile_csv": "p.csv"}}},
         "live", {}, {}, {"p.csv": ValueError("bad")}, 1,
         [("warning", ("Hausprofil-CSV-Import nicht lesbar: bad",), {})], ["v.csv", "p.csv"]),
        ({"live": {"_house_profile": {"total_profile_csv": "v.csv"}}},
         "live", {}, {}, {"v.csv": OSError("gone")}, 1,
         [("warning", ("Hausprofil-CSV-Import nicht lesbar: gone",), {})], ["v.csv"]),
    ],
)
def test_warn_short_imports(warn_env, scenarios, live, profiles, adequate, rows, span, expected, loaded) -> None:
    mod, fake, env = warn_env
    env.update(scenarios=(scenarios, None), live=live, profiles=profiles, adequate=adequate,
               rows=rows, span=span)
    mod._warn_if_house_profile_imports_short_for_se()
    assert fake.log == expected
    assert env["loaded"] == loaded
    if expected == [] and loaded:
        assert env["span_args"] == (["v.csv"], ["p.csv"] if "p.csv" in loaded else None)


# --- expectations for the Streamlit call logs (recorded on the unchanged code) --------

_EXPECTED: dict[str, list] = {'test_render_cap_calls[overrides0]': [('info',
                                        ('Beobachtungsmodus: Earnie plant und steuert ohne die '
                                         'Bezugsgrenze und zeigt hier, wo und wie er eingegriffen '
                                         'hätte. Umstellen im Szenario-Editor beim Live-Szenario '
                                         '(„Im Live-Betrieb“: Danach planen).',),
                                        {}),
                                       ('warning',
                                        ('Fehler A Der Vergleichsplan rechnet mit der Grenze wie '
                                         'eingegeben.',),
                                        {}),
                                       ('info', ('Notiz',), {}),
                                       ('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: der '
                                         'Vergleichsplan rechnet bis 4,70 kW.',),
                                        {})],
 'test_render_cap_calls[overrides1]': [('error', ('Fehler A',), {}),
                                       ('error', ('Fehler B',), {}),
                                       ('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: geplant '
                                         'wird bis 4,70 kW.',),
                                        {})],
 'test_render_cap_calls[overrides2]': [('warning',
                                        ('Fehler A Earnie plant mit der Grenze wie eingegeben.',),
                                        {}),
                                       ('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW.',),
                                        {})],
 'test_render_cap_calls[overrides3]': [('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: geplant '
                                         'wird bis 4,70 kW. Die Monatsspitze liegt schon über der '
                                         'Grenze; bis zu ihr plant Earnie frei, sie ist ohnehin '
                                         'bezahlt.',),
                                        {})],
 'test_render_cap_calls[overrides4]': [('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: geplant '
                                         'wird bis 4,70 kW.',),
                                        {})],
 'test_render_cap_calls[overrides5]': [('info',
                                        ('Beobachtungsmodus: Earnie plant und steuert ohne die '
                                         'Bezugsgrenze und zeigt hier, wo und wie er eingegriffen '
                                         'hätte. Umstellen im Szenario-Editor beim Live-Szenario '
                                         '(„Im Live-Betrieb“: Danach planen).',),
                                        {}),
                                       ('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: der '
                                         'Vergleichsplan rechnet bis 4,70 kW. Die geschätzte '
                                         'Monatsspitze liegt schon über der Grenze; bis zu ihr '
                                         'hätte Earnie frei geplant.',),
                                        {})],
 'test_render_cap_calls[overrides6]': [('info',
                                        ('Beobachtungsmodus: Earnie plant und steuert ohne die '
                                         'Bezugsgrenze und zeigt hier, wo und wie er eingegriffen '
                                         'hätte. Umstellen im Szenario-Editor beim Live-Szenario '
                                         '(„Im Live-Betrieb“: Danach planen).',),
                                        {}),
                                       ('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: der '
                                         'Vergleichsplan rechnet bis 4,70 kW.',),
                                        {})],
 'test_render_cap_calls[overrides7]': [('caption',
                                        ('Bezugsgrenze 5,00 kW, Sicherheitsmarge 0,30 kW: geplant '
                                         'wird bis 4,70 kW.',),
                                        {})],
 'test_render_report_calls[overrides0]': [('caption',
                                           ('Noch kein Bericht des Optimierer-Dienstes zur '
                                            'Bezugsgrenze.',),
                                           {})],
 'test_render_report_calls[overrides1]': [('caption',
                                           ('Noch kein Bericht des Optimierer-Dienstes zur '
                                            'Bezugsgrenze.',),
                                           {})],
 'test_render_report_calls[overrides2]': [('info',
                                           ('Der letzte Zyklus hat die Bezugsgrenze nicht '
                                            'eingeplant: Fenster ohne Optimierung (keine Batterie '
                                            'und keine flexiblen Verbraucher).',),
                                           {})],
 'test_render_report_calls[overrides3]': [('warning',
                                           ('Der Plan hält die Bezugsgrenze in 1 Viertelstunde(n) '
                                            'nicht. Erste: 15.03. 12:15, 0,80 kW über 4,70 kW. '
                                            'Hauptursache: Grundlast über der Grenze, auch mit '
                                            'voller Batterieleistung.',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown', ('**Der Plan ab 15.03. 12:00**',), {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '15.03. 12:15',
                                               'Bezug geplant (kW)': 5.5,
                                               'Grenze (kW)': 4.7,
                                               'Darüber (kW)': 0.8,
                                               'Ursachen': 'Grundlast über der Grenze, auch mit '
                                                           'voller Batterieleistung, Batterie leer '
                                                           'oder Reserve',
                                               'Verbraucher mit Ziel': 'wallbox 3,20 kW'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides4]': [('caption',
                                           ('Der Plan ab 15.03. 12:00 hält die Bezugsgrenze.',),
                                           {})],
 'test_render_report_calls[overrides5]': [('warning',
                                           ('Der Vergleichsplan mit Grenze hält die Bezugsgrenze '
                                            'in 1 Viertelstunde(n) nicht. Erste: 15.03. 12:15, '
                                            '0,80 kW über 4,70 kW. Hauptursache: Grundlast über '
                                            'der Grenze, auch mit voller Batterieleistung.',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown',
                                           ('**Der Vergleichsplan mit Grenze ab 15.03. 12:00**',),
                                           {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '15.03. 12:15',
                                               'Bezug geplant (kW)': 5.5,
                                               'Grenze (kW)': 4.7,
                                               'Darüber (kW)': 0.8,
                                               'Ursachen': 'Grundlast über der Grenze, auch mit '
                                                           'voller Batterieleistung, Batterie leer '
                                                           'oder Reserve',
                                               'Verbraucher mit Ziel': 'wallbox 3,20 kW'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides6]': [('caption',
                                           ('Der Plan ab 15.03. 12:00 hält die Bezugsgrenze.',),
                                           {}),
                                          ('caption',
                                           ('Gemessen über der Grenze in 03/2027: 1 '
                                            'Viertelstunde(n), zuletzt 12.03. 18:00 (Batterie leer '
                                            'oder Reserve).',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown', ('**Gemessen**',), {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '12.03. 18:00',
                                               'Bezug gemessen (kW)': 6.0,
                                               'Schwelle (kW)': 5.0,
                                               'Darüber (kW)': 1.0,
                                               'Ursache': 'Batterie leer oder Reserve'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides7]': [('caption',
                                           ('Der Vergleichsplan mit Grenze ab 15.03. 12:00 hält '
                                            'die Bezugsgrenze.',),
                                           {}),
                                          ('caption',
                                           ('Mit Earnie geschätzt über der Grenze in 03/2027: 1 '
                                            'Viertelstunde(n), zuletzt 12.03. 18:00 (Batterie leer '
                                            'oder Reserve).',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown',
                                           ('**Mit Earnie geschätzt über der Grenze**',),
                                           {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '12.03. 18:00',
                                               'Bezug gemessen (kW)': 6.4,
                                               'Mit Earnie geschätzt (kW)': 6.0,
                                               'Schwelle (kW)': 5.0,
                                               'Darüber (kW)': 1.0,
                                               'Ursache': 'Batterie leer oder Reserve'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides8]': [('warning',
                                           ('Der Vergleichsplan mit Grenze hält die Bezugsgrenze '
                                            'in 1 Viertelstunde(n) nicht. Erste: 15.03. 12:15, '
                                            '0,80 kW über 4,70 kW. Hauptursache: Grundlast über '
                                            'der Grenze, auch mit voller Batterieleistung.',),
                                           {}),
                                          ('caption',
                                           ('Eingegriffen hätte Earnie in 03/2027 in 1 '
                                            'Viertelstunde(n), zuletzt 12.03. 19:00.',),
                                           {}),
                                          ('caption',
                                           ('Mit Earnie geschätzt über der Grenze in 03/2027: 1 '
                                            'Viertelstunde(n), zuletzt 12.03. 18:00 (Batterie leer '
                                            'oder Reserve).',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown', ('**Wo Earnie eingegriffen hätte**',), {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '12.03. 19:00',
                                               'Bezug gemessen (kW)': 6.5,
                                               'Mit Earnie geschätzt (kW)': 5.0,
                                               'Änderung (kW)': -1.5,
                                               'Batterie ohne → mit Grenze (kW)': '0,00 → 1,00',
                                               'Verbraucher': 'wallbox 3,70 → 3,20 kW',
                                               'Ursache, falls über der Grenze': ''}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('markdown',
                                           ('**Der Vergleichsplan mit Grenze ab 15.03. 12:00**',),
                                           {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '15.03. 12:15',
                                               'Bezug geplant (kW)': 5.5,
                                               'Grenze (kW)': 4.7,
                                               'Darüber (kW)': 0.8,
                                               'Ursachen': 'Grundlast über der Grenze, auch mit '
                                                           'voller Batterieleistung, Batterie leer '
                                                           'oder Reserve',
                                               'Verbraucher mit Ziel': 'wallbox 3,20 kW'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('markdown',
                                           ('**Mit Earnie geschätzt über der Grenze**',),
                                           {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '12.03. 18:00',
                                               'Bezug gemessen (kW)': 6.4,
                                               'Mit Earnie geschätzt (kW)': 6.0,
                                               'Schwelle (kW)': 5.0,
                                               'Darüber (kW)': 1.0,
                                               'Ursache': 'Batterie leer oder Reserve'}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides9]': [('caption',
                                           ('Noch kein Bericht des Optimierer-Dienstes zur '
                                            'Bezugsgrenze.',),
                                           {}),
                                          ('caption',
                                           ('Eingegriffen hätte Earnie in 03/2027 in 1 '
                                            'Viertelstunde(n), zuletzt 12.03. 19:00.',),
                                           {}),
                                          ('expander', ('Details zur Bezugsgrenze',), {}),
                                          ('enter:Details zur Bezugsgrenze',),
                                          ('markdown', ('**Wo Earnie eingegriffen hätte**',), {}),
                                          ('dataframe',
                                           (('df',
                                             [{'Viertelstunde': '12.03. 19:00',
                                               'Bezug gemessen (kW)': 6.5,
                                               'Mit Earnie geschätzt (kW)': 5.0,
                                               'Änderung (kW)': -1.5,
                                               'Batterie ohne → mit Grenze (kW)': '0,00 → 1,00',
                                               'Verbraucher': 'wallbox 3,70 → 3,20 kW',
                                               'Ursache, falls über der Grenze': ''}]),),
                                           {'hide_index': True, 'width': 'stretch'}),
                                          ('exit:Details zur Bezugsgrenze',)],
 'test_render_report_calls[overrides10]': [('caption',
                                            ('Noch kein Bericht des Optimierer-Dienstes zur '
                                             'Bezugsgrenze.',),
                                            {}),
                                           ('caption',
                                            ('Gemessen über der Grenze in 03/2027: 2 '
                                             'Viertelstunde(n), zuletzt 12.03. 18:00 (Batterie '
                                             'leer oder Reserve).',),
                                            {}),
                                           ('expander', ('Details zur Bezugsgrenze',), {}),
                                           ('enter:Details zur Bezugsgrenze',),
                                           ('markdown', ('**Gemessen**',), {}),
                                           ('dataframe',
                                            (('df',
                                              [{'Viertelstunde': '12.03. 18:00',
                                                'Bezug gemessen (kW)': 6.0,
                                                'Schwelle (kW)': 5.0,
                                                'Darüber (kW)': 1.0,
                                                'Ursache': 'Batterie leer oder Reserve'},
                                               {'Viertelstunde': '12.03. 18:00',
                                                'Bezug gemessen (kW)': 6.0,
                                                'Schwelle (kW)': 5.0,
                                                'Darüber (kW)': 1.0,
                                                'Ursache': 'Batterie leer oder Reserve'}]),),
                                            {'hide_index': True, 'width': 'stretch'}),
                                           ('exit:Details zur Bezugsgrenze',)]}
