"""Regression: absent mode must not drop consumers from the live measurement.

Absent mode takes opted-in consumers out of the live optimization. The same filtered list was
used to measure the flexible loads for ``cons_data``, so the skipped consumers (SwimSpa, EV)
were booked as 0 kW and their real load ended up in ``baseload_kw``. The base load profile then
planned it again on the same weekday and hour.
"""
from __future__ import annotations

import pytest

import main as main_module
from integrations import ehal_live
from integrations.loxone_live_power import LiveFlexPowerResult
from optimizer import absent_mode
from optimizer.run_trigger import TRIGGER_QUARTER_HOUR
from tests.main_run_harness import patch_main_run

_CONSUMERS = [
    {"id": "waermepumpe", "nominal_power_kw": 1.0},
    {"id": "pool_swimspa", "nominal_power_kw": 2.8},
    {"id": "e_auto", "type": "ev", "nominal_power_kw": 11.0},
]
_METERED_KW = {"waermepumpe": 0.48, "pool_swimspa": 2.8, "e_auto": 1.49}


@pytest.fixture
def absent_cycle(monkeypatch):
    """One silent ``main.main()`` cycle in absent mode; the pool and the EV are skipped."""
    patch_main_run(monkeypatch, silent=True)
    seen: dict = {"planned": [], "recorded": []}
    monkeypatch.setattr(
        absent_mode,
        "resolve_absent_status",
        lambda profile=None, **_kw: {"effective": True, "source": "Smarthome"},
    )
    monkeypatch.setattr(
        absent_mode, "apply_absent_mode_to_live_flex", lambda consumers, *_a, **_kw: consumers[:1]
    )
    monkeypatch.setattr(ehal_live, "read_live_power_kw", lambda: {"house": 5.0, "pv": 0.0, "grid": 5.0, "battery": 0.0})
    solve = main_module.optimizer.milp_optimizer

    def milp(*args, **kwargs):
        seen["planned"].append([c["id"] for c in kwargs["consumers"]])
        return solve(*args, **kwargs)

    monkeypatch.setattr(main_module.optimizer, "milp_optimizer", milp)
    monkeypatch.setattr(
        main_module.cons_data_store,
        "record_and_maybe_flush",
        lambda **kw: seen["recorded"].append(kw["flex_kw"]) or 0,
    )
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)

    def run() -> dict:
        main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)
        return seen

    return run


def test_loxone_measures_the_skipped_consumers(absent_cycle, monkeypatch):
    def resolve(fallbacks=None, consumers=None, **_kw):
        kw = {c["id"]: _METERED_KW[c["id"]] for c in consumers}
        return LiveFlexPowerResult(kw=kw, chart_kw=dict(kw), measured_ids=frozenset(kw))

    monkeypatch.setattr(ehal_live, "consumers_with_live_nominal_power", lambda: list(_CONSUMERS))
    monkeypatch.setattr(ehal_live, "resolve_flexible_consumers_live_power", resolve)
    seen = absent_cycle()
    assert seen["planned"] == [["waermepumpe"]], "still out of the plan"
    assert seen["recorded"] == [_METERED_KW]


def test_home_assistant_measures_the_skipped_consumers(absent_cycle, monkeypatch):
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
    monkeypatch.setattr(main_module.config, "get_flexible_consumers", lambda **_kw: list(_CONSUMERS))
    monkeypatch.setattr(
        ehal_live,
        "fetch_network_flex_live_kw",
        lambda consumers: {c["id"]: _METERED_KW[c["id"]] for c in consumers},
    )
    seen = absent_cycle()
    assert seen["planned"] == [["waermepumpe"]]
    assert seen["recorded"] == [_METERED_KW]
