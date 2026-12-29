"""Simulated house on MQTT: telemetry, setpoints, fallback and faults, against the local test broker."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from house_sim.device_sim.events import EventError
from house_sim.device_sim.mqtt_client import HouseMqttClient
from house_sim.device_sim.service import load_schedule, run_due
from house_sim.device_sim.sim_config import parse_config
from house_sim.device_sim.simulator import Simulator
from integrations import mqtt_contract as contract
from tests.mqtt_test_broker import TestBroker

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "house_sim" / "mqtt_lab"
NIGHT = datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)
NOON = datetime(2026, 6, 21, 11, 30, tzinfo=timezone.utc)
ESS = "ess.haus."
MODE, FORCE = ESS + "set_ess_mode", ESS + "set_ess_active_power"
CHARGE, DISCHARGE = ESS + "set_ess_charge_power_limit", ESS + "set_ess_discharge_power_limit"
MIN_SOC, AC_LIMIT = ESS + "set_ess_min_soc", "inv.wr1.set_inv_ac_power_limit"
SOC, POWER = ESS + "sens_ess_soc", ESS + "sens_ess_power"
GRID = "grid.meter.sens_grid_power_active"
READY_BY = "ev.auto.get_evcs_ready_by_time"


def _raw(**mqtt: object) -> dict:
    raw = json.loads((LAB / "house.json").read_text(encoding="utf-8"))
    raw["measurement"]["power_noise_w"] = 0.0
    raw["true_plant"]["response_time_s"] = 0.0
    raw["true_plant"]["cloud_coverage_pct"] = 0
    raw["mqtt"].update(mqtt)
    return raw


class House:
    """The simulator without a network; the test plays broker and Earnie."""

    def __init__(self, start: datetime = NIGHT, *, connected: bool = True, **mqtt: object) -> None:
        self.sim = Simulator(parse_config(_raw(**mqtt)), start)
        self.home = self.sim.smarthome
        if connected:
            self.home.report_connection(True)

    @property
    def state(self):
        return self.sim.plant.state

    def run(self, seconds: int = 1, *, heartbeat: bool = False, setpoints: dict | None = None) -> None:
        for second in range(seconds):
            if heartbeat and second % 10 == 0:
                self.home.receive("earnie/heartbeat", b"1801389600", False)
            if setpoints and second % 30 == 0:
                self.send(setpoints)
            self.sim.step(self.sim.now + timedelta(seconds=1), 1.0)

    def send(self, setpoints: dict) -> None:
        for name, value in setpoints.items():
            self.home.receive(f"earnie/set/{name}", str(value).encode(), False)

    def online(self, setpoints: dict | None = None) -> None:
        self.home.receive("earnie/status", b"online", True)
        self.home.receive("earnie/heartbeat", b"1801389600", False)
        self.send(setpoints or {})
        self.run(2)

    def sent(self) -> list[tuple[str, str, bool]]:
        out = []
        while not self.home.outbox.empty():
            message = self.home.outbox.get_nowait()
            out.append((message.topic.removeprefix("earnie/"), message.payload, message.retain))
        return out

    def telemetry(self) -> dict[str, str]:
        self.sent()
        self.run(10)
        return {t.removeprefix("telemetry/"): p for t, p, _r in self.sent() if t.startswith("telemetry/")}

    def measured(self) -> dict[str, float]:
        return {name: float(text) for name, text in self.telemetry().items() if name != READY_BY}

    def trigger(self, kind: str, **fields: object) -> None:
        self.sim.trigger({"type": kind, **fields})

    @property
    def mqtt(self) -> dict:
        return self.sim.snapshot()["mqtt"]

    def applied(self) -> dict[str, float]:
        return {row["id"]: row["applied"] for row in self.mqtt["setpoints"]}


CHARGING = {MODE: 1, FORCE: -2500, CHARGE: 5000, DISCHARGE: 0}
DISCHARGING = {MODE: 2, FORCE: 3000, CHARGE: 0, DISCHARGE: 5000}


# --- telemetry


def test_telemetry_is_readable_for_earnie_and_never_retained():
    house = House(NOON)
    house.run(1)
    rows = house.sent()
    assert {topic for topic, _p, _r in rows} == {
        f"telemetry/{name}" for name in house.home.faults.signals if name != "hub_write_failed"
    }
    assert not any(retain for _t, _p, retain in rows)
    for topic, payload, _retain in rows:
        name = contract.ehal_id_of_topic("earnie", f"earnie/{topic}")
        assert contract.parse_signal(name, payload)[1], (topic, payload)


def test_telemetry_repeats_every_ten_seconds():
    house = House()
    house.run(31)
    beats = [t for t, _p, _r in house.sent() if t == "telemetry/heartbeat_smarthome"]
    assert len(beats) == 4


def test_signs_and_units_of_the_telemetry():
    house = House(NOON)
    house.online(CHARGING)
    values = house.measured()
    assert values[POWER] == pytest.approx(-2500, abs=1)
    assert values["inv.wr1.sens_inv_power_pv"] > 5000
    assert values[GRID] < 0, "feed-in is negative"
    assert values[GRID] == pytest.approx(house.state.grid_w, abs=1)
    assert 0 < values[SOC] <= 100
    night = House()
    night.online(CHARGING)
    assert float(night.telemetry()[GRID]) > 2500, "import is positive"


def test_energy_counters_are_in_kwh():
    house = House()
    house.online()
    house.run(3600, heartbeat=True, setpoints=CHARGING)
    values = house.measured()
    assert values[ESS + "sens_ess_energy_charge"] == pytest.approx(2.5, abs=0.02)
    assert values["grid.meter.sens_grid_energy_import"] == pytest.approx(
        house.state.grid_import_wh / 1000, abs=0.02
    )


def test_an_unreachable_device_sends_nothing_but_the_smarthome_stays_alive():
    house = House()
    house.trigger("network_outage", minutes=5)
    sent = {name.split(".")[0] for name in house.telemetry()}
    assert sent == {"heartbeat_smarthome", "evcs", "ev", "heatpump"}


# --- setpoints


@pytest.mark.parametrize(
    "setpoints, battery_w",
    [
        (CHARGING, -2500.0),
        (DISCHARGING, 3000.0),
        ({**CHARGING, CHARGE: 1000}, -1000.0),
        ({**DISCHARGING, FORCE: 9000}, 5000.0),
        ({MODE: 1, FORCE: 0, CHARGE: 5000, DISCHARGE: 0}, 0.0),
        ({MODE: 0, FORCE: 0, CHARGE: 5000, DISCHARGE: 100}, 100.0),
    ],
    ids=["charge", "discharge", "charge limit", "device limit", "hold", "discharge limit"],
)
def test_battery_follows_the_setpoints_at_night(setpoints, battery_w):
    house = House()
    house.online(setpoints)
    assert house.state.battery_w == pytest.approx(battery_w, abs=1)


def test_automatic_ignores_an_old_active_power():
    house = House()
    house.online({**CHARGING, MODE: 0, DISCHARGE: 5000})
    assert house.state.battery_w > 0, "covers the load"
    assert house.state.grid_w == pytest.approx(0, abs=1)
    assert house.applied()[FORCE] == 0


def test_inverter_limit_and_min_soc():
    house = House(NOON)
    house.trigger("set_soc", soc_pct=100)
    house.online({AC_LIMIT: 2000})
    assert house.state.ac_w == pytest.approx(2000, abs=20)
    night = House()
    night.trigger("set_soc", soc_pct=30)
    night.online({MIN_SOC: 30.0})
    assert night.state.battery_w == pytest.approx(0, abs=5)


def test_repeats_do_not_write_the_device_again(monkeypatch):
    house = House()
    writes: list[dict] = []
    original = house.sim.device.write_points
    monkeypatch.setattr(house.sim.device, "write_points", lambda v: (writes.append(v), original(v)))
    house.online({**CHARGING, MIN_SOC: 20})
    house.run(300, heartbeat=True, setpoints={**CHARGING, MIN_SOC: 20})
    assert len(writes) == 1


def test_setpoints_come_back_after_a_device_restart():
    house = House()
    house.online(CHARGING)
    house.trigger("device_restart")
    house.run(70, heartbeat=True, setpoints=CHARGING)
    assert house.state.battery_w == pytest.approx(-2500, abs=1)


@pytest.mark.parametrize("payload", ["2,5", "2.5 kW", "", "nan", "ON"])
def test_unreadable_setpoint_is_not_used(payload):
    house = House()
    house.online({**DISCHARGING, FORCE: payload})
    assert house.applied()[FORCE] == 0


def test_stored_setpoints_and_heartbeats_are_not_used():
    house = House()
    house.home.receive("earnie/status", b"online", True)
    house.home.receive("earnie/heartbeat", b"1", True)
    for name, value in CHARGING.items():
        house.home.receive(f"earnie/set/{name}", str(value).encode(), True)
    house.run(2)
    assert house.mqtt["fallback"] is True
    assert house.state.battery_w > 0


# --- fallback


def _assert_safe(house: House) -> None:
    applied = house.applied()
    assert applied[MODE] == 0 and applied[FORCE] == 0
    assert applied[CHARGE] == applied[DISCHARGE] == 5000
    assert applied[AC_LIMIT] == 10000
    assert house.state.grid_w == pytest.approx(0, abs=1), "the battery covers the load by itself"


def test_no_setpoint_is_used_before_earnie_is_online():
    house = House()
    house.send(CHARGING)
    house.run(5, heartbeat=True)
    _assert_safe(house)
    assert "status" in house.mqtt["fallback_reason"]


def test_status_offline_starts_the_fallback_at_once():
    house = House()
    house.online({**CHARGING, AC_LIMIT: 3000, MIN_SOC: 20})
    house.home.receive("earnie/status", b"offline", False)
    house.run(2)
    _assert_safe(house)
    assert house.applied()[MIN_SOC] == 20, "the minimum SoC stays in the device"


def test_missing_heartbeat_starts_the_fallback_after_sixty_seconds():
    house = House()
    house.online(CHARGING)
    house.run(58, setpoints=CHARGING)
    assert house.mqtt["fallback"] is False
    assert house.state.battery_w == pytest.approx(-2500, abs=1)
    house.run(2, setpoints=CHARGING)
    assert house.mqtt["fallback"] is True
    _assert_safe(house)
    house.online(CHARGING)
    assert house.state.battery_w == pytest.approx(-2500, abs=1)


def test_a_setpoint_ends_after_ninety_seconds_but_min_soc_stays():
    house = House()
    house.online({**CHARGING, MIN_SOC: 20})
    house.run(86, heartbeat=True)
    assert house.applied()[FORCE] == -2500
    house.run(4, heartbeat=True)
    assert house.mqtt["fallback"] is False
    _assert_safe(house)
    assert house.applied()[MIN_SOC] == 20
    valid = {row["id"]: row["valid"] for row in house.mqtt["setpoints"]}
    assert valid[MIN_SOC] and not valid[FORCE]


def _go_offline(house: House) -> None:
    house.home.receive("earnie/status", b"offline", False)
    house.run(2)


def _lose_the_heartbeat(house: House) -> None:
    house.run(61)


def _lose_the_connection(house: House) -> None:
    house.home.report_connection(False, "Verbindung verloren")
    house.run(61)
    house.home.report_connection(True)


@pytest.mark.parametrize("start_fallback", [_go_offline, _lose_the_heartbeat, _lose_the_connection])
def test_old_setpoints_do_not_come_back_after_the_fallback(start_fallback):
    house = House()
    house.online({**DISCHARGING, AC_LIMIT: 3000, MIN_SOC: 20})
    assert house.state.battery_w == pytest.approx(3000, abs=1)
    start_fallback(house)
    _assert_safe(house)
    house.online()
    assert house.mqtt["fallback"] is False
    _assert_safe(house)
    assert house.applied()[MIN_SOC] == 20
    house.online(DISCHARGING)
    assert house.state.battery_w == pytest.approx(3000, abs=1)
    assert house.applied()[MIN_SOC] == 20


def test_a_short_offline_within_one_step_drops_the_old_setpoints():
    house = House()
    house.online(DISCHARGING)
    house.home.receive("earnie/status", b"offline", False)
    house.online({FORCE: 1000})
    assert house.applied()[MODE] == 0
    _assert_safe(house)
    house.online({MODE: 2})
    assert house.state.battery_w == pytest.approx(1000, abs=1)


def test_setpoints_received_during_the_fallback_apply_with_the_heartbeat():
    house = House()
    house.online(DISCHARGING)
    house.run(61)
    house.home.receive("earnie/status", b"offline", False)
    house.home.receive("earnie/status", b"online", False)
    house.send(CHARGING)
    house.run(8)
    assert house.mqtt["fallback"] is True
    _assert_safe(house)
    house.run(2, heartbeat=True)
    assert house.state.battery_w == pytest.approx(-2500, abs=1)


def test_the_fallback_is_acknowledged():
    house = House()
    house.online(DISCHARGING)
    house.sent()
    _go_offline(house)
    acks = {t.removeprefix("ack/"): p for t, p, _r in house.sent() if t.startswith("ack/")}
    assert acks == {MODE: "0", FORCE: "0", CHARGE: "5000"}


# --- acknowledgement


def test_ack_reports_what_the_device_uses_on_a_change_only():
    house = House()
    house.online({**CHARGING, CHARGE: 8000})
    acks = {t.removeprefix("ack/"): p for t, p, _r in house.sent() if t.startswith("ack/")}
    assert acks == {MODE: "1", FORCE: "-2500", CHARGE: "5000", DISCHARGE: "0"}
    house.run(65, heartbeat=True, setpoints={**CHARGING, CHARGE: 8000})
    assert not [t for t, _p, _r in house.sent() if t.startswith("ack/")]


def test_ack_missing_and_late():
    house = House()
    house.trigger("mqtt_ack", mode="off")
    house.online(CHARGING)
    assert not [t for t, _p, _r in house.sent() if t.startswith("ack/")]
    house.trigger("mqtt_ack", mode="late", seconds=20)
    house.online(DISCHARGING)
    house.run(16, heartbeat=True)
    assert not [t for t, _p, _r in house.sent() if t.startswith("ack/")]
    house.run(5, heartbeat=True)
    assert (f"ack/{MODE}", "2", False) in house.sent()


def _mode_acks(house: House) -> list[str]:
    return [payload for topic, payload, _r in house.sent() if topic == f"ack/{MODE}"]


def test_late_acks_do_not_outlive_the_fault():
    house = House()
    house.trigger("mqtt_ack", mode="late", seconds=600)
    house.online(DISCHARGING)
    house.trigger("mqtt_ack", mode="normal")
    house.online(CHARGING)
    assert _mode_acks(house) == ["2", "1"], "the newest value comes last"
    house.run(620, heartbeat=True, setpoints=CHARGING)
    assert _mode_acks(house) == []


def test_missing_acks_include_the_waiting_ones():
    house = House()
    house.trigger("mqtt_ack", mode="late", seconds=20)
    house.online(DISCHARGING)
    house.trigger("mqtt_ack", mode="off")
    house.run(30, heartbeat=True, setpoints=DISCHARGING)
    house.trigger("mqtt_ack", mode="normal")
    house.run(30, heartbeat=True, setpoints=DISCHARGING)
    assert _mode_acks(house) == []


# --- faults


def test_silent_signals():
    house = House()
    house.trigger("mqtt_silence", signal=SOC, active=True)
    values = house.telemetry()
    assert SOC not in values and GRID in values
    house.trigger("mqtt_silence", signal="all", active=True)
    assert house.telemetry() == {}
    house.trigger("mqtt_silence", signal="all", active=False)
    assert SOC in house.telemetry()


@pytest.mark.parametrize("style, pattern", [("unit", r"-?\d+\.\d+ kW"), ("comma", r"-?\d+,\d")])
def test_wrong_formats_are_refused_by_earnie(style, pattern):
    house = House()
    house.trigger("mqtt_format", signal=GRID, format=style)
    values = house.telemetry()
    assert re.fullmatch(pattern, values[GRID])
    assert contract.parse_signal(GRID, values[GRID]) == (None, False)
    assert contract.parse_signal(SOC, values[SOC])[1]
    house.trigger("mqtt_format", signal=GRID, format="normal")
    assert contract.parse_signal(GRID, house.telemetry()[GRID])[1]


def test_retained_values_are_removed_when_the_fault_ends():
    house = House()
    house.trigger("mqtt_retain", signal=SOC, active=True)
    house.telemetry()
    house.run(10)
    assert {t: r for t, _p, r in house.sent()}[f"telemetry/{SOC}"] is True
    house.trigger("mqtt_retain", signal=SOC, active=False)
    house.run(10)
    rows = [(p, r) for t, p, r in house.sent() if t == f"telemetry/{SOC}"]
    assert rows[0] == ("", True), "removes the stored value"
    assert rows[1][0] and rows[1][1] is False


def test_only_stored_values_are_removed_when_retain_ends_for_all():
    house = House()
    house.trigger("mqtt_silence", signal=SOC, active=True)
    house.trigger("mqtt_retain", signal="all", active=True)
    house.run(10)
    stored = {topic for topic, _p, retain in house.sent() if retain}
    assert f"telemetry/{GRID}" in stored
    house.trigger("mqtt_silence", signal=GRID, active=True)
    house.run(10)
    house.trigger("mqtt_retain", signal="all", active=False)
    house.sent()
    house.run(20)
    removed = [topic for topic, payload, _r in house.sent() if payload == ""]
    assert sorted(removed) == sorted(stored)
    assert not {"telemetry/hub_write_failed", f"telemetry/{SOC}"} & set(removed)


def test_ignored_setpoints_are_reported_back_as_not_applied():
    house = House()
    house.trigger("mqtt_ignore_setpoints", active=True)
    house.online(CHARGING)
    assert house.state.battery_w > 0
    assert (f"ack/{MODE}", "0", False) in house.sent()
    assert house.mqtt["fallback"] is False


def test_rejected_writes_are_reported():
    house = House()
    house.trigger("reject_writes", active=True)
    house.online(CHARGING)
    assert house.mqtt["write_error"]
    assert house.telemetry()["hub_write_failed"] == "1"
    house.trigger("reject_writes", active=False)
    assert "hub_write_failed" not in house.telemetry()


def test_waiting_setpoints_are_reported_while_the_device_is_unreachable():
    house = House()
    house.online(CHARGING)
    house.trigger("network_outage", minutes=5)
    house.run(5, heartbeat=True, setpoints=CHARGING)
    assert "hub_write_failed" not in house.telemetry(), "nothing new to apply"
    house.online(DISCHARGING)
    assert house.telemetry()["hub_write_failed"] == "1"


def test_the_smarthome_takes_the_battery_back_from_modbus():
    """With MQTT the smarthome controls the battery; a Modbus client can only read."""
    house = House()
    house.run(2)
    house.sim.device.write_points({"OutWRte": 0, "StorCtl_Mod": 3})
    house.run(2)
    assert house.sim.device.control()["StorCtl_Mod"] == 0


@pytest.mark.parametrize(
    "event",
    [
        {"type": "mqtt_silence", "signal": "ess.other.sens_ess_soc", "active": True},
        {"type": "mqtt_silence", "signal": SOC},
        {"type": "mqtt_format", "signal": SOC, "format": "hex"},
        {"type": "mqtt_ack", "mode": "late"},
        {"type": "mqtt_disconnect", "seconds": -1},
        {"type": "mqtt_request_run"},
    ],
)
def test_invalid_mqtt_events_are_refused(event):
    with pytest.raises(EventError):
        House(connected=False).sim.trigger(event)


def test_schedule_drives_a_fault(tmp_path):
    path = tmp_path / "schedule.json"
    event = {"type": "mqtt_silence", "signal": "all", "active": True}
    path.write_text(json.dumps([{"after_s": 5, "event": event}]), encoding="utf-8")
    house, schedule = House(), load_schedule(path)
    run_due(house.sim, schedule, 6)
    assert house.telemetry() == {}


# --- configuration


def test_a_house_without_mqtt_has_no_mqtt_events():
    raw = json.loads((ROOT / "house_sim/device_sim/example.json").read_text(encoding="utf-8"))
    sim = Simulator(parse_config(raw), NIGHT)
    assert sim.snapshot()["mqtt"] is None
    with pytest.raises(EventError):
        sim.trigger({"type": "mqtt_disconnect", "seconds": 5})


@pytest.mark.parametrize(
    "change, message",
    [({"port": 0}, "port"), ({"base_topic": "a/#"}, "base_topic"), ({"battery_id": "Haus.1"}, "battery_id"),
     ({"password": "x"}, "unknown password")],
)
def test_wrong_mqtt_settings_are_named(change, message):
    with pytest.raises(ValueError, match=message):
        parse_config(_raw(**change))


def test_a_house_needs_an_interface():
    raw = _raw()
    del raw["mqtt"]
    with pytest.raises(ValueError, match="no interface"):
        parse_config(raw)


def test_the_simulator_starts_without_earnie(tmp_path):
    """The simulator package loads without any module of Earnie."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "import house_sim.device_sim.service, house_sim.device_sim.mqtt_client;"
        "bad = {'ehal', 'integrations', 'runtime_store', 'settings'} & set(sys.modules);"
        "sys.exit(str(bad) if bad else 0)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, str(ROOT)], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


# --- lab files


def test_lab_uses_the_access_rights_of_the_user_docs():
    text = (ROOT / "docs/einrichtung/mqtt-broker.md").read_text(encoding="utf-8")
    documented = re.search(r"```text\n(user earnie\n.*?)```", text, re.S).group(1)
    assert (LAB / "acl").read_text(encoding="utf-8") == documented


def test_lab_house_and_earnie_name_the_same_signals():
    from ehal.signal_list import build_signal_rows
    from house_config.components_store import load_components_document
    from house_config.profiles_store import load_house_profiles_document

    simulated = House().home
    house = load_house_profiles_document(str(LAB / "earnie/house_profiles.json"))
    components = load_components_document(str(LAB / "earnie/components.json"))
    rows = [row for row in build_signal_rows(house, components, backend="mqtt") if row.is_activated]
    read = {row.ehal_id for row in rows if row.direction == "read"} - {"request_optimize"}
    written = {row.ehal_id for row in rows if row.direction == "write"} - {"heartbeat_earnie"}
    assert read == set(simulated.faults.signals)
    assert written == set(simulated._rules)


def test_lab_image_has_the_mqtt_library_of_earnie():
    pin = re.search(r"paho-mqtt==[\d.]+", (ROOT / "pyproject.toml").read_text(encoding="utf-8")).group(0)
    assert pin in (LAB / "Dockerfile").read_text(encoding="utf-8")


def test_lab_with_tls_trusts_only_its_own_certificate(tmp_path):
    from cryptography import x509

    from scripts.mqtt_lab import prepare

    prepare(tmp_path / "a", tls=True)
    prepare(tmp_path / "b", tls=True)
    mqtt = json.loads((tmp_path / "a/config/config.json").read_text(encoding="utf-8"))["ehal"]["mqtt"]
    assert (mqtt["tls"], mqtt["port"], mqtt["ca_file"]) == (True, 8883, "broker-ca.crt")
    trusted, other = ((tmp_path / name / "config/broker-ca.crt").read_bytes() for name in "ab")
    assert trusted == (tmp_path / "a/broker/server.crt").read_bytes() != other
    names = x509.load_pem_x509_certificate(trusted).extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    )
    assert mqtt["host"] in names.value.get_values_for_type(x509.DNSName)
    conf = (tmp_path / "a/broker/mosquitto.conf").read_text(encoding="utf-8")
    assert "listener 1883" in conf and "listener 8883" in conf


@pytest.mark.parametrize("now", ["2026-12-28T23:50:00", "2026-12-28T10:07:30"])
def test_lab_check_has_a_high_feed_in_price_only_now(tmp_path, now):
    from house_config.tared_tariffs import load_user_tariff_set
    from scripts.mqtt_lab_stack import lab_tariffs

    moment = datetime.fromisoformat(now)
    document = lab_tariffs(moment)
    path = tmp_path / "user_tariffs.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert len(load_user_tariff_set(str(path)).exports) == 1
    window = document["export_tariffs"][0]["rules"][0]["time"]
    assert window["from"] <= f"{moment:%H:%M}"
    assert window == ({"from": "23:45", "to": "00:15"} if moment.hour == 23 else {"from": "10:00", "to": "10:30"})


@pytest.mark.parametrize("now", ["2026-12-28T22:50:00", "2026-12-28T10:07:30"])
def test_lab_check_has_a_buying_price_that_rises_from_now(tmp_path, now):
    from house_config.tared_tariffs import load_user_tariff_set
    from scripts.mqtt_lab_stack import lab_tariffs

    document = lab_tariffs(datetime.fromisoformat(now), cheap_import=True)
    path = tmp_path / "user_tariffs.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert len(load_user_tariff_set(str(path)).imports) == 1
    buying, feeding = document["import_tariffs"][0], document["export_tariffs"][0]
    windows = [rule["time"] for rule in buying["rules"]]
    assert feeding["rules"] == []
    assert windows[0]["from"] == ("22:45" if now.endswith("50:00") else "10:00")
    assert [w["to"] for w in windows[:-1]] == [w["from"] for w in windows[1:]]
    prices = [rule["effect"]["value"] for rule in buying["rules"]]
    assert prices == sorted(set(prices)) and prices[-1] < buying["fix_cent_kwh"]


def test_lab_check_pack_for_the_consumers_has_no_pv(tmp_path):
    from runtime_store.migration.planner import plan_migration
    from scripts.mqtt_lab_stack import prepare_check

    prepare_check(tmp_path / "lab", cheap_import=True)
    plan = plan_migration(tmp_path / "lab/config")
    assert not plan.pending_step_ids and not plan.blockers
    house = parse_config(json.loads((tmp_path / "lab/house.json").read_text(encoding="utf-8")))
    assert house.true_plant.pv_kwp == 0
    assert (house.wallbox.id, house.heat_pump.id) == ("garage", "wp")


def test_lab_check_pack_publishes_everything_and_needs_no_migration(tmp_path):
    from runtime_store.migration.planner import plan_migration
    from scripts.mqtt_lab_stack import prepare_check, set_publishing

    prepare_check(tmp_path / "lab", tls=False)
    plan = plan_migration(tmp_path / "lab/config")
    assert not plan.pending_step_ids and not plan.blockers

    def switches() -> tuple[bool, bool]:
        text = (tmp_path / "lab/config/config.json").read_text(encoding="utf-8")
        mqtt = json.loads(text)["ehal"]["mqtt"]
        return mqtt["publish_state"], mqtt["publish_prices"]

    assert switches() == (True, True)
    set_publishing(tmp_path / "lab", False)
    assert switches() == (False, False)


def test_lab_ports_are_bound_to_this_computer():
    text = (ROOT / "docker/compose/mqtt-lab.yml").read_text(encoding="utf-8")
    ports = re.findall(r'- "(.*:\d+)"', text)
    assert len(ports) == 3
    assert all(port.startswith("${MQTT_LAB_BIND:-127.0.0.1}:") for port in ports)


def test_lab_pack_needs_no_migration(tmp_path):
    from runtime_store.migration.planner import plan_migration
    from runtime_store.migration.validate import validate_migrated_docs
    from scripts.mqtt_lab import prepare

    prepare(tmp_path / "lab")
    config = tmp_path / "lab/config"
    plan = plan_migration(config)
    assert not plan.pending_step_ids and not plan.blockers
    docs = {path.name: json.loads(path.read_text(encoding="utf-8")) for path in config.glob("*.json")}
    validate_migrated_docs(docs)


def test_lab_preparation_writes_new_logins_and_keeps_an_existing_lab(tmp_path):
    from scripts.mqtt_lab import prepare

    prepare(tmp_path / "a")
    prepare(tmp_path / "b")
    logins = [(tmp_path / name / "config/.env").read_text(encoding="utf-8") for name in "ab"]
    assert logins[0] != logins[1]
    password = logins[0].split("EARNIE_MQTT_PASSWORD=")[1].strip()
    assert password not in (tmp_path / "a/broker/passwd").read_text(encoding="utf-8")
    assert (tmp_path / "a/config/config.json").is_file()
    with pytest.raises(FileExistsError):
        prepare(tmp_path / "a")


def test_lab_passwords_are_hashed_with_enough_iterations():
    from scripts.mqtt_lab import mosquitto_password_line

    user, encoded = mosquitto_password_line("earnie", "secret").strip().split(":")
    _, kind, iterations, salt, digest = encoded.split("$")
    assert (user, kind) == ("earnie", "7") and int(iterations) >= 100_000
    expected = hashlib.pbkdf2_hmac("sha512", b"secret", base64.b64decode(salt), int(iterations))
    assert base64.b64decode(digest) == expected


@pytest.mark.parametrize("name", ["house.json", "runtime/cons_data.csv", "notes.txt"])
def test_lab_preparation_leaves_a_used_folder_alone(tmp_path, name):
    from scripts.mqtt_lab import prepare

    mine = tmp_path / name
    mine.parent.mkdir(exist_ok=True)
    mine.write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        prepare(tmp_path)
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [mine]
    assert mine.read_text(encoding="utf-8") == "mine"


def test_lab_folder_is_ignored_by_git(tmp_path):
    from scripts.mqtt_lab import prepare

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    prepare(tmp_path / "my lab")
    listed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=tmp_path, capture_output=True, text=True, check=True,
    )
    assert listed.stdout == ""


# --- over a broker


class _Running:
    """House with its MQTT client, stepped in real time with ``speed`` simulated seconds per second."""

    def __init__(self, broker: TestBroker, *, login=("", ""), speed: float = 10.0, **mqtt: object) -> None:
        raw = _raw(host="127.0.0.1", port=broker.port, username=login[0], client_id="smarthome", **mqtt)
        self.sim = Simulator(parse_config(raw), NIGHT)
        self.client = HouseMqttClient(self.sim.config.mqtt, login[1], self.sim.smarthome)
        self._speed = speed
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._done.wait(0.05):
            self.sim.step(self.sim.now + timedelta(seconds=0.05 * self._speed), 0.05 * self._speed)

    def __enter__(self) -> "_Running":
        self.client.start()
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.client.stop()
        self._done.set()
        self._thread.join()

    @property
    def mqtt(self) -> dict:
        return self.sim.snapshot()["mqtt"]


def _wait(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timeout"
        time.sleep(0.02)


@pytest.fixture
def broker():
    running = TestBroker(login=("smarthome", "house-test-password")).start()
    yield running
    running.stop()


def _topics(broker: TestBroker) -> list[str]:
    return broker.topics_from("smarthome")


def _acknowledged(broker: TestBroker, name: str, value: str) -> bool:
    return any(t == f"earnie/ack/{name}" and p.decode() == value for t, p, _r, _s in list(broker.published))


def test_house_and_broker_exchange_values(broker):
    login = broker.login
    broker.send("earnie/status", "online", retain=True)
    with _Running(broker, login=login) as house:
        _wait(lambda: f"earnie/telemetry/{SOC}" in _topics(broker))
        broker.send("earnie/heartbeat", "1801389600")
        for name, value in CHARGING.items():
            broker.send(f"earnie/set/{name}", str(value))
        _wait(lambda: _acknowledged(broker, MODE, "1") and _acknowledged(broker, FORCE, "-2500"))
        assert house.sim.plant.state.battery_w == pytest.approx(-2500, abs=1)
    assert not any(retain for t, _p, retain, _s in broker.published if t.startswith("earnie/telemetry/"))


def test_house_drops_the_connection_and_returns(broker):
    with _Running(broker, login=broker.login) as house:
        _wait(lambda: house.mqtt["connected"])
        house.sim.trigger({"type": "mqtt_disconnect", "seconds": 20})
        _wait(lambda: not broker.client_ids())
        _wait(lambda: not house.mqtt["connected"])
        assert "getrennt" in house.mqtt["reason"]
        _wait(lambda: house.mqtt["connected"])


def test_wrong_password_is_shown(broker):
    with _Running(broker, login=("smarthome", "wrong")) as house:
        _wait(lambda: "Anmeldung" in house.mqtt["reason"])
        assert house.mqtt["connected"] is False


def _send_heartbeats(broker: TestBroker, done: threading.Event) -> None:
    while not done.wait(1.0):
        broker.send("earnie/heartbeat", "1801389600")


def test_live_cycle_of_earnie_controls_the_house(tmp_path):
    """One Live cycle of Earnie reads the house and sets its battery, in W and with the EHAL sign."""
    pytest.importorskip("time_machine", reason="time-machine is not installed or blocked on this PC")
    from tests.mqtt_cycle_runner import LOGIN

    broker = TestBroker(login=LOGIN).start()
    done = threading.Event()
    out, runtime = tmp_path / "out.json", tmp_path / "runtime"
    runtime.mkdir()
    names = {"inverter_id": "wr_main", "battery_id": "test_battery"}
    try:
        with _Running(broker, login=LOGIN, speed=1.0, interval_s=1, **names) as house:
            beats = threading.Thread(target=_send_heartbeats, args=(broker, done), daemon=True)
            beats.start()
            process = subprocess.run(
                [sys.executable, "-m", "tests.mqtt_cycle_runner", "--runtime", str(runtime),
                 "--port", str(broker.port), "--out", str(out), "--confirmed"],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=240, check=False,
            )
            assert process.returncode == 0, process.stderr[-4000:]
            _wait(lambda: house.mqtt["fallback"])
    finally:
        done.set()
        broker.stop()
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["completed"] is True
    assert result["planned_soc"] == pytest.approx(50, abs=1)
    mode = result["cycle_ledger"]["ess.test_battery.set_ess_mode"]
    acks = [(t, float(p)) for t, p, _r, _s in broker.published if t.startswith("earnie/ack/")]
    assert ("earnie/ack/ess.test_battery.set_ess_mode", mode) in acks
    limit = result["cycle_ledger"]["ess.test_battery.set_ess_charge_power_limit"]
    assert ("earnie/ack/ess.test_battery.set_ess_charge_power_limit", limit) in acks
