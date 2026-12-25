"""Regression tests for the Loxone findings of the December 2026 review."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from integrations import pv_attribution
from integrations.loxone_efm_meters import extract_efm_meters, propose_consumer_imports
from runtime_store import loxone_callback_status as cbs
from ui.ehal_unit_display import units_for_field

FIXTURE = Path(__file__).parent / "fixtures" / "loxapp3_efm_meters.json"
PV_FIELD = "inv.wr_main.sens_inv_power_pv"


# --- LOX-1: a PV meter a few watts below 0 at night ---


@pytest.mark.parametrize(
    ("raw_kw", "plant", "expected_w"),
    [
        (-0.003, {}, 0.0),
        (-0.1, {}, 0.0),
        (-0.3, {}, None),
        (-0.03, {"balance_tolerance_w": 10}, None),
        (1.5, {}, 1500.0),
        (0, {}, 0.0),
    ],
)
def test_lox1_small_negative_pv_is_zero(monkeypatch, raw_kw, plant, expected_w) -> None:
    monkeypatch.setattr(
        "integrations.loxone_client.fetch_loxone_generic_value", lambda _field: raw_kw
    )
    monkeypatch.setattr("optimizer.live_export_limit.load_house_doc", lambda: {"plant": plant})
    assert pv_attribution.read_scoped_pv_loxone(PV_FIELD) == expected_w


# --- LOX-3: the car reports W, not kW ---


def test_lox3_car_charge_power_is_shown_in_w() -> None:
    from ehal.field_registry import apply_loxone_read, loxone_spec

    units = units_for_field("ev.car_a.sens_ev_charge_power", "loxone")
    assert units is not None
    assert (units.hub_unit, units.ehal_unit) == ("W", "W")
    assert apply_loxone_read(1400, loxone_spec("sens_ev_charge_power")) == 1400.0


# --- LOX-6: devices whose name begins with "Netz" ---


def _with_meters(names: list[str]) -> dict:
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    meter = next(c for c in doc["controls"].values() if c.get("type") == "Meter")
    for index, name in enumerate(names):
        key = f"extra-{index}"
        doc["controls"][key] = dict(
            meter, name=name, uuidAction=key, details={"type": "unidirectional"}
        )
    return doc


def test_lox6_network_devices_are_consumers() -> None:
    devices = ["Netzwerkschrank", "Netzteil Server"]
    grid = ["Zähler Netz", "Hausnetz", "Netzbezug"]
    candidates = {c.name: c for c in extract_efm_meters(_with_meters(devices + grid))}
    actions = {p.name: p.action for p in propose_consumer_imports(list(candidates.values()), [])}
    assert [actions[name] for name in devices] == ["create", "create"]
    assert {candidates[name].role for name in grid} == {"grid"}


# --- LOX-7: two requests at the same time ---


def test_lox7_newer_poll_time_survives_a_parallel_push(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    cbs.record_loxone_callback("hub", status_json=True)
    first = cbs.load_loxone_callback_status()["status_json_ts"]
    has_read, go_on = threading.Event(), threading.Event()
    load_raw = cbs._load_raw

    def slow_load(path: str) -> dict:
        data = load_raw(path)
        has_read.set()
        go_on.wait(2)
        return data

    monkeypatch.setattr(cbs, "_load_raw", slow_load)
    push = threading.Thread(target=cbs.record_loxone_callback, args=("hub",))
    push.start()
    assert has_read.wait(2)
    poll = threading.Thread(
        target=cbs.record_loxone_callback, args=("hub",), kwargs={"status_json": True}
    )
    poll.start()
    poll.join(0.3)
    go_on.set()
    push.join()
    poll.join()
    monkeypatch.setattr(cbs, "_load_raw", load_raw)
    assert cbs.load_loxone_callback_status()["status_json_ts"] > first
