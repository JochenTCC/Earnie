"""Home Assistant ``status.json``: only setpoints Earnie really published.

The HA package writes every key it finds to the device, in the HA unit, and repeats it.
Two bugs came from serving the Loxone view of the payload there:

- the export-limit placeholder is kW, so a 9 kW plant got a feed-in limit of 9 W;
- ``loxone_sent`` also holds the planned values of a Silent cycle, so Silent mode still
  controlled the EV, the heat pump and the export limit.
"""
from __future__ import annotations

import json
import urllib.request

import pytest

import config
from ehal.push_signals import HEARTBEAT_WRITE_ID
from integrations.ehal_write import clear_published_for_tests, write_field
from integrations.loxone_status_json import build_loxone_status_payload


@pytest.fixture(autouse=True)
def _loud_mode(monkeypatch) -> None:
    """The payload of Loud mode; the config of the tests is in Silent mode."""
    monkeypatch.setattr("integrations.ehal_live_release.silent_now", lambda: False)

EXPORT_LIMIT = "grid.meter.set_grid_export_power_limit"
EV_CURRENT = "evcs.ev.set_evcs_max_current"
EV = {
    "id": "ev",
    "type": "ev",
    "ehal_bindings": {"set_evcs_max_current": EV_CURRENT},
}


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    clear_published_for_tests()
    yield
    clear_published_for_tests()


@pytest.fixture
def backend(monkeypatch):
    real_get = config.get

    def use(name: str) -> None:
        monkeypatch.setattr(
            config,
            "get",
            lambda key, *args, **kw: (
                name if key == "EHAL_BACKEND" else real_get(key, *args, **kw)
            ),
        )

    monkeypatch.setattr(
        "optimizer.live_export_limit.live_unconstrained_export_kw", lambda: 9.0
    )
    return use


def _payload(sent: dict[str, float] | None = None) -> dict:
    return build_loxone_status_payload(
        loxone_sent=sent or {},
        consumers=[EV],
        plant_io_index={"export_limit": EXPORT_LIMIT},
        now_ts=100.0,
    )


def test_ha_serves_only_the_heartbeat_before_anything_was_published(backend) -> None:
    backend("ha")
    assert _payload() == {HEARTBEAT_WRITE_ID: 100}


def test_ha_does_not_serve_planned_values_of_a_silent_cycle(backend) -> None:
    backend("ha")
    assert _payload({EV_CURRENT: 16.0, "export_limit": 9.0}) == {HEARTBEAT_WRITE_ID: 100}


def test_ha_serves_published_setpoints_in_the_unit_they_were_published(backend) -> None:
    backend("ha")
    write_field(EXPORT_LIMIT, 9000.0)
    write_field("ess.house.set_ess_active_power", -2500.0)
    write_field(EV_CURRENT, 16.0)
    assert _payload({"export_limit": 9.0}) == {
        HEARTBEAT_WRITE_ID: 100,
        EXPORT_LIMIT: 9000.0,
        "ess.house.set_ess_active_power": -2500.0,
        EV_CURRENT: 16.0,
    }


def test_ha_http_endpoint_serves_no_unpublished_setpoint(backend, monkeypatch) -> None:
    from integrations import ehal_request_http as http_mod
    from runtime_store import run_state

    backend("ha")
    monkeypatch.setattr(
        run_state, "load_run_state", lambda: {"loxone_sent": {EV_CURRENT: 16.0}}
    )
    server = http_mod.start_ehal_request_http(0)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/ehal/status.json"
        with urllib.request.urlopen(url, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()
    assert set(data) == {HEARTBEAT_WRITE_ID}


def test_loxone_keeps_placeholders_in_kw_and_the_sent_snapshot(backend) -> None:
    backend("loxone")
    payload = _payload({EV_CURRENT: 16.0})
    assert payload[EXPORT_LIMIT] == 9.0
    assert payload[EV_CURRENT] == 16.0
