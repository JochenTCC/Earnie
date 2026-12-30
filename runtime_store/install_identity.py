"""Key pair of this installation: its identity and the signature of its requests (``docs/workflow/support-upload.md``)."""
from __future__ import annotations

import base64
import hashlib
import os
import threading
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from runtime_store.persist_paths import runtime_path

KEY_FILENAME = "earnie_install_key.pem"
SIGNED_HEADERS = ("X-Earnie-Size", "X-Earnie-Sha256", "X-Earnie-Kind", "X-Earnie-Consent-Version")
_create_lock = threading.Lock()


def key_path() -> Path:
    """File with the private key; exists only after the first registration."""
    return Path(runtime_path(KEY_FILENAME))


def _load_key() -> Ed25519PrivateKey | None:
    try:
        pem = key_path().read_bytes()
    except FileNotFoundError:
        return None
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"{key_path()}: not an Ed25519 key")
    return key


def _create_key() -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    target = key_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".tmp")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
        handle.write(pem)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(part, target)
    return key


def ensure_install_key() -> str:
    """Create the key when there is none; returns the installation ID."""
    with _create_lock:
        return _id_of(_load_key() or _create_key())


def _public_bytes(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _id_of(key: Ed25519PrivateKey) -> str:
    return hashlib.sha256(_public_bytes(key)).hexdigest()


def install_id() -> str:
    """64 hex digits, or an empty string when this installation has no key yet."""
    key = _load_key()
    return _id_of(key) if key is not None else ""


def signed_headers(path: str, headers: Mapping[str, str], *, now: datetime | None = None) -> dict[str, str]:
    """``headers`` plus key, time and signature for a request to ``path``."""
    key = _load_key()
    if key is None:
        raise ValueError("this installation has no key")
    moment = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = ["earnie-install/v1", path, moment, *(headers.get(name) or "-" for name in SIGNED_HEADERS)]
    return {
        **headers,
        "X-Earnie-Install-Key": base64.b64encode(_public_bytes(key)).decode("ascii"),
        "X-Earnie-Install-Time": moment,
        "X-Earnie-Install-Signature": base64.b64encode(key.sign("\n".join(lines).encode("utf-8"))).decode("ascii"),
    }
