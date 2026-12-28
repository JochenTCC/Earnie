"""Web pages „Optimierer-Dienst“ and „Sichern & Übertragen“."""
from __future__ import annotations

import http.client
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import config
from runtime_store.optimize_request import OptimizeRequestError
from runtime_store.support_upload import SupportUploadError, UploadJob, UploadReceipt
from ui.web import backend, backup, jobs, pack, payload, restart, service
from ui.web.request import WebRequest, web_request
from ui.web.server import MAX_UPLOAD_BYTES, WRITE_HEADER, WebServer

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def web():
    with web_request(WebRequest()):
        yield


@pytest.fixture
def files(monkeypatch, tmp_path):
    """Own configuration files, no request to a daemon."""
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config.CONFIG, "config_path", str(tmp_path / "config.json"))
    monkeypatch.setattr(config.CONFIG, "local_settings_path", str(tmp_path / "local_settings.json"))
    monkeypatch.setattr(service, "request_optimize", lambda: None)
    monkeypatch.setattr(service, "is_shadow_mode", lambda: False)
    return tmp_path


# --- service -------------------------------------------------------------------------------


def test_silent_mode_is_written_and_shown_from_the_file(web, files):
    before = config.CONFIG.is_silent_mode()
    for silent in (False, True):
        answer = payload.change_input({"kind": "silent", "on": silent})
        assert answer["silent"]["on"] is silent and answer["restarting"] is False
        assert json.loads((files / "local_settings.json").read_text(encoding="utf-8"))["silent_mode"] is silent
        assert "ab dem Lauf, der jetzt startet" in answer["message"]
    assert config.CONFIG.is_silent_mode() is before  # the running configuration is the cycle's


def test_silent_mode_says_when_it_starts_later_and_refuses_wrong_input(web, files, monkeypatch):
    def unreachable():
        raise OptimizeRequestError("weg")

    monkeypatch.setattr(service, "request_optimize", unreachable)
    assert "erst ab dem nächsten Takt (weg)" in payload.change_input({"kind": "silent", "on": True})["message"]
    with pytest.raises(ValueError):
        payload.change_input({"kind": "silent", "on": "ja"})
    with pytest.raises(ValueError, match="weg"):
        payload.change_input({"kind": "recompute"})
    monkeypatch.setattr(service, "is_shadow_mode", lambda: True)
    assert service.page()["silent"] | {"caption": ""} == {
        "on": True, "disabled": True, "label": "Silent-Modus", "caption": ""}
    with pytest.raises(ValueError, match="Shadow"):
        payload.change_input({"kind": "silent", "on": False})


def _use_mqtt(files, **settings) -> None:
    (files / "config.json").write_text(json.dumps({"ehal": {"backend": "mqtt"}}), encoding="utf-8")
    (files / "local_settings.json").write_text(json.dumps(settings), encoding="utf-8")


def _stored(files) -> dict:
    return json.loads((files / "local_settings.json").read_text(encoding="utf-8"))


def test_mqtt_setpoints_need_the_release_on_the_page(web, files):
    _use_mqtt(files, silent_mode=False)
    page = service.page()
    assert page["silent"]["on"] and page["silent"]["disabled"] and "freigibst" in page["silent"]["caption"]
    assert "Rückfall" in page["mqtt_release"]["warning"]
    with pytest.raises(ValueError, match="noch nicht freigegeben"):
        payload.change_input({"kind": "silent", "on": False})
    for ready in (False, None, "ja", 1):
        with pytest.raises(ValueError, match="Rückfall"):
            payload.change_input({"kind": "mqtt_release", "fallback_ready": ready})
    assert _stored(files) == {"silent_mode": False}

    answer = payload.change_input({"kind": "mqtt_release", "fallback_ready": True})
    assert "sendet Sollwerte über MQTT" in answer["message"] and answer["mqtt_release"] is None
    assert not answer["silent"]["on"] and not answer["silent"]["disabled"]
    assert _stored(files) == {"mqtt_setpoints_confirmed": True, "silent_mode": False}
    assert payload.change_input({"kind": "silent", "on": True})["silent"]["on"]


def test_the_release_is_only_for_mqtt_and_not_in_shadow_mode(web, files, monkeypatch):
    assert service.page()["mqtt_release"] is None
    with pytest.raises(ValueError, match="nichts freizugeben"):
        payload.change_input({"kind": "mqtt_release", "fallback_ready": True})
    _use_mqtt(files)
    monkeypatch.setattr(service, "is_shadow_mode", lambda: True)
    assert service.page()["mqtt_release"] is None
    with pytest.raises(ValueError, match="Shadow"):
        payload.change_input({"kind": "mqtt_release", "fallback_ready": True})
    assert _stored(files) == {}


def test_usage_statistics_consent(web, files, monkeypatch):
    saved: list = []
    monkeypatch.setattr(service, "set_consent", saved.append)
    monkeypatch.setattr(service, "is_kill_switch_off", lambda: False)
    payload.change_input({"kind": "usage_ping", "on": True})
    payload.change_input({"kind": "usage_ping", "on": False})
    monkeypatch.setattr(service, "is_kill_switch_off", lambda: True)
    assert service.page()["usage"]["disabled"] is True
    with pytest.raises(ValueError, match="EARNIE_USAGE_PING"):
        payload.change_input({"kind": "usage_ping", "on": True})
    assert saved == ["on", "off"]


def test_log_is_filtered_by_level(web, monkeypatch, tmp_path):
    path = tmp_path / "earnie.log"
    monkeypatch.setattr(service, "log_file", lambda: str(path))
    assert "nicht gefunden" in service.log({})["note"]
    path.write_text("a [DEBUG] x\nb [INFO] y\nTraceback\n", encoding="utf-8")
    assert service.log({"levels": "INFO,ERROR"}) == {
        "text": "b [INFO] y\nTraceback", "note": "Anzeige: 2 von 3 Zeilen (Level-Filter)."}
    assert service.log({"levels": "DEBUG,INFO"})["note"] is None
    with pytest.raises(ValueError, match="LAUT"):
        service.log({"levels": "LAUT"})


def test_restart_is_refused_when_earnie_would_not_come_up(web, files, monkeypatch):
    started: list = []
    monkeypatch.setattr(restart.threading, "Timer", lambda delay, run: type("T", (), {"start": lambda _s: started.append(run)})())
    monkeypatch.setattr(restart, "plan_for_active_config", lambda: None)
    monkeypatch.setattr(restart, "migration_blocks_normal_startup", lambda plan: True)
    monkeypatch.setattr(restart, "daemon_refuse_message", lambda plan: "Migration offen")
    with pytest.raises(ValueError, match="Migration offen"):
        payload.change_input({"kind": "restart"})
    assert started == []
    monkeypatch.setattr(restart, "migration_blocks_normal_startup", lambda plan: False)
    assert payload.change_input({"kind": "restart"})["restarting"] is True
    assert started == [restart._replace_process]


def test_restart_runs_the_same_command_and_keeps_the_process_id_except_on_windows(tmp_path):
    script = tmp_path / "again.py"
    script.write_text(
        "import os, sys\nsys.path.insert(0, sys.argv[1])\nprint(os.getpid(), sys.argv[2], flush=True)\n"
        "if os.environ.pop('FIRST', None):\n    from ui.web.restart import _replace_process\n    _replace_process()\n",
        encoding="utf-8",
    )
    import os

    done = subprocess.run([sys.executable, str(script), str(ROOT), "x y"], capture_output=True, text=True,
                          env={**os.environ, "FIRST": "1"}, timeout=60, check=True)
    (first_pid, first), (second_pid, second) = (line.split(" ", 1) for line in done.stdout.splitlines())
    assert first == second == "x y"
    assert os.name == "nt" or first_pid == second_pid


# --- backup and support --------------------------------------------------------------------


def _request(files: list, body: bytes, **fields) -> bytes:
    return json.dumps({**fields, "files": files}).encode() + b"\n" + body


def test_attachments_arrive_byte_for_byte():
    fields, found = backup._parse_request(_request([["a.png", 3], ["../x\\b.txt", 0], ["ü.txt", 2]], b"\n\x00zOK", title="T"))
    assert fields["title"] == "T"
    assert found == [("a.png", b"\n\x00z"), ("b.txt", b""), ("ü.txt", b"OK")]


@pytest.mark.parametrize("body", [
    b"", b"[]\n", b"{}\n", _request([["a", 5]], b"abc"), _request([["a", 1]], b"abc"),
    _request([["a", -1]], b""), _request([["a", True]], b"x"), _request(["a"], b""),
])
def test_incomplete_uploads_are_refused(body):
    with pytest.raises(ValueError):
        backup._parse_request(body)


def test_config_only_zip_holds_pack_and_attachments(web, monkeypatch):
    wanted: list = []
    monkeypatch.setattr(backup, "build_config_pack_bytes", lambda **kind: wanted.append(kind) or b"pack")
    name, data = backup.config_only_zip(_request([["a.txt", 1]], b"A"))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("earnie_config_pack.zip") == b"pack" and archive.read("anhänge/a.txt") == b"A"
    assert name.endswith(".zip") and wanted == [{"for_support": True}]


def test_full_package_is_built_without_charts_when_they_fail(web, monkeypatch, tmp_path):
    seen: dict = {}

    def save(**fields):
        seen.update(fields)
        path = tmp_path / "debug_dump_20261225_120000.zip"
        path.write_bytes(b"zip")
        return str(path)

    def broken():
        raise RuntimeError("Snapshot kaputt")

    monkeypatch.setattr(backup.support, "save_full_support_package", save)
    monkeypatch.setattr(backup, "load_live_display_snapshot", broken)
    answer = backup.full_package(_request([["a", 1]], b"A", title="T", symptom="S", full_history=True))
    assert seen == {"title": "T", "symptom": "S", "attachments": [("a", b"A")], "full_history": True}
    assert (answer["name"], answer["size"]) == ("debug_dump_20261225_120000.zip", 3)
    assert "Snapshot kaputt" in answer["note"]


def test_only_support_packages_can_be_downloaded(monkeypatch, tmp_path):
    folder = tmp_path / "dumps"
    folder.mkdir()
    monkeypatch.setattr(backup, "resolve_output_dir", lambda: str(folder))
    (folder / "debug_dump_20261225_120000.zip").write_bytes(b"x")
    (folder / "secret.txt").write_text("x")
    assert backup.package_path("debug_dump_20261225_120000.zip").read_bytes() == b"x"
    for name in ("", "secret.txt", "../dumps/debug_dump_20261225_120000.zip", "debug_dump_20261225_120001.zip",
                 "debug_dump_20261225_120000.zip\n"):
        with pytest.raises(ValueError):
            backup.package_path(name)


PACKAGE = "debug_dump_20261225_120000.zip"
SEND = {"kind": "support_send", "name": PACKAGE, "code": "ABCD-EFGH-JKLM", "consent": True}


@pytest.fixture
def uploads(web, monkeypatch, tmp_path):
    """A finished package and the started uploads as ``(job, code)``."""
    started: list = []

    def start(zip_path, *, code):
        started.append((UploadJob(zip_path), code))
        return started[-1][0]

    (tmp_path / PACKAGE).write_bytes(b"x")
    monkeypatch.setattr(backup, "resolve_output_dir", lambda: str(tmp_path))
    monkeypatch.setattr(backup, "_uploads", [])
    monkeypatch.setattr(backup, "upload_available", lambda: True)
    monkeypatch.setattr(backup, "start_upload", start)
    return started


def test_package_is_sent_once_with_progress_and_its_id(uploads, tmp_path):
    answer = payload.change_input(SEND)
    ((job, code),) = uploads
    assert (Path(job.zip_path).name, code) == (PACKAGE, "ABCD-EFGH-JKLM")
    assert answer["running"] and "verschlüsselt" in answer["progress"] and "ABCD" not in json.dumps(answer)
    job.share = 0.42
    assert backup.page()["upload"]["percent"] == 42 and "42 %" in backup.upload_state()["progress"]
    with pytest.raises(ValueError, match="gerade schon"):
        payload.change_input(SEND)
    job.receipt = UploadReceipt("the-id", "later", stored=False)
    job.done.set()
    state = backup.upload_state()
    assert state["sent"] == [PACKAGE] and not state["running"]
    assert [notice["kind"] for notice in state["notices"]] == ["success", "warning"]
    assert "the-id" in state["notices"][0]["text"]
    with pytest.raises(ValueError, match="schon gesendet"):
        payload.change_input(SEND)
    other = PACKAGE.replace("120000", "130000")
    (tmp_path / other).write_bytes(b"y")
    payload.change_input({**SEND, "name": other})
    uploads[1][0].done.set()
    with pytest.raises(ValueError, match="schon gesendet"):
        payload.change_input(SEND)
    assert len(uploads) == 2


def test_nothing_restarts_earnie_during_an_upload(web, files, monkeypatch):
    job = UploadJob("a.zip")
    monkeypatch.setattr("runtime_store.support_upload._started", [job])
    monkeypatch.setattr(service.ui_variant, "choose", lambda _variant: pytest.fail("switched"))
    for module in (pack, backend):
        monkeypatch.setattr(module, "run_script", lambda *_a, **_k: pytest.fail("written"))
    for action in (
        lambda: backend.run_job(b'{"job": "save_ha"}'), lambda: payload.change_input({"kind": "restart"}),
        lambda: payload.change_input({"kind": "switch_ui"}), lambda: pack.import_config(b"PK"),
    ):
        with pytest.raises(ValueError, match="Support-Paket gesendet"):
            action()
    job.done.set()
    restart.check_no_upload()


def test_a_failed_upload_says_why_and_can_be_repeated(uploads):
    payload.change_input(SEND)
    uploads[0][0].error = SupportUploadError("code_expired")
    uploads[0][0].done.set()
    state = backup.upload_state()
    assert not state["sent"] and state["name"] == PACKAGE and "abgelaufen" in state["notices"][0]["text"]
    assert payload.change_input(SEND)["running"] and len(uploads) == 2


@pytest.mark.parametrize(("change", "message"), [
    ({"code": ""}, "Bitte den Upload-Code"), ({"code": " "}, "Bitte den Upload-Code"), ({"consent": False}, "Zustimmung"), ({"consent": "ja"}, "Zustimmung"),
    ({"name": "../secret.zip"}, "gibt es nicht"), ({"name": None}, "name"), ({"code": 5}, "Upload-Code"),
])
def test_nothing_is_sent_with_incomplete_input(uploads, change, message):
    with pytest.raises(ValueError, match=message):
        payload.change_input({**SEND, **change})
    assert uploads == []


def test_without_a_key_there_is_no_form_and_nothing_is_sent(uploads, monkeypatch):
    monkeypatch.setattr(backup, "upload_available", lambda: False)
    assert backup.upload_state()["form"] is None
    with pytest.raises(ValueError, match="keine Support-Pakete"):
        payload.change_input(SEND)
    assert uploads == []


def test_the_last_upload_id_is_shown_and_a_damaged_list_is_named(uploads, tmp_path):
    assert backup.upload_state()["last"] is None
    log = tmp_path / "support_uploads.jsonl"
    log.write_text('{"sent_at": "2026-12-27T16:21:48", "file_name": "a.zip", "upload_id": "the-id"}\n', encoding="utf-8")
    assert "`the-id` (27.12.2026 16:21" in backup.upload_state()["last"]["text"]
    log.write_text("{", encoding="utf-8")
    assert backup.upload_state()["last"]["kind"] == "warning"


def test_import_runs_in_its_own_process_and_restarts_only_on_success(monkeypatch):
    restarts: list = []
    monkeypatch.setattr(pack, "restart_soon", lambda: restarts.append(1))
    with pytest.raises(ValueError, match="kein lesbares ZIP"):
        pack.import_config(b"no zip")

    def answer(code: int, text: bytes):
        monkeypatch.setattr(jobs.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, code, text, b"boom"))

    answer(1, b"")
    with pytest.raises(ValueError, match="abgebrochen"):
        pack.import_config(b"x")
    assert restarts == []
    answer(0, b'a log line\n{"written": ["config.json", "tariffs.json"]}\n')
    done = pack.import_config(b"x")
    assert done["message"].startswith("Importiert: 2 Datei(en).") and done["restarting"] and restarts == [1]


def test_contact_links_and_sponsor_choice(web, monkeypatch):
    links = payload.change_input({"kind": "contact", "type": "Bug", "topic": "Ä & B", "text": "x"})
    assert links["issue"].startswith("https://github.com/") and "%C3%84%20%26%20B" in links["issue"]
    assert links["mail"].startswith("mailto:")
    with pytest.raises(ValueError):
        payload.change_input({"kind": "contact", "type": "Lob"})
    saved: list = []
    monkeypatch.setattr(backup, "set_opt_out", saved.append)
    payload.change_input({"kind": "sponsor_opt_out", "on": True})
    assert saved == [True]


@pytest.fixture
def port():
    server = WebServer(0, "127.0.0.1")
    import threading

    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _ask(port: int, method: str, path: str, headers: dict | None = None, body: bytes | None = None):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    link.request(method, path, body, headers or {})
    answer = link.getresponse()
    return answer, answer.read()


def test_uploads_need_the_header_and_a_size_limit(port, monkeypatch):
    monkeypatch.setattr(pack, "import_config", lambda raw: {"got": len(raw)})
    big = b"x" * 100_000
    assert _ask(port, "POST", "/api/backup/import", body=big)[0].status == 403
    assert _ask(port, "POST", "/api/backup/import", {WRITE_HEADER: "1"}, big)[0].status == 200
    assert _ask(port, "POST", "/api/input", {WRITE_HEADER: "1"}, big)[0].status == 413
    too_big = {WRITE_HEADER: "1", "Content-Length": str(MAX_UPLOAD_BYTES + 1)}
    assert _ask(port, "POST", "/api/backup/import", too_big)[0].status == 413


def test_files_are_sent_as_downloads(port, monkeypatch, tmp_path):
    monkeypatch.setattr(pack, "config_zip", lambda: ("earnie_config_1.zip", b"PK"))
    answer, body = _ask(port, "GET", "/api/backup/config.zip")
    assert body == b"PK" and answer.headers["Content-Disposition"] == 'attachment; filename="earnie_config_1.zip"'
    path = tmp_path / "debug_dump_20261225_120000.zip"
    path.write_bytes(b"PK2")
    monkeypatch.setattr(backup, "package_path", lambda name: path)
    assert _ask(port, "GET", "/api/support/package?name=x")[1] == b"PK2"

    def broken():
        raise OSError("Platte voll")

    monkeypatch.setattr(pack, "config_zip", broken)
    assert _ask(port, "GET", "/api/backup/config.zip")[0].status == 422
