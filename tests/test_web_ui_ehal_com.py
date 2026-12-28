"""Web page „EHAL-Com“: page data, live reads, switches, packages and the write test."""
from __future__ import annotations

import io
import json
import threading
import zipfile

import pytest

import config
from integrations.ehal_write_test import RoundtripStatus
from runtime_store.shadow.errors import ConfigReadOnlyError
from ui.web import backend, backend_jobs, ehal_com, write_test
from ui.web.request import WebRequest, web_request

LIMIT, POWER, MODE = "set_ess_charge_power_limit", "set_ess_active_power", "set_ess_mode"
TOKEN = "geheimes-token-1"


@pytest.fixture(autouse=True)
def web(monkeypatch):
    monkeypatch.setattr(ehal_com, "_live_answer", None)
    with web_request(WebRequest()):
        yield


@pytest.fixture
def ha(monkeypatch):
    monkeypatch.setattr(ehal_com, "active_ehal_backend", lambda: "ha")


def test_page_and_its_packages_name_the_token_only_in_the_file(monkeypatch, ha):
    monkeypatch.setenv("EARNIE_PUSH_TOKEN", TOKEN)
    page = ehal_com.page()
    assert TOKEN not in json.dumps(page, default=str)
    assert page["carrier"]["token_hint"].startswith("gesetzt")
    form = {"host": "http://192.168.1.10", "port": 8541, "token": ""}
    name, data = ehal_com.carrier_package(json.dumps(form).encode())
    assert name.endswith(".yaml") and TOKEN.encode() in data and b"http://192.168.1.10:8541" in data
    name, data = ehal_com.export_zip(json.dumps({**form, "mode": "all"}).encode())
    with zipfile.ZipFile(io.BytesIO(data)) as pack:
        assert any(TOKEN.encode() in pack.read(entry) for entry in pack.namelist())
    other = ehal_com.carrier_package(json.dumps({**form, "token": "anderes-token"}).encode())[1]
    assert TOKEN.encode() not in other and b"anderes-token" in other


@pytest.mark.parametrize("bad", [
    {"host": " "}, {"port": 0}, {"port": None}, {"port": "8541"}, {"token": None}, {"token": "a b&c"}, {"mode": "x"},
])
def test_wrong_export_input_is_refused(bad):
    form = {"host": "192.168.1.10", "port": 8541, "token": "", "mode": "needed", **bad}
    with pytest.raises(ValueError):
        ehal_com.export_zip(json.dumps(form).encode())


def test_yaml_package_only_with_home_assistant(monkeypatch):
    monkeypatch.setattr(ehal_com, "active_ehal_backend", lambda: "loxone")
    with pytest.raises(ValueError, match="Home Assistant"):
        ehal_com.carrier_package(json.dumps({"host": "10.0.0.1", "port": 1, "token": ""}).encode())


def test_live_reads_are_shared_by_windows_and_colored(monkeypatch):
    calls = []

    def read():
        calls.append(1)
        row = {"EHAL-Feld": "sens_grid_power_active", "Wert": "", "Status": "Lesefehler", "Detail": None}
        return [("caption", "Stand"), ("read_rows", [row])]

    monkeypatch.setattr(ehal_com.debug, "loxone_read_parts", read)
    monkeypatch.setattr(ehal_com.ehal_live, "is_ehal_network_backend", lambda: False)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(ehal_com.live())) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1 and answers[0] == answers[1] == answers[2]
    table = answers[0]["parts"][1]["table"]
    assert table["rows"] == [["sens_grid_power_active", "", "Lesefehler", ""]] and table["colors"] == ["#b91c1c"]


def test_a_failed_read_does_not_keep_the_old_answer(monkeypatch):
    monkeypatch.setattr(ehal_com, "_live_answer", (-1e9, {"parts": ["old"]}))

    def broken():
        raise RuntimeError("x")

    monkeypatch.setattr(ehal_com.debug, "loxone_read_parts", broken)
    monkeypatch.setattr(ehal_com.ehal_live, "is_ehal_network_backend", lambda: False)
    with pytest.raises(RuntimeError):
        ehal_com.live()
    assert ehal_com._live_answer is None


# --- MQTT ----------------------------------------------------------------------------------


@pytest.fixture
def mqtt(monkeypatch):
    broker = {"EHAL_BACKEND": "mqtt", "EHAL_MQTT": {"host": "10.0.0.5", "port": 1883, "base_topic": "earnie/h2"}}
    for key, value in {**broker, "MQTT_SETPOINTS_CONFIRMED": False}.items():
        monkeypatch.setattr(config.CONFIG, key, value, raising=False)
    monkeypatch.setattr(ehal_com, "active_ehal_backend", lambda: "mqtt")
    monkeypatch.setattr(ehal_com, "mqtt_unconfirmed", lambda: True)
    monkeypatch.setattr(ehal_com, "silent_mode", lambda: True)


def test_mqtt_page_says_that_nothing_is_sent_and_names_the_topics(mqtt):
    page = ehal_com.page()
    assert "**nicht** gesteuert" in page["notices"][0]["text"]
    assert "MQTT" in page["test"]["silent"] and "über den Broker" in page["reads_caption"]
    export = page["signals"]["export"]
    assert "earnie/h2/telemetry/" in export["note"]["text"]
    assert export["modes"] is None and export["address"] is None and page["carrier"] is None
    assert "📤" in page["signals"]["caption"]


def test_mqtt_export_is_the_topic_contract_without_an_address(mqtt, monkeypatch):
    monkeypatch.setattr("integrations.mqtt_contract_export.build_contract_zip", lambda *_a, base, version: base.encode())
    assert ehal_com.export_zip(b"{}") == ("earnie_mqtt_vertrag.zip", b"earnie/h2")

    def missing(*_a, **_k):
        raise ValueError("Pflichtsignal fehlt")

    monkeypatch.setattr("integrations.mqtt_contract_export.build_contract_zip", missing)
    with pytest.raises(ValueError, match="Export nicht möglich: Pflichtsignal fehlt"):
        ehal_com.export_zip(b"{}")


def test_mqtt_write_test_is_refused_before_the_release(mqtt, monkeypatch):
    written: list = []
    monkeypatch.setattr("integrations.ehal_live._push_safe_setpoints_network", lambda: written.append(1))
    notices = write_test.run({"action": "restore", "values": {}, "wait": 0})["notices"]
    assert written == [] and notices[0]["kind"] != "success"


# --- switches and fail-safe values ---------------------------------------------------------


def test_only_an_optional_signal_can_be_switched(monkeypatch):
    done, asked = [], []
    monkeypatch.setattr(ehal_com.signals, "activate_signal", lambda row, on: done.append((row.ehal_id, on)))
    monkeypatch.setattr(ehal_com, "request_optimize", lambda: asked.append(1))
    optional = ehal_com.page()["signals"]["optional"]
    assert optional
    answer = ehal_com.change({"kind": "signal", "signal": optional[0]["id"], "on": True})
    assert len(done) == len(asked) == 1 and "aktiviert" in answer["message"]
    with pytest.raises(ValueError, match="nicht schalten"):
        ehal_com.change({"kind": "signal", "signal": "ehal_sig_opt::unknown", "on": False})

    def refuse(_row, _on):
        raise ConfigReadOnlyError("x")

    monkeypatch.setattr(ehal_com.signals, "activate_signal", refuse)
    with pytest.raises(ValueError, match="schreibgeschützt"):
        ehal_com.change({"kind": "signal", "signal": optional[0]["id"], "on": True})
    assert len(done) == len(asked) == 1


def test_every_order_holds_all_switches_and_each_has_a_device():
    data = ehal_com.page()["signals"]
    ids = [signal["id"] for signal in data["optional"]]
    assert ids and all(sorted(order) == sorted(ids) for order in data["orders"].values())
    assert data["devices"] == sorted({signal["device"] for signal in data["optional"]})
    assert list(data["orders"].values())[0] == ids


def test_fail_safe_values_are_saved_all_at_once_or_refused(monkeypatch, ha):
    from types import SimpleNamespace

    saved = []
    monkeypatch.setattr(ehal_com, "fail_safe_signals_from_docs",
                        lambda *_docs: [SimpleNamespace(ehal_id=name) for name in (LIMIT, POWER)])
    monkeypatch.setattr(ehal_com, "is_signed_fail_safe", lambda key: key == POWER)
    monkeypatch.setattr(ehal_com.carrier, "store_fail_safe_values", saved.append)
    monkeypatch.setattr(ehal_com, "page", lambda message=None: {"message": message})
    for bad in ({}, {LIMIT: 1}, {LIMIT: 1, POWER: 2, MODE: 0}, {LIMIT: "1", POWER: 1}, {LIMIT: True, POWER: 1},
                {LIMIT: -1, POWER: 1}, {LIMIT: float("nan"), POWER: 1}):
        with pytest.raises(ValueError):
            ehal_com.change({"kind": "ha_fail_safe", "values": bad})
    assert saved == []
    assert "gespeichert" in ehal_com.change({"kind": "ha_fail_safe", "values": {LIMIT: 3000, POWER: None}})["message"]
    assert saved == [{LIMIT: 3000.0, POWER: None}]


# --- write test ----------------------------------------------------------------------------


@pytest.fixture
def probes(monkeypatch):
    """Three mapped fields; writes are recorded instead of sent."""
    shared, sent = write_test.shared, []
    monkeypatch.setattr(shared, "allowed_probe_fields", lambda **_kw: [MODE, LIMIT, POWER])
    monkeypatch.setattr(shared, "mapped_write_targets", lambda: {LIMIT: "Merker_1"})
    monkeypatch.setattr(shared, "default_ev_nominal_a", lambda: None)
    monkeypatch.setattr(shared, "limit_power_bound_kw", lambda _field, _max: (5.0, "Batterie"))
    monkeypatch.setattr(shared.config, "get_battery_params", lambda: {"max_power_kw": 5.0})
    monkeypatch.setattr(shared, "looks_like_housesim", lambda: False)
    monkeypatch.setattr(shared, "write_probes", lambda values, **kw: sent.append((values, kw["force_ess_active"])) or (None, values))
    monkeypatch.setattr(shared, "restore_safe_setpoints", lambda: sent.append("restore"))
    monkeypatch.setattr(shared, "writes_allowed", lambda: True)
    return sent


def test_write_test_table(probes):
    section = write_test.section(silent=True)
    rows = {row["field"]: row for row in section["rows"]}
    assert section["silent"] and rows[MODE]["options"][0] == [0, "0 Automatik"]
    assert (rows[LIMIT]["min"], rows[LIMIT]["max"], rows[LIMIT]["mapping"]) == (0.0, 5000.0, "Merker_1")
    assert rows[POWER]["force"] and rows[POWER]["max"] == 200.0 and not rows[LIMIT]["force"]


@pytest.mark.parametrize("bad", [
    {"action": "x"}, {"values": {}}, {"values": {"set_unknown": 1}}, {"values": {LIMIT: 5001}}, {"values": {LIMIT: "1"}},
    {"values": {LIMIT: None}}, {"values": {LIMIT: True}}, {"values": {MODE: 7}}, {"values": {MODE: True}},
    {"values": {LIMIT: 100, POWER: 201}}, {"wait": 11}, {"wait": None}, {"wait": float("nan")},
])
def test_wrong_write_test_input_sends_nothing(probes, bad):
    with pytest.raises(ValueError):
        write_test.run({"action": "manual", "values": {LIMIT: 100}, "wait": 0, **bad})
    assert probes == []


def test_write_restore_and_silent_mode(probes, monkeypatch):
    answer = write_test.run({"action": "manual", "values": {LIMIT: 100, MODE: 1}, "wait": 0})
    assert probes == [({LIMIT: 100.0, MODE: 1}, False)] and answer["notices"][0]["kind"] == "success"
    assert write_test.run({"action": "restore", "wait": 0})["notices"][0]["kind"] == "success"
    assert probes[1:] == ["restore"]
    monkeypatch.setattr(write_test.shared, "writes_allowed", lambda: False)
    answer = write_test.run({"action": "restore", "wait": 0})
    assert "Silent-Modus" in answer["notices"][0]["text"] and probes[2:] == []


def test_forced_power_needs_its_release(probes, monkeypatch):
    from integrations import ehal_write_test as ewt

    dispatched = []
    monkeypatch.setattr(write_test.shared, "write_probes", ewt.write_probes)
    monkeypatch.setattr(ewt, "assert_writes_allowed", lambda: None)
    monkeypatch.setattr(ewt, "_dispatch_probe_writes", dispatched.append)
    params = {"action": "manual", "values": {POWER: 100}, "wait": 0}
    assert write_test.run(params)["notices"][0]["kind"] == "error" and dispatched == []
    assert write_test.run({**params, "force": True})["notices"][0]["kind"] == "success"
    assert dispatched == [{POWER: 100.0}]


def test_round_trip_shows_its_echo(probes, monkeypatch):
    from types import SimpleNamespace

    result = SimpleNamespace(status=RoundtripStatus.PARTIAL, written={LIMIT: 1.0}, echoes={LIMIT: None}, message="m")
    monkeypatch.setattr(write_test.shared, "roundtrip_batch", lambda *_a, **kw: result if kw["restore"] else None)
    notices = write_test.run({"action": "roundtrip", "values": {LIMIT: 1}, "wait": 0.5})["notices"]
    assert [n["kind"] for n in notices] == ["warning", "caption"] and "Echo" in notices[1]["text"]


def test_write_test_is_a_job_without_a_restart(monkeypatch):
    assert "write_test" in backend_jobs.READING
    monkeypatch.setattr(backend, "run_script", lambda *_a, **_kw: {"notices": []})
    monkeypatch.setattr(backend, "restart_soon", lambda: pytest.fail("restart"))
    assert backend.run_job(b'{"job": "write_test"}') == {"notices": []}
