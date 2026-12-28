"""Web page „Smarthome-Backend“: page data without passwords, and its actions."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from integrations.integration_scanner import DiscoveredBackend
from runtime_store.dotenv_io import read_loxone_dotenv_file
from runtime_store.persist_paths import resolve_config_json_path
from runtime_store.migration.gate import plan_for_active_config
from tests.test_loxone_import_save_regression import (  # noqa: F401 (pack is a fixture)
    _drop_heating, _edit_profile, _heating_consumers, _loxapp3, pack,
)
from ui.web import backend, backend_jobs, jobs
from ui.web.request import WebRequest, web_request

LOXONE = {"ip": "10.0.0.2", "user": "earnie", "password": ""}
OPENEMS = {"base_url": "http://edge:8084", "username": "x", "password": "", "ess_component": "", "adapter_id": ""}


MQTT = {
    "host": "10.0.0.5", "port": "1883", "ca_file": "", "base_topic": "earnie", "username": "earnie", "password": "",
}


@pytest.fixture
def web():
    with web_request(WebRequest()):
        yield


@pytest.fixture
def dotenv(monkeypatch, tmp_path):
    """Own .env and config.json; the environment is put back afterwards."""
    path = tmp_path / ".env"
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(path))
    config = tmp_path / "config.json"
    config.write_text(Path(resolve_config_json_path()).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config))
    monkeypatch.setattr("config.reinit_config", lambda **_kw: None)
    for key, value in {"LOXONE_IP": "10.0.0.2", "LOXONE_USER": "earnie", "LOXONE_PASS": "geheim-1"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("EARNIE_LAN_SUBNET", "")
    return path


def _ehal() -> dict:
    return json.loads(Path(resolve_config_json_path()).read_text(encoding="utf-8")).get("ehal") or {}


def test_page_never_contains_a_password(web, dotenv):
    ehal = {"backend": "openems", "openems": {**OPENEMS, "password": "geheim-2"}}
    path = Path(resolve_config_json_path())
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "ehal": ehal}), encoding="utf-8")
    page = backend.page()
    assert "geheim" not in json.dumps(page)
    assert page["active"] == "openems" and "noch nicht verfügbar" in page["import"]["note"]
    for kind in ("loxone", "openems"):
        field = next(f for f in page["forms"][kind]["fields"] if f["key"] == "password")
        assert field["value"] == "" and field["placeholder"].startswith("gesetzt")


def test_loxone_password_is_kept_only_for_the_same_address_and_user(web, dotenv):
    backend_jobs.save_loxone(LOXONE)
    assert read_loxone_dotenv_file(str(dotenv)) == ("10.0.0.2", "earnie", "geheim-1")
    assert _ehal()["backend"] == "loxone"
    before = dotenv.read_bytes()
    for change in ({"ip": "10.0.0.66"}, {"user": "other"}, {"ip": "10.0.0.2:81"}):
        with pytest.raises(ValueError, match="Passwort neu eingeben"):
            backend_jobs.save_loxone({**LOXONE, **change})
    assert dotenv.read_bytes() == before
    backend_jobs.save_loxone({**LOXONE, "ip": "10.0.0.66", "password": ' a"b$ '})
    assert read_loxone_dotenv_file(str(dotenv)) == ("10.0.0.66", "earnie", ' a"b$ ')


@pytest.mark.parametrize("bad", [{"ip": "miniserver"}, {"user": ""}, {"password": "a\nLOXONE_IP=1.1.1.1"}, {"ip": 5}])
def test_wrong_loxone_input_writes_nothing(web, dotenv, bad):
    with pytest.raises(ValueError):
        backend_jobs.save_loxone({**LOXONE, "password": "x", **bad})
    assert not dotenv.exists()


def test_openems_needs_a_password_once_and_again_for_another_address(web, dotenv):
    with pytest.raises(ValueError, match="Passwort sind erforderlich"):
        backend_jobs.save_openems(OPENEMS)
    backend_jobs.save_openems({**OPENEMS, "password": "p1"})
    backend_jobs.save_openems({**OPENEMS, "ess_component": "ess1"})
    assert _ehal()["backend"] == "openems"
    assert _ehal()["openems"] == {"base_url": "http://edge:8084", "username": "x", "password": "p1", "ess_component": "ess1"}
    with pytest.raises(ValueError, match="Passwort neu eingeben"):
        backend_jobs.save_openems({**OPENEMS, "base_url": "http://elsewhere:8084"})
    backend_jobs.save_ha({"adapter_id": ""})
    assert (_ehal()["backend"], _ehal()["adapter_id"]) == ("ha", "earnie-hems")
    assert _ehal()["openems"]["password"] == "p1"


@pytest.fixture
def broker(dotenv, monkeypatch, tmp_path):
    """No stored login; returns the path of the own local settings."""
    for key in ("EARNIE_MQTT_USER", "EARNIE_MQTT_PASSWORD"):
        monkeypatch.setenv(key, "")
    path = tmp_path / "local_settings.json"
    monkeypatch.setenv("EARNIE_LOCAL_SETTINGS_PATH", str(path))
    monkeypatch.setattr("config.CONFIG.config_path", resolve_config_json_path())
    monkeypatch.setattr("config.CONFIG.local_settings_path", str(path))
    return path


def test_mqtt_is_saved_with_the_login_only_in_the_dotenv(web, broker, dotenv):
    backend_jobs.save_mqtt({**MQTT, "password": "geheim-3"})
    assert _ehal()["backend"] == "mqtt" and _ehal()["adapter_id"] == "mqtt-home"
    assert _ehal()["mqtt"] == {"host": "10.0.0.5", "port": 1883, "tls": False, "base_topic": "earnie"}
    assert "geheim-3" in dotenv.read_text(encoding="utf-8")
    page = backend.page()
    assert "geheim" not in json.dumps(page)
    assert page["active"] == "mqtt" and "gewählt: **MQTT**" in page["status"]
    assert "**nicht** gesteuert" in page["notices"][0]["text"]
    fields = {field["key"]: field for field in page["forms"]["mqtt"]["fields"]}
    assert fields["password"]["placeholder"].startswith("gesetzt") and fields["tls"]["checked"] is False


def test_the_broker_password_is_kept_only_for_the_same_broker_and_user(web, broker, dotenv):
    backend_jobs.save_mqtt({**MQTT, "password": "geheim-3"})
    backend_jobs.save_mqtt({**MQTT, "base_topic": "earnie/house2"})
    assert _ehal()["mqtt"]["base_topic"] == "earnie/house2"
    before = dotenv.read_bytes()
    for change in ({"host": "10.0.0.66"}, {"port": "1884"}, {"tls": "on"}, {"username": "other"}):
        with pytest.raises(ValueError, match="Passwort neu eingeben"):
            backend_jobs.save_mqtt({**MQTT, **change})
    assert dotenv.read_bytes() == before and "geheim-3" in dotenv.read_text(encoding="utf-8")
    backend_jobs.save_mqtt({**MQTT, "username": ""})
    assert "geheim-3" not in dotenv.read_text(encoding="utf-8")


def test_a_broker_block_written_by_hand_keeps_its_password(web, broker, dotenv):
    backend_jobs.save_mqtt({**MQTT, "password": "geheim-3"})
    path = Path(resolve_config_json_path())
    data = json.loads(path.read_text(encoding="utf-8"))
    data["ehal"]["mqtt"] = {"host": "10.0.0.5", "port": 1883, "ca_file": ""}
    path.write_text(json.dumps(data), encoding="utf-8")
    backend_jobs.save_mqtt(MQTT)
    assert "geheim-3" in dotenv.read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", [
    {"host": ""}, {"port": ""}, {"port": "0"}, {"port": "70000"}, {"port": "²"}, {"base_topic": "a/#"},
    {"ca_file": "ca.pem"}, {"username": "", "password": "x"}, {"host": 5},
])
def test_wrong_broker_input_writes_nothing(web, broker, dotenv, bad):
    before = Path(resolve_config_json_path()).read_bytes()
    with pytest.raises(ValueError):
        backend_jobs.save_mqtt({**MQTT, "password": "x", **bad})
    assert Path(resolve_config_json_path()).read_bytes() == before and not dotenv.exists()


def test_a_failed_change_to_mqtt_keeps_the_release_of_before(web, broker, monkeypatch):
    broker.write_text('{"mqtt_setpoints_confirmed": true}', encoding="utf-8")

    def silent_meanwhile_and_refuse():
        assert json.loads(broker.read_text(encoding="utf-8")) == {}
        broker.write_text('{"silent_mode": true}', encoding="utf-8")
        raise ValueError("Migration")

    monkeypatch.setattr(backend_jobs, "_check_start", silent_meanwhile_and_refuse)
    with pytest.raises(ValueError, match="Nicht gespeichert"):
        backend_jobs.run({"job": "save_mqtt", **MQTT, "password": "x"})
    assert json.loads(broker.read_text(encoding="utf-8")) == {"mqtt_setpoints_confirmed": True, "silent_mode": True}
    broker.write_text('{"mqtt_setpoints_confirmed": true}', encoding="utf-8")
    monkeypatch.setattr(backend_jobs, "_check_start", lambda: None)
    backend_jobs.run({"job": "save_mqtt", **MQTT, "password": "x"})
    assert json.loads(broker.read_text(encoding="utf-8")) == {}


def test_scan_offers_hits_and_the_way_out_in_docker(web, dotenv, monkeypatch):
    shared = backend_jobs.shared
    hit = DiscoveredBackend(kind="loxone", host="10.0.0.9", method="ssdp", port=85, name="Mini")
    monkeypatch.setattr(shared, "_run_scan", lambda active: [hit])
    monkeypatch.setattr(shared, "_offer_ha_on_bridge", lambda: True)
    monkeypatch.setattr(backend_jobs, "resolve_scan_hosts", lambda: ["10.0.0.9"])
    found = backend_jobs.scan({})
    assert found["hits"] == [{"backend": "loxone", "text": "**Loxone** (`10.0.0.9`:85 — Mini)", "ip": "10.0.0.9:85"}]
    assert [found[key] for key in ("nothing", "lan_hint", "ha_hint", "active_hint")] == [None] * 4
    monkeypatch.setattr(shared, "_run_scan", lambda active: [])
    assert backend_jobs.scan({})["active_hint"] and backend_jobs.scan({"active": True})["active_hint"] is None
    monkeypatch.setattr(backend_jobs, "resolve_scan_hosts", lambda: None)
    found = backend_jobs.scan({})
    assert found["lan_hint"] and found["ha_hint"] and found["active_hint"] is None
    with pytest.raises(ValueError, match="EARNIE_LAN_SUBNET"):
        backend_jobs.scan({"active": True})


def test_lan_subnet_and_other_dotenv(web, dotenv, monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="Ungültig"):
        backend_jobs.save_lan({"cidr": "192.168.1.0"})
    backend_jobs.save_lan({"cidr": " 192.168.1.0/24 "})
    assert "EARNIE_LAN_SUBNET=192.168.1.0/24" in dotenv.read_text(encoding="utf-8")
    backend_jobs.save_loxone(LOXONE)
    folder = tmp_path / "cwd"
    folder.mkdir()
    (folder / ".env").write_text("LOXONE_IP=10.0.0.3\nLOXONE_USER=b\nLOXONE_PASS=geheim-3\n", encoding="utf-8")
    monkeypatch.chdir(folder)
    conflicts = backend._conflicts()
    assert [c["label"] for c in conflicts] == ["root"] and "geheim" not in json.dumps(conflicts)
    with pytest.raises(ValueError):
        backend_jobs.take_over({"label": "/etc/passwd"})
    backend_jobs.take_over({"label": "root"})
    assert read_loxone_dotenv_file(str(dotenv)) == ("10.0.0.3", "b", "geheim-3")


def test_import_needs_the_grid_area_only_for_a_new_profile(web, monkeypatch):
    seen: list = []
    source = backend_jobs.ehal_greenfield_import
    monkeypatch.setattr(source, "import_from_miniserver", lambda area, power: seen.append((area, power)) or {"matched_markers": [1, 2]})
    monkeypatch.setattr(source, "new_profile_grid_areas", lambda: {"at-1": {"label": "Wien"}})
    with pytest.raises(ValueError, match="Netzbereich"):
        backend_jobs.import_loxone({"grid_area": ""})
    backend_jobs.import_loxone({"grid_area": "at-1"})
    monkeypatch.setattr(source, "new_profile_grid_areas", lambda: None)
    assert "Treffer: 2 Merker" in backend_jobs.import_loxone({"grid_area": ""})["message"]
    assert seen == [("at-1", None), (None, None)]


@pytest.mark.parametrize("value", ["8", True, 0, float("nan"), float("inf")])
def test_import_refuses_a_wrong_heating_power(web, monkeypatch, value):
    monkeypatch.setattr(backend_jobs.ehal_greenfield_import, "new_profile_grid_areas", lambda: None)
    with pytest.raises(ValueError, match="Heizleistung"):
        backend_jobs.import_loxone({"grid_area": "", "heating_power_kw": value})


def test_import_asks_for_the_heating_power_and_then_earnie_still_starts(web, pack, monkeypatch):
    """The whole import into a house without heating, but with pool filter and wallbox."""
    source = backend_jobs.ehal_greenfield_import
    for key, value in {"LOXONE_IP": "10.0.0.2", "LOXONE_USER": "earnie", "LOXONE_PASS": "x"}.items():
        monkeypatch.setenv(key, value)
    _edit_profile(pack, _drop_heating)  # also loads the configuration anew
    monkeypatch.setattr(source, "fetch_loxapp3_json", lambda **_kw: _loxapp3())
    before = {path.name: path.read_bytes() for path in pack.iterdir()}

    asked = backend_jobs.run({"job": "import", "grid_area": ""})
    assert asked == {"needs_heating_power": source.HEATING_POWER_MISSING}
    assert {path.name: path.read_bytes() for path in pack.iterdir()} == before

    done = backend_jobs.run({"job": "import", "grid_area": "", "heating_power_kw": 8})
    assert "Treffer: " in done["message"]
    assert len(_heating_consumers(pack)) == 1
    assert not plan_for_active_config().pending_step_ids


@pytest.mark.parametrize("failure", ["job", "start"])
def test_a_failed_saving_action_leaves_every_file_as_it_was(web, dotenv, monkeypatch, failure):
    config = Path(resolve_config_json_path())
    before = config.read_bytes()

    def job(params):
        backend_jobs.save_ha({"adapter_id": "x"})
        dotenv.write_text("LOXONE_IP=1\n", encoding="utf-8")
        assert config.read_bytes() != before
        if failure == "job":
            raise RuntimeError("Platte voll")
        return {"message": "ok"}

    def refuse():
        raise ValueError("Migration offen")

    monkeypatch.setitem(backend_jobs.WRITING, "save_ha", job)
    monkeypatch.setattr(backend_jobs, "_check_start", refuse)
    with pytest.raises(ValueError, match="Nicht gespeichert.*(Platte voll|Migration offen)"):
        backend_jobs.run({"job": "save_ha"})
    assert config.read_bytes() == before and not dotenv.exists()
    monkeypatch.setattr(backend_jobs, "_check_start", lambda: None)
    if failure == "start":
        assert backend_jobs.run({"job": "save_ha"}) == {"message": "ok"} and dotenv.exists()


def test_the_reason_names_the_pending_migration_steps(monkeypatch):
    plan = type("Plan", (), {"pending_step_ids": ("dm4.pool_filter",)})()
    monkeypatch.setattr(backend_jobs, "plan_for_active_config", lambda: plan)
    monkeypatch.setattr(backend_jobs, "migration_blocks_normal_startup", lambda found: found is plan)
    with pytest.raises(ValueError, match="dm4.pool_filter"):
        backend_jobs._check_start()
    monkeypatch.setattr(backend_jobs, "migration_blocks_normal_startup", lambda found: False)
    backend_jobs._check_start()


@pytest.fixture
def runner(monkeypatch):
    """The page without the real process; ``calls`` holds what ran."""
    calls: list = []
    monkeypatch.setattr(backend, "is_shadow_mode", lambda: False)
    monkeypatch.setattr(backend, "check_restart", lambda: calls.append("check"))
    monkeypatch.setattr(backend, "restart_soon", lambda: calls.append("restart"))
    monkeypatch.setattr(backend, "run_script", lambda *a, **k: calls.append("job") or {"message": "ok"})
    return calls


def test_only_saving_restarts_and_a_refused_restart_saves_nothing(runner, monkeypatch):
    assert set(backend._READING) == set(backend_jobs.READING) and set(backend._WRITING) == set(backend_jobs.WRITING)
    backend.run_job(b'{"job": "scan"}')
    assert runner == ["job"]
    assert backend.run_job(b'{"job": "save_ha"}')["restarting"] is True
    assert runner == ["job", "check", "job", "restart"]

    def refuse():
        raise ValueError("Migration offen")

    monkeypatch.setattr(backend, "check_restart", refuse)
    with pytest.raises(ValueError, match="Migration offen"):
        backend.run_job(b'{"job": "save_ha"}')
    assert len(runner) == 4


def test_a_question_does_not_restart(runner, monkeypatch):
    question = {"needs_heating_power": "Heizleistung eintragen"}
    monkeypatch.setattr(backend, "run_script", lambda *a, **k: question)
    assert backend.run_job(b'{"job": "import"}') == question
    assert runner == ["check"]


def test_refused_actions_and_the_lock_is_free_after_an_error(runner, monkeypatch):
    for raw in (b"[]", b"{}", b'{"job": "rm"}', b"x"):
        with pytest.raises(ValueError):
            backend.run_job(raw)
    with backend._job_running, pytest.raises(ValueError, match="läuft schon"):
        backend.run_job(b'{"job": "scan"}')

    def broken(*_a, **_k):
        raise ValueError("kaputt")

    monkeypatch.setattr(backend, "run_script", broken)
    for _ in range(2):
        with pytest.raises(ValueError, match="kaputt"):
            backend.run_job(b'{"job": "save_ha"}')
    monkeypatch.setattr(backend, "is_shadow_mode", lambda: True)
    with pytest.raises(ValueError, match="Shadow"):
        backend.run_job(b'{"job": "scan"}')
    assert "restart" not in runner


def test_a_timeout_does_not_carry_the_input(monkeypatch):
    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1, output=b"geheim")

    monkeypatch.setattr(jobs.subprocess, "run", slow)
    with pytest.raises(ValueError, match="nicht geantwortet") as info:
        jobs.run_script("x", b"geheim", timeout_sec=1, name="Der Vorgang")
    assert info.value.__suppress_context__


def test_the_real_process_answers_without_streamlit():
    with pytest.raises(ValueError, match="Ungültig"):
        jobs.run_script("scripts.smarthome_job", b'{"job": "save_lan", "cidr": "x"}', timeout_sec=60, name="Der Vorgang")
