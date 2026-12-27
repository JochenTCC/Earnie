"""Device-level house simulator: GEN24 registers over Modbus TCP, control, physics, web API."""
from __future__ import annotations

import copy
import http.client
import json
import socket
import struct
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from house_sim.device_sim.sim_config import load_config, parse_config
from house_sim.device_sim.modbus_tcp import ModbusTcpServer
from house_sim.device_sim.plant import sun_elevation_deg
from house_sim.device_sim.service import load_schedule, run_due
from house_sim.device_sim.simulator import EventError, Simulator
from house_sim.device_sim.sunspec import MODELS, encode, type_length
from house_sim.device_sim.web import WebServer

EXAMPLE = Path("house_sim/device_sim/example.json")
NIGHT = datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)
NOON = datetime(2026, 6, 21, 11, 30, tzinfo=timezone.utc)

STOR_CTL_MOD, OUT_W_RTE, IN_W_RTE, RVRT_TMS, CHA_GRI_SET = 40348, 40355, 40356, 40358, 40360


def _raw_config() -> dict:
    raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    raw["measurement"]["power_noise_w"] = 0.0
    raw["true_plant"]["response_time_s"] = 0.0
    return raw


def _simulator(start: datetime = NIGHT, **true_plant: object) -> Simulator:
    raw = _raw_config()
    raw["true_plant"].update(true_plant)
    return Simulator(parse_config(raw), start)


def _run(sim: Simulator, seconds: int, dt_s: float = 1.0) -> None:
    for _ in range(round(seconds / dt_s)):
        sim.step(sim.now + timedelta(seconds=dt_s), dt_s)


class _Client:
    def __init__(self, port: int) -> None:
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=5)
        self._reader = self._socket.makefile("rb")

    def request(self, unit: int, pdu: bytes) -> bytes:
        self._socket.sendall(struct.pack(">HHHB", 7, 0, len(pdu) + 1, unit) + pdu)
        header = self._reader.read(7)
        if len(header) < 7:
            raise ConnectionError("closed without an answer")
        transaction, _protocol, length, answered_unit = struct.unpack(">HHHB", header)
        assert (transaction, answered_unit) == (7, unit)
        return self._reader.read(length - 1)

    def read(self, unit: int, address: int, count: int) -> list[int]:
        answer = self.request(unit, struct.pack(">BHH", 3, address, count))
        assert answer[0] == 3, f"exception {answer[1]}"
        return list(struct.unpack(f">{count}H", answer[2:]))

    def write(self, unit: int, address: int, *values: int) -> bytes:
        words = [value & 0xFFFF for value in values]
        head = struct.pack(">BHHB", 16, address, len(words), 2 * len(words))
        return self.request(unit, head + struct.pack(f">{len(words)}H", *words))

    def close(self) -> None:
        self._reader.close()
        self._socket.close()


@pytest.fixture
def bench():
    sim = _simulator()
    server = ModbusTcpServer(
        ("127.0.0.1", 0),
        sim.device.units(),
        is_online=sim.is_online,
        response_delay_s=sim.response_delay_s,
    )
    server.start()
    client = _Client(server.port)
    yield sim, client, server
    client.close()
    server.stop()


def _discover(client: _Client, unit: int) -> dict[int, int]:
    assert client.read(unit, 40000, 2) == [0x5375, 0x6E53]
    address, found = 40002, {}
    while True:
        model, length = client.read(unit, address, 2)
        if model == 0xFFFF:
            return found
        found[model] = address + 2
        address += 2 + length


def test_models_have_the_lengths_of_the_sunspec_standard():
    lengths = {m: sum(type_length(k) for _n, k in points) for m, points in MODELS.items()}
    assert lengths == {1: 65, 103: 50, 120: 26, 121: 30, 122: 44, 123: 24, 124: 24, 160: 88, 203: 105}


def test_discovery_finds_the_storage_registers_at_the_published_addresses(bench):
    sim, client, _server = bench
    found = _discover(client, 1)
    assert list(found) == [1, 103, 120, 121, 122, 123, 160, 124]
    assert found[124] + 3 == STOR_CTL_MOD
    assert found[124] + 10 == OUT_W_RTE
    assert found[124] + 13 == RVRT_TMS
    assert client.read(1, found[124] + 6, 1) == [5000]
    assert list(_discover(client, 200)) == [1, 203]


@pytest.mark.parametrize("rate, battery_w", [(3000, 3000.0), (0, 0.0)])
def test_fixed_battery_power_by_opposite_limits(bench, rate, battery_w):
    sim, client, _server = bench
    client.write(1, OUT_W_RTE, rate, -rate)
    client.write(1, STOR_CTL_MOD, 3)
    _run(sim, 2)
    assert sim.plant.state.battery_w == pytest.approx(battery_w)
    assert client.read(1, STOR_CTL_MOD, 1) == [3]


def test_self_consumption_without_control_covers_the_load():
    sim = _simulator()
    _run(sim, 2)
    assert sim.plant.state.grid_w == pytest.approx(0.0, abs=1e-6)
    assert sim.plant.state.battery_w > 0


def test_grid_charging_needs_the_permission_register(bench):
    sim, client, _server = bench
    client.write(1, OUT_W_RTE, -2000, 2000)
    client.write(1, STOR_CTL_MOD, 3)
    _run(sim, 2)
    assert sim.plant.state.battery_w == 0.0
    client.write(1, CHA_GRI_SET, 1)
    _run(sim, 2)
    assert sim.plant.state.battery_w == pytest.approx(-2000)
    assert sim.plant.state.grid_w > 2000


def test_setpoints_stay_until_the_revert_timer_expires(bench):
    sim, client, _server = bench
    client.write(1, RVRT_TMS, 30)
    client.write(1, OUT_W_RTE, 0, 0)
    client.write(1, STOR_CTL_MOD, 3)
    _run(sim, 29)
    assert sim.plant.state.battery_w == 0.0
    _run(sim, 2)
    assert client.read(1, STOR_CTL_MOD, 1) == [0]
    assert sim.plant.state.battery_w > 0


def test_true_losses_differ_from_the_nameplate():
    sim = _simulator(battery_standby_w=0.0)
    sim.device.write(OUT_W_RTE, [5000, 0x10000 - 5000])
    sim.device.write(STOR_CTL_MOD, [3])
    _run(sim, 900)
    expected_wh = 5000 * 0.25 / 0.96
    assert sim.plant.state.soc_pct == pytest.approx(50 - 100 * expected_wh / 9700, abs=0.01)


def test_battery_stops_at_the_reserve_and_at_full():
    sim = _simulator(initial_soc_pct=5.01)
    _run(sim, 600)
    assert sim.plant.state.soc_pct == pytest.approx(5.0, abs=0.05)
    assert sim.plant.state.grid_w > 0
    sim = _simulator(NOON, initial_soc_pct=99.9)
    _run(sim, 600)
    assert sim.plant.state.soc_pct <= 100
    assert sim.plant.state.grid_w < 0


def test_active_power_limit_curtails_the_pv(bench):
    sim, client, _server = bench
    sim.now = NOON
    sim.trigger({"type": "set_soc", "soc_pct": 100})
    limit = _discover(client, 1)[123] + 3
    assert client.write(1, limit, 2000, 0, 0, 0, 1)[0] == 16
    assert client.write(1, limit + 2, 60) == bytes([0x90, 3])
    _run(sim, 2)
    state = sim.plant.state
    assert state.ac_w == pytest.approx(2000, abs=20)
    assert state.pv_w < state.pv_available_w


@pytest.mark.parametrize("start", [NIGHT, NOON])
def test_energy_balance_at_the_connection_point(start):
    sim = _simulator(start)
    _run(sim, 60)
    state = sim.plant.state
    assert state.grid_w == pytest.approx(state.load_w - state.ac_w)
    assert state.ac_w == pytest.approx(0.97 * (state.pv_w + state.battery_w))


def test_meter_reports_import_as_positive_power(bench):
    sim, client, _server = bench
    sim.device.write(OUT_W_RTE, [0, 0])
    sim.device.write(STOR_CTL_MOD, [3])
    _run(sim, 2)
    power = client.read(200, _discover(client, 200)[203] + 16, 1)[0]
    assert power == round(sim.plant.state.grid_w) > 0


@pytest.mark.parametrize(
    "unit, address, value, code",
    [(1, 40349, 1, 2), (200, STOR_CTL_MOD, 1, 2), (1, OUT_W_RTE, 10001, 3), (9, STOR_CTL_MOD, 1, 11)],
)
def test_wrong_writes_get_a_modbus_exception(bench, unit, address, value, code):
    _sim, client, _server = bench
    assert client.write(unit, address, value) == bytes([0x90, code])


def test_rejected_writes_leave_the_control_unchanged(bench):
    sim, client, _server = bench
    sim.trigger({"type": "reject_writes", "active": True})
    assert client.write(1, STOR_CTL_MOD, 3) == bytes([0x90, 4])
    assert sim.device.control()["StorCtl_Mod"] == 0


def test_log_shows_changed_setpoints_only():
    sim = _simulator()
    for _ in range(5):
        sim.device.write(STOR_CTL_MOD, [3])
        _run(sim, 1)
    texts = [entry["text"] for entry in sim.snapshot()["log"]]
    assert texts.count("Backend schreibt StorCtl_Mod = 3") == 1


def test_network_outage_ends_by_itself(bench):
    sim, client, server = bench
    sim.trigger({"type": "network_outage", "minutes": 1})
    with pytest.raises(OSError):
        client.read(1, 40000, 2)
    _run(sim, 61)
    again = _Client(server.port)
    assert again.read(1, 40000, 2) == [0x5375, 0x6E53]
    again.close()


def test_device_restart_clears_the_setpoints():
    sim = _simulator()
    sim.device.write(STOR_CTL_MOD, [3])
    sim.trigger({"type": "device_restart"})
    assert sim.device.control()["StorCtl_Mod"] == 0
    assert not sim.is_online()


def test_extra_load_ends_after_its_time():
    sim = _simulator()
    sim.trigger({"type": "extra_load", "power_w": 3000, "minutes": 1})
    _run(sim, 30)
    assert sim.plant.state.load_w == pytest.approx(3230)
    _run(sim, 31)
    assert sim.plant.state.load_w == pytest.approx(230)


@pytest.mark.parametrize(
    "event",
    [{"type": "fly"}, {"type": "set_soc"}, {"type": "set_soc", "soc_pct": 101},
     {"type": "reject_writes", "active": 1}, "set_soc"],
)
def test_invalid_events_are_refused(event):
    with pytest.raises(EventError):
        _simulator().trigger(event)


def test_schedule_runs_due_events_in_order(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps([
        {"after_s": 20, "event": {"type": "set_soc", "soc_pct": 20}},
        {"after_s": 10, "event": {"type": "set_soc", "soc_pct": 10}},
    ]), encoding="utf-8")
    sim, schedule = _simulator(), load_schedule(path)
    run_due(sim, schedule, 15)
    assert sim.plant.state.soc_pct == 10
    run_due(sim, schedule, 25)
    assert sim.plant.state.soc_pct == 20 and not schedule


def test_same_seed_gives_the_same_registers():
    raw = _raw_config()
    raw["measurement"]["power_noise_w"] = 20.0
    runs = []
    for _ in range(2):
        sim = Simulator(parse_config(copy.deepcopy(raw)), NOON)
        _run(sim, 10)
        runs.append(sim.device.units()[1].read(40000, 125))
    assert runs[0] == runs[1]


def test_config_rejects_missing_unknown_and_wrong_fields():
    assert load_config(EXAMPLE).device.model.startswith("Symo GEN24")
    for section, name, value, message in (
        ("device", "firmware", None, "missing firmware"),
        ("device", "colour", "red", "unknown colour"),
        ("true_plant", "capacity_wh", "big", "float expected"),
        ("true_plant", "load_w_by_hour", [1, 2], "24 values"),
    ):
        raw = _raw_config()
        if value is None:
            del raw[section][name]
        else:
            raw[section][name] = value
        with pytest.raises(ValueError, match=message):
            parse_config(raw)


def test_unknown_device_profile_is_an_error():
    raw = _raw_config()
    raw["device"]["profile"] = "acme"
    with pytest.raises(ValueError, match="unknown device profile"):
        Simulator(parse_config(raw), NIGHT)


def test_values_that_do_not_fit_a_register_raise():
    with pytest.raises(ValueError, match="does not fit"):
        encode("u16", 70000)


def test_sun_is_up_at_noon_and_down_at_night():
    assert sun_elevation_deg(NOON, 47.2, 9.6) == pytest.approx(66.2, abs=1)
    assert sun_elevation_deg(NIGHT, 47.2, 9.6) < -30


def _post(url: str, body: bytes, content_type: str) -> int:
    request = urllib.request.Request(url, body, {"Content-Type": content_type})
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_web_api_shows_the_state_and_takes_events():
    sim = _simulator()
    web = WebServer(("127.0.0.1", 0), sim)
    web.start()
    base = f"http://127.0.0.1:{web.port}"
    try:
        event = json.dumps({"type": "set_soc", "soc_pct": 33}).encode()
        assert _post(f"{base}/api/events", event, "text/plain") == 400
        assert sim.plant.state.soc_pct == 50
        assert _post(f"{base}/api/events", event, "application/json") == 200
        assert _post(f"{base}/api/events", b"{", "application/json") == 400
        with urllib.request.urlopen(f"{base}/api/state", timeout=5) as answer:
            state = json.load(answer)
        assert state["plant"]["soc_pct"] == 33
        assert state["log"][0]["text"] == "Ladestand auf 33 % gesetzt"
        with urllib.request.urlopen(base + "/", timeout=5) as answer:
            assert b"Haus-Simulator" in answer.read()
    finally:
        web.stop()


@pytest.mark.parametrize(
    "host, allowed",
    [
        ("127.0.0.1:8096", True), ("192.168.1.20:8096", True), ("[::1]:8096", True), ("localhost", True),
        ("house:8095", True), ("nas.local", True), ("NAS.fritz.box:8096", True), ("nas.home.arpa", True),
        ("rebind.example.com:8096", False), ("local.example.com", False), ("127.0.0.1.example.com", False),
        ("", False), ("[::1", False),
    ],
)
def test_web_api_answers_local_names_only(host, allowed):
    sim = _simulator()
    web = WebServer(("127.0.0.1", 0), sim)
    web.start()
    try:
        body = b'{"type": "set_soc", "soc_pct": 33}'
        for method, path in (("GET", "/api/state"), ("GET", "/"), ("POST", "/api/events")):
            client = http.client.HTTPConnection("127.0.0.1", web.port, timeout=5)
            headers = {"Host": host, "Content-Type": "application/json"}
            client.request(method, path, body if method == "POST" else None, headers)
            assert client.getresponse().status == (200 if allowed else 403), (method, path)
            client.close()
        assert sim.plant.state.soc_pct == (33 if allowed else 50)
    finally:
        web.stop()


@pytest.mark.parametrize("path", ["/api/events", "/api/unknown"])
def test_web_api_reads_the_body_before_it_rejects(path):
    """The web API reads the request body before it answers with a rejection."""
    web = WebServer(("127.0.0.1", 0), _simulator())
    web.start()
    try:
        with socket.create_connection(("127.0.0.1", web.port), timeout=5) as client:
            head = f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\nContent-Length: 2\r\n\r\n"
            client.sendall(head.encode())
            client.settimeout(0.5)
            with pytest.raises(TimeoutError):
                client.recv(1)
            client.settimeout(5)
            client.sendall(b"{}")
            assert client.recv(12).startswith(b"HTTP/1.0 40")
    finally:
        web.stop()


def test_the_largest_extra_load_fits_into_the_meter_registers():
    sim = _simulator()
    with pytest.raises(ValueError):
        sim.trigger({"type": "extra_load", "power_w": 50000, "minutes": 1})
    sim.trigger({"type": "extra_load", "power_w": 15000, "minutes": 1})
    _run(sim, 5)
    raw = _raw_config()
    raw["true_plant"]["load_w_by_hour"] = [20000] * 24
    with pytest.raises(ValueError, match="do not fit into the registers"):
        parse_config(raw)


def test_no_source_file_of_the_simulator_is_ignored_by_git():
    """The simulator package has no source file named config.py."""
    import house_sim.device_sim as package

    names = {p.name for p in Path(package.__file__).parent.glob("*.py")}
    assert "config.py" not in names
