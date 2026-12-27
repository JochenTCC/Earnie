"""Encrypted upload of a support package (``docs/workflow/support-upload.md``)."""
from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from runtime_store.server_endpoints import url_for
from version import __version__

PATH_CHECK = "/support/v1/check"
PATH_UPLOADS = "/support/v1/uploads"
KIND_DUMP = "dump"
CONSENT_TEXT_VERSION = 1
BUNDLED_PUBKEY = Path(__file__).resolve().parents[1] / "share" / "support" / "upload_pubkey.pem"

MAGIC = b"EARNSUP1"
INFO = b"earnie-support-upload/v1"
CHUNK_BYTES = 1024 * 1024
TIMEOUT_SEC = (10, 120)

Progress = Callable[[float], None]


class SupportUploadError(RuntimeError):
    """Failed upload; ``code`` is a reason of the contract, ``offline`` or ``http_<status>``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class UploadReceipt:
    upload_id: str
    server_delete_after: str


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
    except requests.RequestException as exc:
        raise SupportUploadError("offline") from exc
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if response.status_code == expected and isinstance(answer, dict):
        return answer
    code = answer.get("error") if isinstance(answer, dict) else None
    raise SupportUploadError(str(code or f"http_{response.status_code}"))


def send_support_package(
    zip_path: str | Path,
    *,
    code: str,
    progress: Progress,
    public_key_path: Path | None = None,
    base_url: str | None = None,
) -> UploadReceipt:
    """Encrypt and upload a support package; raises ``SupportUploadError`` when it is refused."""
    path = Path(zip_path)
    code = code.strip()
    if not code or not code.isascii() or not code.isprintable():
        raise SupportUploadError("code_invalid")
    recipient = load_public_key(public_key_path or BUNDLED_PUBKEY)
    check_url, upload_url = (
        url_for(route) if base_url is None else base_url + route for route in (PATH_CHECK, PATH_UPLOADS)
    )
    with tempfile.TemporaryFile() as sealed:
        with path.open("rb") as source:
            sha256 = encrypt_file(source, sealed, file_name=path.name, recipient=recipient)
        size = sealed.seek(0, os.SEEK_END)
        sealed.seek(0)
        _post(check_url, {"X-Earnie-Upload-Code": code, "X-Earnie-Size": str(size)}, None, 200)
        headers = {
            "Content-Type": "application/octet-stream",
            "X-Earnie-Upload-Code": code,
            "X-Earnie-Kind": KIND_DUMP,
            "X-Earnie-Sha256": sha256,
            "X-Earnie-Client-Version": __version__,
            "X-Earnie-Consent-Version": str(CONSENT_TEXT_VERSION),
        }
        answer = _post(upload_url, headers, _ProgressBody(sealed, size, progress), 201)
    return UploadReceipt(str(answer["upload_id"]), str(answer["server_delete_after"]))
