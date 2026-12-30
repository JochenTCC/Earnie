"""Encrypted upload of a support package (``docs/workflow/support-upload.md``)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from runtime_store.install_identity import install_id, signed_headers
from runtime_store.server_endpoints import url_for
from version import __version__

PATH_CHECK = "/support/v1/check"
PATH_UPLOADS = "/support/v1/uploads"
KIND_DUMP = "dump"
CONSENT_TEXT_VERSION = 1
BUNDLED_PUBKEY = Path(__file__).resolve().parents[1] / "share" / "support" / "upload_pubkey.pem"

MAGIC = b"EARNSUP1"
SENT_LOG = "support_uploads.jsonl"
INFO = b"earnie-support-upload/v1"
CHUNK_BYTES = 1024 * 1024
TIMEOUT_SEC = (10, 120)
_REFUSALS_AFTER_CHECK = frozenset(
    {"closed", "code_expired", "consent_version", "install_limit", "install_revoked", "rate_limited", "storage_full"}
)

logger = logging.getLogger(__name__)

Progress = Callable[[float], None]


class SupportUploadError(RuntimeError):
    """Failed upload; ``code`` is a reason of the contract or of the transport."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class UploadReceipt:
    upload_id: str
    server_delete_after: str
    stored: bool = True


def upload_available() -> bool:
    """True when this Earnie version carries the public key for uploads."""
    return BUNDLED_PUBKEY.is_file()


def load_public_key(path: Path) -> X25519PublicKey:
    """X25519 public key of a PEM file."""
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, X25519PublicKey):
        raise ValueError(f"{path}: not an X25519 public key")
    return key


def _raw(key: X25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def encrypt_file(source: BinaryIO, target: BinaryIO, *, file_name: str, recipient: X25519PublicKey) -> str:
    """Write the encrypted file to ``target``; returns the SHA-256 of what was written."""
    own = X25519PrivateKey.generate()
    ephemeral = _raw(own.public_key())
    key = HKDF(hashes.SHA256(), 32, ephemeral + _raw(recipient), INFO).derive(own.exchange(recipient))
    aead = AESGCM(key)
    digest = hashlib.sha256()

    def write(data: bytes) -> None:
        digest.update(data)
        target.write(data)

    write(MAGIC + ephemeral)
    name = file_name.encode("utf-8")
    head = len(name).to_bytes(2, "big") + name
    block = head + source.read(CHUNK_BYTES - len(head))
    number = 0
    while True:
        following = source.read(CHUNK_BYTES)
        last = b"\x00" if following else b"\x01"
        write(aead.encrypt(number.to_bytes(11, "big") + last, block, None))
        if not following:
            return digest.hexdigest()
        block = following
        number += 1


class _ProgressBody:
    def __init__(self, handle: BinaryIO, size: int, progress: Progress) -> None:
        self._handle = handle
        self._size = size
        self._sent = 0
        self._progress = progress

    @property
    def complete(self) -> bool:
        return self._sent >= self._size

    def __len__(self) -> int:
        return self._size

    def __iter__(self) -> Iterator[bytes]:
        while block := self.read(64 * 1024):
            yield block

    def read(self, size: int = -1) -> bytes:
        block = self._handle.read(size)
        self._sent += len(block)
        self._progress(self._sent / self._size)
        return block


def _post(url: str, headers: dict[str, str], body: _ProgressBody | None, expected: int) -> dict[str, object]:
    try:
        response = requests.post(url, headers=headers, data=body, timeout=TIMEOUT_SEC, allow_redirects=False)
    except requests.exceptions.SSLError as exc:
        logger.error("Support-Upload: TLS error: %s", exc)
        code = "certificate" if "CERTIFICATE_VERIFY_FAILED" in str(exc) else "offline"
        raise SupportUploadError(code) from exc
    except requests.RequestException as exc:
        logger.warning("Support-Upload: transport failed: %s", exc)
        raise SupportUploadError("offline") from exc
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if response.status_code == expected and isinstance(answer, dict):
        return answer
    code = answer.get("error") if isinstance(answer, dict) else None
    raise SupportUploadError(str(code or f"http_{response.status_code}"))


def post_signed(url: str, path: str, headers: dict[str, str]) -> dict[str, object]:
    """POST without a body, signed with the key of this installation; raises ``SupportUploadError``."""
    return _post(url, signed_headers(path, headers), None, 200)


def _with_credential(path: str, headers: dict[str, str], code: str) -> dict[str, str]:
    if code:
        return {**headers, "X-Earnie-Upload-Code": code}
    return signed_headers(path, headers)


def _check(url: str, code: str, size: int) -> None:
    headers = {"X-Earnie-Size": str(size), "X-Earnie-Consent-Version": str(CONSENT_TEXT_VERSION)}
    _post(url, _with_credential(PATH_CHECK, headers, code), None, 200)


def _reason_of_lost_upload(check_url: str, code: str, size: int, *, body_sent: bool) -> str:
    try:
        _check(check_url, code, size)
    except SupportUploadError as exc:
        if exc.code == "consent_version" or (not body_sent and exc.code in _REFUSALS_AFTER_CHECK):
            return exc.code
    return "unconfirmed" if body_sent else "incomplete"


def send_support_package(
    zip_path: str | Path,
    *,
    code: str = "",
    progress: Progress,
    public_key_path: Path | None = None,
    base_url: str | None = None,
) -> UploadReceipt:
    """Encrypt and upload a support package, by ``code`` or as registered installation; raises ``SupportUploadError``."""
    path = Path(zip_path)
    code = code.strip()
    if not (code or install_id()) or not code.isascii() or not code.isprintable():
        raise SupportUploadError("code_invalid")
    recipient = load_public_key(public_key_path or BUNDLED_PUBKEY)
    check_url, upload_url = (
        url_for(route) if base_url is None else base_url + route for route in (PATH_CHECK, PATH_UPLOADS)
    )
    with tempfile.TemporaryFile(dir=path.parent) as sealed:
        with path.open("rb") as source:
            sha256 = encrypt_file(source, sealed, file_name=path.name, recipient=recipient)
        size = sealed.seek(0, os.SEEK_END)
        sealed.seek(0)
        _check(check_url, code, size)
        headers = {
            "Content-Type": "application/octet-stream",
            "X-Earnie-Size": str(size),
            "X-Earnie-Kind": KIND_DUMP,
            "X-Earnie-Sha256": sha256,
            "X-Earnie-Client-Version": __version__,
            "X-Earnie-Consent-Version": str(CONSENT_TEXT_VERSION),
        }
        body = _ProgressBody(sealed, size, progress)
        try:
            answer = _post(upload_url, _with_credential(PATH_UPLOADS, headers, code), body, 201)
        except SupportUploadError as exc:
            if exc.code not in ("offline", "http_502"):
                raise
            reason = _reason_of_lost_upload(check_url, code, size, body_sent=body.complete)
            raise SupportUploadError(reason) from exc
    if not {"upload_id", "server_delete_after"} <= answer.keys():
        raise SupportUploadError("unconfirmed")
    upload_id = str(answer["upload_id"])
    return UploadReceipt(upload_id, str(answer["server_delete_after"]), stored=_remember_sent(path, upload_id))


def _remember_sent(path: Path, upload_id: str) -> bool:
    log = path.parent / SENT_LOG
    row = {
        "sent_at": datetime.now().isoformat(timespec="seconds"),
        "file_name": path.name,
        "upload_id": upload_id,
    }
    try:
        torn = log.exists() and not log.read_bytes().endswith(b"\n")
        with log.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(("\n" if torn else "") + json.dumps(row) + "\n")
    except OSError as exc:
        logger.warning("Support-Paket gesendet, Upload-ID %s, nicht gespeichert: %s", upload_id, exc)
        return False
    return True


def last_sent(folder: str | Path) -> dict[str, str] | None:
    """The latest stored package sent from ``folder`` (``sent_at``, ``file_name``, ``upload_id``), else ``None``."""
    log = Path(folder) / SENT_LOG
    if not log.is_file():
        return None
    lines = log.read_text(encoding="utf-8").splitlines()
    return json.loads(lines[-1]) if lines else None


@dataclass
class UploadJob:
    """One upload in a background thread."""

    zip_path: str
    share: float = 0.0
    receipt: UploadReceipt | None = None
    error: Exception | None = None
    register_code: str | None = None
    registered: bool = False
    refusal_applied: bool = False
    done: threading.Event = field(default_factory=threading.Event)

    def _report(self, share: float) -> None:
        self.share = share

    def _run(self, code: str) -> None:
        try:
            self.receipt = send_support_package(self.zip_path, code=code, progress=self._report)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Support-Upload fehlgeschlagen: %s", exc, exc_info=not isinstance(exc, SupportUploadError))
            self.error = exc
        finally:
            self.done.set()


def start_upload(zip_path: str, *, code: str) -> UploadJob:
    """Start sending a support package; the returned job carries progress and result."""
    job = UploadJob(zip_path)
    threading.Thread(target=job._run, args=(code,), name="support-upload", daemon=True).start()
    return job
