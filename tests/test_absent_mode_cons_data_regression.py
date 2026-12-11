"""Regression: absent mode must not drop consumers from the live measurement.

Absent mode takes opted-in consumers out of the live optimization. The same
filtered list was used to measure the flexible loads for ``cons_data``, so the
skipped consumers (SwimSpa, EV, appliances) were booked as 0 kW and their real
load ended up in ``baseload_kw``. The baseload profile then planned those loads
as unnamed Grundlast on the same weekday/hour (prod 2026-12-04..06).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from integrations.loxone_live_power import LiveFlexPowerResult
from live_cycle import inputs as live_inputs
from live_cycle import writes as live_writes

_HEAT_PUMP = {"id": "waermepumpe", "nominal_power_kw": 1.0}
_SWIMSPA = {"id": "pool_swimspa", "nominal_power_kw": 2.8}
_EV = {"id": "e_auto", "nominal_power_kw": 11.0}

_HOUSE_PROFILE = {
    "absent_mode": True,
    "consumers": [
        {"id": "waermepumpe", "type": "thermal_annual", "absent_mode_enabled": True},
        {"id": "pool_swimspa", "type": "thermal_rc", "absent_mode_enabled": True},
        {"id": "e_auto", "type": "ev", "absent_mode_enabled": True},
    ],
}

_METERED_KW = {"waermepumpe": 0.48, "pool_swimspa": 2.8, "e_auto": 1.49}


@pytest.fixture
def absent_consumer_setup(monkeypatch):
    """``resolve_consumers`` with absent mode effective and three metered consumers."""
    import optimizer.absent_mode as absent_mode

    monkeypatch.setattr(live_inputs.ev_assignment_live, "tick", lambda: None)
    monkeypatch.setattr(
        live_inputs.consumer_targets,
        "resolve_consumer_daily_targets",
        lambda matrix=None: {"waermepumpe": 5.0, "pool_swimspa": 8.0, "e_auto": 10.0},
    )
    monkeypatch.setattr(live_inputs.ehal_live, "is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(
        live_inputs.ehal_live,
        "consumers_with_live_nominal_power",
        lambda: [dict(_HEAT_PUMP), dict(_SWIMSPA), dict(_EV)],
    )
    monkeypatch.setattr(
        live_inputs.config,
        "get_resolved_runtime_settings",
        lambda: {"_house_profile": _HOUSE_PROFILE},
    )
    monkeypatch.setattr(
        absent_mode,
        "resolve_absent_status",
        lambda profile=None, **_kw: {"effective": True, "source": "Smarthome"},
    )
    monkeypatch.setattr(live_inputs, "_collect_thermal_state", lambda *a, **k: [])
    monkeypatch.setattr(live_inputs, "_log_thermal_observability", lambda *_a: None)
    cycle_inputs = SimpleNamespace(optimization_matrix=[{"slot_datetime": None}])
    return live_inputs.resolve_consumers(cycle_inputs)


def test_absent_mode_still_skips_consumers_from_optimization(absent_consumer_setup):
    live_ids = [c["id"] for c in absent_consumer_setup.live_consumers]
    assert live_ids == ["waermepumpe"]
    assert set(absent_consumer_setup.targets) == {"waermepumpe"}


def test_absent_mode_measures_skipped_consumers_for_cons_data(
    absent_consumer_setup, monkeypatch
):
    seen: list[list[str]] = []

    def fake_resolve(fallbacks=None, consumers=None, **_kw):
        ids = [str(c["id"]) for c in consumers or []]
        seen.append(ids)
        kw = {cid: _METERED_KW[cid] for cid in ids}
        return LiveFlexPowerResult(kw=kw, chart_kw=dict(kw), measured_ids=frozenset(ids))

    monkeypatch.setattr(live_writes.ehal_live, "is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(
        live_writes.ehal_live, "resolve_flexible_consumers_live_power", fake_resolve
    )
    solved = SimpleNamespace(consumer_powers={"waermepumpe": 0.48})
    prepared = SimpleNamespace(
        optimization_matrix=[{"slot_datetime": None}], filter_contexts=None
    )

    measured = live_writes.measure_live_flex(
        {"house": 5.0, "pv": 0.0, "grid": 5.0, "battery": 0.0},
        absent_consumer_setup,
        solved,
        prepared,
    )

    assert seen == [["waermepumpe", "pool_swimspa", "e_auto"]]
    assert measured.flex_kw == _METERED_KW
    assert measured.flex_chart_kw == _METERED_KW
