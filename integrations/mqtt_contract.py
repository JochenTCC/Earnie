"""Topics and payloads of the MQTT backend, contract version 1."""
from __future__ import annotations

import math
import re

from ehal.qualified_ids import field_kind, is_digital_id
from runtime_store.ehal_push_inbox import MAX_RAW_LEN, READY_BY_KIND

CONTRACT_VERSION = 1
ONLINE = "online"
OFFLINE = "offline"
REQUEST_VALUE = "1"
NO_REQUEST_VALUE = "0"

_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def status_topic(base: str) -> str:
    return f"{base}/status"


def info_topic(base: str) -> str:
    return f"{base}/info"


def telemetry_topic(base: str, ehal_id: str) -> str:
    return f"{base}/telemetry/{ehal_id}"


def telemetry_filter(base: str) -> str:
    return f"{base}/telemetry/#"


def request_optimize_topic(base: str) -> str:
    return f"{base}/cmd/request_optimize"


def ehal_id_of_topic(base: str, topic: str) -> str | None:
    """EHAL ID of a telemetry topic, also when its dots are sent as levels; ``None`` for other topics."""
    prefix = f"{base}/telemetry/"
    if not topic.startswith(prefix):
        return None
    return topic[len(prefix):].replace("/", ".")


def parse_number(text: str) -> float | None:
    """Plain decimal number without unit; ``None`` for anything else."""
    if len(text) > MAX_RAW_LEN or not _NUMBER_RE.match(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def parse_signal(ehal_id: str, text: str) -> tuple[float | None, bool]:
    """``(value, accepted)`` of a payload; an accepted ready-by text has the value ``None``."""
    value = parse_number(text)
    if is_digital_id(ehal_id):
        return (value, True) if value in (0.0, 1.0) else (None, False)
    if value is None and field_kind(ehal_id) == READY_BY_KIND:
        return None, len(text) <= MAX_RAW_LEN and _is_ready_by_text(text)
    return value, value is not None


def _is_ready_by_text(text: str) -> bool:
    return text in ("", "-") or ":" in text
