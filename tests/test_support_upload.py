"""Encrypted upload of a support package: envelope, contract with the server, refusals."""
from __future__ import annotations

import hashlib
import io
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from runtime_store import support_upload
from runtime_store.support_upload import (
    SupportUploadError,
    encrypt_file,
    last_sent,
    load_public_key,
    send_support_package,
)
from ui.registration import REGISTRATION_TEXT
from ui.support_upload import CONSENT_TEXT
from ui.support_upload_errors import _ERROR_TEXTS, error_text

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "docs" / "workflow" / "support-upload.md"
_RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _open(sealed: bytes, key: X25519PrivateKey) -> tuple[str, bytes, int]:
    assert sealed[:8] == b"EARNSUP1"
    ephemeral, rest = sealed[8:40], sealed[40:]
    salt = ephemeral + key.public_key().public_bytes(*_RAW)
    shared = key.exchange(X25519PublicKey.from_public_bytes(ephemeral))
    aead = AESGCM(HKDF(hashes.SHA256(), 32, salt, b"earnie-support-upload/v1").derive(shared))
    chunks = [rest[i : i + 2**20 + 16] for i in range(0, len(rest), 2**20 + 16)]
    plain = b"".join(
        aead.decrypt(number.to_bytes(11, "big") + bytes([number == len(chunks) - 1]), chunk, None)
        for number, chunk in enumerate(chunks)
    )
    length = int.from_bytes(plain[:2], "big")
    return plain[2 : 2 + length].decode("utf-8"), plain[2 + length :], len(chunks)


@pytest.mark.parametrize(
    ("size", "chunks"), [(0, 1), (10, 1), (2**20 - 8, 1), (2**20 - 7, 2), (2**21 + 5, 3)]
)
def test_encrypt_file_follows_the_contract(size, chunks):
    key = X25519PrivateKey.generate()
    data = bytes(index % 251 for index in range(1000)) * (size // 1000 + 1)
    target = io.BytesIO()
    digest = encrypt_file(io.BytesIO(data[:size]), target, file_name="ä.zip", recipient=key.public_key())
    assert digest == hashlib.sha256(target.getvalue()).hexdigest()
    assert _open(target.getvalue(), key) == ("ä.zip", data[:size], chunks)


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):  # noqa: N802
            if self.path == "/support/v1/uploads" and self.server.drop:
                self.server.drop(self)
                return
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.server.seen.append((self.path, dict(self.headers), body))
            status, answer = self.server.answers[self.path]
            payload = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.seen = []
    httpd.drop = None
    httpd.answers = {
        "/support/v1/check": (200, {"uploads_left": 1}),
        "/support/v1/uploads": (201, {"upload_id": "20261227-100000-1a2b3c4d", "server_delete_after": "2027-01-03T09:00:00Z"}),
    }
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    thread.join()
    httpd.server_close()


@pytest.fixture
def package(tmp_path):
    path = tmp_path / "debug_dump_20261227_100000.zip"
    path.write_bytes(b"PK" + bytes(300_000))
    return path


@pytest.fixture
def key(tmp_path):
    private = X25519PrivateKey.generate()
    pem = private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (tmp_path / "pub.pem").write_bytes(pem)
    return private


def _send(server, package, progress=lambda _share: None, code=" ABCD-EFGH-JKLM "):
    return send_support_package(
        package,
        code=code,
        progress=progress,
        public_key_path=package.parent / "pub.pem",
        base_url=f"http://127.0.0.1:{server.server_address[1]}",
    )


def test_send_checks_the_code_first_and_sends_only_the_encrypted_file(server, package, key):
    shares = []
    receipt = _send(server, package, shares.append)
    assert receipt.upload_id == "20261227-100000-1a2b3c4d"
    (check_path, check, _), (path, headers, body) = server.seen
    assert (check_path, path) == ("/support/v1/check", "/support/v1/uploads")
    assert check["X-Earnie-Consent-Version"] == "1"
    assert check["X-Earnie-Size"] == headers["Content-Length"] == str(len(body))
    assert headers["X-Earnie-Upload-Code"] == "ABCD-EFGH-JKLM"
    assert headers["X-Earnie-Kind"] == "dump"
    assert headers["X-Earnie-Consent-Version"] == "1"
    assert headers["X-Earnie-Sha256"] == hashlib.sha256(body).hexdigest()
    assert package.name.encode() not in body
    assert _open(body, key)[:2] == (package.name, package.read_bytes())
    assert shares == sorted(shares) and shares[-1] == 1.0


@pytest.mark.parametrize(
    ("route", "answer", "code"),
    [
        ("/support/v1/check", (403, {"error": "code_expired"}), "code_expired"),
        ("/support/v1/uploads", (400, {"error": "checksum"}), "checksum"),
        ("/support/v1/uploads", (413, b""), "http_413"),
        ("/support/v1/uploads", (302, b""), "http_302"),
        ("/support/v1/check", (200, b"<html>"), "http_200"),
    ],
)
def test_a_refusal_is_reported(server, package, key, route, answer, code):
    server.answers[route] = answer
    with pytest.raises(SupportUploadError) as raised:
        _send(server, package)
    assert raised.value.code == code
    assert len(server.seen) == (1 if route.endswith("check") else 2)


def test_an_unreachable_server_is_reported(package, key):
    with pytest.raises(SupportUploadError) as raised:
        send_support_package(
            package, code="X", progress=lambda _share: None,
            public_key_path=package.parent / "pub.pem", base_url="http://127.0.0.1:1",
        )
    assert raised.value.code == "offline"


@pytest.mark.parametrize(
    ("later_check", "read_body", "code"),
    [
        ((400, {"error": "consent_version"}), False, "consent_version"),
        ((429, {"error": "rate_limited"}), False, "rate_limited"),
        ((200, {}), False, "incomplete"),
        ((200, {}), True, "unconfirmed"),
        ((403, {"error": "code_exhausted"}), True, "unconfirmed"),
        ((429, {"error": "rate_limited"}), True, "unconfirmed"),
        ((503, {"error": "storage_full"}), True, "unconfirmed"),
        ((400, {"error": "consent_version"}), True, "consent_version"),
    ],
)
def test_a_lost_connection_during_the_upload_names_the_reason(server, package, key, monkeypatch, later_check, read_body, code):
    package.write_bytes(bytes(8_000_000))

    def drop(handler):
        if read_body:
            handler.rfile.read(int(handler.headers["Content-Length"]))
        handler.server.answers["/support/v1/check"] = later_check
        handler.connection.shutdown(socket.SHUT_RDWR)
        handler.close_connection = True

    server.drop = drop
    with pytest.raises(SupportUploadError) as raised:
        _send(server, package)
    assert raised.value.code == code


def test_a_bad_gateway_is_asked_for_its_reason(server, package, key):
    def refuse(handler):
        handler.rfile.read(int(handler.headers["Content-Length"]))
        handler.server.answers["/support/v1/check"] = (400, {"error": "consent_version"})
        handler.send_response(502)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    server.drop = refuse
    with pytest.raises(SupportUploadError, match="consent_version"):
        _send(server, package)


def test_an_answer_without_an_id_is_unconfirmed(server, package, key):
    server.answers["/support/v1/uploads"] = (201, {"ok": True})
    with pytest.raises(SupportUploadError, match="unconfirmed"):
        _send(server, package)


def test_a_certificate_error_is_named_and_logged(package, key, monkeypatch, caplog):
    def fail(*_args, **_kwargs):
        raise requests.exceptions.SSLError("[SSL: CERTIFICATE_VERIFY_FAILED] not yet valid")

    monkeypatch.setattr(support_upload.requests, "post", fail)
    with pytest.raises(SupportUploadError, match="certificate"):
        send_support_package(package, code="X", progress=lambda _share: None, public_key_path=package.parent / "pub.pem")
    assert "not yet valid" in caplog.text


def test_a_broken_tls_connection_is_no_certificate_error(package, key, monkeypatch):
    monkeypatch.setattr(support_upload, "_check", lambda *_args: None)

    def fail(*_args, **_kwargs):
        raise requests.exceptions.SSLError("EOF occurred in violation of protocol")

    monkeypatch.setattr(support_upload.requests, "post", fail)
    with pytest.raises(SupportUploadError, match="incomplete"):
        send_support_package(package, code="X", progress=lambda _share: None, public_key_path=package.parent / "pub.pem")


def test_the_upload_id_is_kept_on_disk(server, package, key):
    assert last_sent(package.parent) is None
    _send(server, package)
    server.answers["/support/v1/uploads"] = (201, {"upload_id": "second", "server_delete_after": "x"})
    _send(server, package)
    sent = last_sent(package.parent)
    assert (sent["upload_id"], sent["file_name"]) == ("second", package.name)
    assert len((package.parent / support_upload.SENT_LOG).read_text(encoding="utf-8").splitlines()) == 2


def test_a_torn_line_does_not_swallow_the_next_id(server, package, key):
    (package.parent / support_upload.SENT_LOG).write_text('{"sent_at": "2026-12-2', encoding="utf-8")
    receipt = _send(server, package)
    assert last_sent(package.parent)["upload_id"] == receipt.upload_id


def test_an_id_that_cannot_be_stored_is_marked(server, package, key, caplog):
    assert _send(server, package).stored is True
    (package.parent / support_upload.SENT_LOG).unlink()
    (package.parent / support_upload.SENT_LOG).mkdir()
    receipt = _send(server, package)
    assert receipt.stored is False
    assert receipt.upload_id in caplog.text


def test_the_encrypted_copy_stays_on_the_disk_of_the_package(server, package, key, monkeypatch):
    folders = []
    real = support_upload.tempfile.TemporaryFile

    def temporary(*args, **kwargs):
        folders.append(kwargs.get("dir"))
        return real(*args, **kwargs)

    monkeypatch.setattr(support_upload.tempfile, "TemporaryFile", temporary)
    _send(server, package)
    assert folders == [package.parent]
    assert sorted(path.name for path in package.parent.iterdir()) == [package.name, "pub.pem", support_upload.SENT_LOG]


def test_a_job_keeps_result_or_error(monkeypatch):
    receipt = support_upload.UploadReceipt("id", "later")
    monkeypatch.setattr(support_upload, "send_support_package", lambda _path, *, code, progress: progress(1.0) or receipt)
    job = support_upload.start_upload("a.zip", code="X")
    assert job.done.wait(5) and (job.receipt, job.error, job.share) == (receipt, None, 1.0)

    def fail(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(support_upload, "send_support_package", fail)
    job = support_upload.start_upload("a.zip", code="X")
    assert job.done.wait(5) and job.receipt is None and str(job.error) == "boom"


@pytest.mark.parametrize("code", ["", "  ", "ÄBC", "A\nB"])
def test_a_code_that_cannot_be_sent_is_invalid(server, package, key, code):
    with pytest.raises(SupportUploadError, match="code_invalid"):
        _send(server, package, code=code)
    assert server.seen == []


def test_another_key_type_is_refused(tmp_path):
    pem = Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    (tmp_path / "ed.pem").write_bytes(pem)
    with pytest.raises(ValueError, match="X25519"):
        load_public_key(tmp_path / "ed.pem")


def test_a_bundled_key_is_valid():
    if support_upload.upload_available():
        load_public_key(support_upload.BUNDLED_PUBKEY)


def test_contract_names_the_consent_text_and_every_refusal():
    contract = CONTRACT.read_text(encoding="utf-8")
    assert CONSENT_TEXT in contract
    assert f"Consent text, version {support_upload.CONSENT_TEXT_VERSION}" in contract
    for code in _ERROR_TEXTS.keys() - {"offline", "http_413", "unconfirmed", "certificate", "entitlement"}:
        assert f"`{code}`" in contract
    assert "bad_request" in error_text("bad_request")
