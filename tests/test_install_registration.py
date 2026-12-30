"""Key of the installation, registration and uploads without a code."""
from __future__ import annotations

import base64
import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from runtime_store import install_registration as registration
from runtime_store.debug_dump_archive import _OPTIONAL_RUNTIME
from runtime_store.install_identity import KEY_FILENAME, ensure_install_key, install_id, key_path, signed_headers
from runtime_store.registry_entitlement import build_entitlement_ed25519, registry_status
from runtime_store.support_upload import SupportUploadError, send_support_package

REGISTER = "/support/v1/registration"
STATUS = "/support/v1/registration/status"
CHECK = "/support/v1/check"
UPLOADS = "/support/v1/uploads"


@pytest.fixture(autouse=True)
def runtime(tmp_path, monkeypatch):
    folder = tmp_path / "runtime"
    folder.mkdir()
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(folder))
    return folder


@pytest.fixture
def registry(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    path = tmp_path / "registry_pub.pem"
    path.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setenv("EARNIE_REGISTRY_PUBLIC_KEY_PATH", str(path))
    return key


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.server.seen.append((self.path, self.headers))
            status, document = self.server.answers[self.path]
            body = json.dumps(document).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.seen, httpd.answers = [], {}
    httpd.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    thread.join()
    httpd.server_close()


def _verify(path, headers):
    values = [headers.get(f"X-Earnie-{name}") or "-" for name in ("Size", "Sha256", "Kind", "Consent-Version")]
    text = "\n".join(["earnie-install/v1", path, headers["X-Earnie-Install-Time"], *values])
    public = base64.b64decode(headers["X-Earnie-Install-Key"])
    Ed25519PublicKey.from_public_bytes(public).verify(
        base64.b64decode(headers["X-Earnie-Install-Signature"]), text.encode())
    return hashlib.sha256(public).hexdigest()


def _answer(status, entitlement=None):
    return 200, {"install_id": install_id(), "status": status, "entitlement": entitlement}


def test_the_key_is_created_once_and_only_on_request(runtime):
    assert install_id() == "" and registry_status().status == "unbound"
    assert not key_path().exists()
    first = ensure_install_key()
    assert len(first) == 64 and ensure_install_key() == install_id() == first
    assert [path.name for path in runtime.iterdir()] == [KEY_FILENAME]


def test_two_installations_have_different_ids(tmp_path, monkeypatch):
    first = ensure_install_key()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(other))
    assert ensure_install_key() != first


def test_the_key_is_not_part_of_a_support_package():
    assert KEY_FILENAME not in _OPTIONAL_RUNTIME


def test_a_damaged_key_is_reported_and_never_replaced():
    key_path().write_text("broken", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_install_key()
    assert key_path().read_text(encoding="utf-8") == "broken"
    assert registry_status().status == "invalid_sig"


def test_an_entitlement_for_containers_without_id_is_no_longer_valid(registry):
    """Every container had the hash of an empty text as fingerprint; one file was valid everywhere."""
    old = build_entitlement_ed25519(fingerprint=hashlib.sha256(b"").hexdigest(), private_key=registry)
    path = key_path().with_name("earnie_registry.json")
    path.write_text(json.dumps(old), encoding="utf-8")
    assert registry_status().status == "mismatch"
    ensure_install_key()
    assert registry_status().status == "mismatch"


def test_the_signed_text_is_the_one_of_the_contract():
    ensure_install_key()
    now = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    headers = signed_headers(CHECK, {"X-Earnie-Size": "5", "X-Earnie-Consent-Version": "1"}, now=now)
    assert headers["X-Earnie-Install-Time"] == "2026-12-30T10:00:00Z"
    assert _verify(CHECK, headers) == install_id()


def test_request_then_approval(server, registry):
    ensure_install_key()
    server.answers[REGISTER] = _answer("requested")
    assert registration.register(code=" ABCD ", base_url=server.url) == "requested"
    path, headers = server.seen[0]
    assert _verify(path, headers) == install_id()
    assert headers["X-Earnie-Upload-Code"] == "ABCD" and headers["X-Earnie-Consent-Version"] == "1"
    assert registration.registration_state() == "requested"
    server.answers[STATUS] = _answer("approved", build_entitlement_ed25519(fingerprint=install_id(), private_key=registry))
    assert registration.refresh(base_url=server.url) == "approved"
    assert registration.registration_state() == "approved" and registry_status().status == "valid"


def test_a_foreign_entitlement_is_not_stored(server, registry):
    ensure_install_key()
    foreign = build_entitlement_ed25519(fingerprint="0" * 64, private_key=registry)
    server.answers[STATUS] = _answer("approved", foreign)
    with pytest.raises(SupportUploadError, match="entitlement"):
        registration.refresh(base_url=server.url)
    assert registry_status().status == "unbound"


def test_a_revoked_registration_ends_the_entitlement(server, registry):
    ensure_install_key()
    server.answers[STATUS] = _answer("approved", build_entitlement_ed25519(fingerprint=install_id(), private_key=registry))
    registration.refresh(base_url=server.url)
    server.answers[STATUS] = _answer("revoked")
    assert registration.refresh(base_url=server.url) == "revoked"
    assert registration.registration_state() == "revoked" and registry_status().status == "unbound"


@pytest.mark.parametrize(("code", "state"), [
    ("install_unknown", "none"), ("install_revoked", "revoked"), ("offline", "approved")])
def test_a_refusal_ends_an_approved_registration(server, registry, code, state):
    ensure_install_key()
    server.answers[STATUS] = _answer("approved", build_entitlement_ed25519(fingerprint=install_id(), private_key=registry))
    registration.refresh(base_url=server.url)
    server.answers[STATUS] = (403, {"error": code})
    with pytest.raises(SupportUploadError):
        registration.refresh(base_url=server.url)
    assert registration.registration_state() == state
    kept = key_path().with_name("earnie_registry.json.invalid")
    assert kept.exists() is (state != "approved")


def test_a_request_the_server_forgot_can_be_repeated(server):
    ensure_install_key()
    server.answers[REGISTER] = _answer("requested")
    registration.register(base_url=server.url)
    server.answers[STATUS] = (403, {"error": "install_unknown"})
    with pytest.raises(SupportUploadError):
        registration.refresh(base_url=server.url)
    assert registration.registration_state() == "none"


def test_an_open_request_is_asked_for_every_15_minutes(server, monkeypatch):
    asked = threading.Event()
    monkeypatch.setattr(registration, "refresh", asked.set)
    assert registration.poll_if_due() is False
    ensure_install_key()
    server.answers[REGISTER] = _answer("requested")
    registration.register(base_url=server.url)
    assert registration.poll_if_due() is False
    state_file = key_path().with_name(registration.STATE_FILENAME)
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["checked_at"] = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
    state_file.write_text(json.dumps(state), encoding="utf-8")
    assert registration.poll_if_due() is True
    assert asked.wait(5)
    assert registration.poll_if_due() is False


def test_an_upload_without_a_code_is_signed(server, tmp_path):
    ensure_install_key()
    public = X25519PrivateKey.generate().public_key()
    (tmp_path / "pub.pem").write_bytes(public.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    package = tmp_path / "a.zip"
    package.write_bytes(b"PK" + bytes(1000))
    server.answers[CHECK] = (200, {})
    server.answers[UPLOADS] = (201, {"upload_id": "20261230-100000-1a2b3c4d", "server_delete_after": "x"})
    send_support_package(
        package, progress=lambda _share: None, public_key_path=tmp_path / "pub.pem", base_url=server.url)
    assert [path for path, _ in server.seen] == [CHECK, UPLOADS]
    for path, headers in server.seen:
        assert _verify(path, headers) == install_id()
        assert "X-Earnie-Upload-Code" not in headers
    assert server.seen[1][1]["X-Earnie-Size"] == server.seen[1][1]["Content-Length"]
