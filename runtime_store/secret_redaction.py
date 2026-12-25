"""Remove secrets from config documents before they leave the machine (support packages)."""
from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "<entfernt>"
UNREADABLE = "<nicht lesbar, Inhalt entfernt>"
_SECRET_MARKERS = ("password", "passwort", "token", "secret", "api_key", "apikey")
_SECRET_KEYS = frozenset({"username", "user", "benutzer", "login"})
# User info of a URL: ``http://user:password@host`` (up to the last ``@`` before the path).
_URL_USER_INFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)[^\s/?#]+@")


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return lowered in _SECRET_KEYS or any(marker in lowered for marker in _SECRET_MARKERS)


def redact_secrets(value: Any) -> Any:
    """Copy of ``value`` without secrets.

    Every non-empty string under a secret-looking key is replaced, and the user info of a
    URL in any other string.
    """
    if isinstance(value, dict):
        out: dict = {}
        for key, item in value.items():
            if _is_secret_key(key) and isinstance(item, str) and item:
                out[key] = REDACTED
            else:
                out[key] = redact_secrets(item)
        return out
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        return _URL_USER_INFO.sub(rf"\g<scheme>{REDACTED}@", value)
    return value


def redact_file_text(name: str, text: str) -> str:
    """Text of the config file ``name`` without secrets; unchanged when it holds none.

    Only ``.json`` files carry secrets. One that cannot be parsed cannot be checked either:
    its content is replaced.
    """
    if not name.endswith(".json"):
        return text
    try:
        doc = json.loads(text.removeprefix("\ufeff"))
    except json.JSONDecodeError:
        return json.dumps(UNREADABLE, ensure_ascii=False)
    redacted = redact_secrets(doc)
    if redacted == doc:
        return text
    return json.dumps(redacted, indent=4, ensure_ascii=False) + "\n"
