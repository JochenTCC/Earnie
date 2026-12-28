"""Web Cockpit: early run after a change, price notice, data credit, reserve reset."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from runtime_store import cockpit_inputs as store
from runtime_store.optimize_request import OptimizeRequestError
from ui import cockpit_inputs_panel as inputs
from ui.web import devices, payload, shell

EV = {"id": "ev1", "name": "Kombi"}


@pytest.fixture
def cockpit(monkeypatch):
    """Fake inputs file; ``runs`` collects the requested runs."""
    now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    runs, state = [], {"signals": {}}
    values = {
        store.KIND_READY_BY: (now + timedelta(hours=8), "default"),
        store.KIND_LIMIT_SOC: (80, "default"),
        store.KIND_SOC_MIN_IMMEDIATE: (0, "default"),
    }

    def active(current, _ev, kind, _now):
        own = current["signals"].get(store.ev_qid("ev1", kind), {}).get("cockpit")
        value, origin = values[kind] if own is None else (own["value"], inputs.rule.ORIGIN_COCKPIT)
        return value, inputs.rule.Origin(origin=origin)

    def save(new):
        state.clear()
        state.update(new)

    monkeypatch.setattr(inputs, "_now", lambda: now)
    monkeypatch.setattr(inputs, "read_state", lambda: store.empty_state() | dict(state))
    monkeypatch.setattr(inputs, "_save_state", save)
    monkeypatch.setattr(inputs, "active_input", active)
    monkeypatch.setattr(inputs, "ev_consumers", lambda: [EV])
    monkeypatch.setattr(
        "runtime_store.optimize_request.request_run_after_cockpit_change", lambda: runs.append(1)
    )
    return runs


def _change(kind: str, **body) -> str | None:
    return payload._change_ev({"kind": kind, "ev": "ev1", **body})


def test_every_change_asks_for_a_run(cockpit):
    changes = [
        ("limit", {"value": 60}), ("charge_now", {"on": True}), ("charge_now", {"on": False}),
        ("reset", {}), ("ready", {"value": "07:00"}),
    ]
    for count, (kind, body) in enumerate(changes, start=1):
        assert _change(kind, **body) is None
        assert cockpit == [1] * count
    until = (inputs._now() + timedelta(days=3)).date().isoformat()
    assert payload._change_absence({"on": True, "until": until}) is None
    assert len(cockpit) == len(changes) + 1


def test_a_refused_change_asks_for_no_run(cockpit):
    with pytest.raises(ValueError, match="Ladeziel"):
        _change("limit", value=101)
    assert cockpit == []


def test_a_change_without_the_daemon_is_saved_and_says_when_it_applies(cockpit, monkeypatch):
    def unreachable():
        raise OptimizeRequestError("nicht erreichbar")

    monkeypatch.setattr("runtime_store.optimize_request.request_run_after_cockpit_change", unreachable)
    assert "nächsten Lauf" in _change("limit", value=60)
    saved = inputs.read_state()["signals"][store.ev_qid("ev1", store.KIND_LIMIT_SOC)]
    assert saved["cockpit"]["value"] == 60


def test_missing_exchange_prices_are_a_notice_on_every_page(monkeypatch):
    monkeypatch.setattr(shell, "market_price_notice", lambda: ("error", "**Keine Börsenstrompreise**"))
    assert {"kind": "error", "text": "**Keine Börsenstrompreise**"} in shell.notices()


def test_pages_name_the_sources_of_their_data():
    every = ["cockpit", "monitor", *shell._setup_pages(), "devices", "analysis", "scenario_editor", "tariffs"]
    credits = {page: shell._credit(page) for page in every}
    for page in ("cockpit", "monitor", "devices", "analysis"):
        assert "Open-Meteo.com" in credits[page] and "Energy-Charts" in credits[page]
    assert "Open-Meteo.com" in credits["house_config"] and "GeoNames" in credits["setup"]
    assert {credits[page] for page in ("service", "backend", "ehal", "backup", "tariffs")} == {""}


def test_only_a_released_reserve_can_be_reset(monkeypatch):
    calls: list = []
    device = {"id": "tool", "name": "Akku", "mode": "reserve", "powerstation_id": "ps1"}
    monkeypatch.setattr(devices.config, "get_appliances", lambda: [device])
    monkeypatch.setattr(devices, "set_trigger", lambda ps, active: calls.append((ps, active)))
    monkeypatch.setattr(devices.shared, "reserve_released", lambda _device: False)
    with pytest.raises(ValueError, match="freigegeben"):
        devices._change_trigger({"device": "tool", "on": False})
    assert calls == []
    monkeypatch.setattr(devices.shared, "reserve_released", lambda _device: True)
    devices._change_trigger({"device": "tool", "on": False})
    assert calls == [("ps1", False)]
