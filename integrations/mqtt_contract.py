"""Topics and payloads of the MQTT backend, contract version 1."""
from __future__ import annotations

import math
import re

from ehal.push_signals import HEARTBEAT_WRITE_ID
from ehal.qualified_ids import field_kind, is_digital_id
from runtime_store.ehal_push_inbox import MAX_RAW_LEN, READY_BY_KIND, REQUEST_OPTIMIZE_ID

CONTRACT_VERSION = 1
ONLINE = "online"
OFFLINE = "offline"
REQUEST_VALUE = "1"
NO_REQUEST_VALUE = "0"
# [s], limits for the smarthome
HEARTBEAT_LIMIT_S = 60
SETPOINT_LIMIT_S = 90

# topic below the base -> schema kind of ``ehal.validate``
STATE_DOCUMENTS = {
    "plan": "mqtt_plan",
    "state/decision": "mqtt_decision",
    "state/run": "mqtt_run",
    "state/savings": "mqtt_savings",
}

# order of their removal
PRICE_DOCUMENTS = tuple(
    f"price/{direction}/active/{leaf}"
    for leaf in ("availability", "state", "attributes")
    for direction in ("import", "export")
)
PRICE_SCHEMA_KIND = "mqtt_price"

_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def status_topic(base: str) -> str:
    return f"{base}/status"


def info_topic(base: str) -> str:
    return f"{base}/info"


def telemetry_topic(base: str, ehal_id: str) -> str:
    return f"{base}/telemetry/{ehal_id}"


def telemetry_filter(base: str) -> str:
    return f"{base}/telemetry/#"


def set_topic(base: str, ehal_id: str) -> str:
    return f"{base}/set/{ehal_id}"


def heartbeat_topic(base: str) -> str:
    return f"{base}/heartbeat"


def ack_topic(base: str, ehal_id: str) -> str:
    return f"{base}/ack/{ehal_id}"


def ack_filter(base: str) -> str:
    return f"{base}/ack/#"


def request_optimize_topic(base: str) -> str:
    return f"{base}/cmd/request_optimize"


def document_topic(base: str, name: str) -> str:
    """Topic of a document in ``STATE_DOCUMENTS`` or ``PRICE_DOCUMENTS``."""
    if name not in STATE_DOCUMENTS and name not in PRICE_DOCUMENTS:
        raise KeyError(name)
    return f"{base}/{name}"


def state_filters(base: str) -> tuple[str, ...]:
    """Topic filters that cover every document in ``STATE_DOCUMENTS``."""
    return (document_topic(base, "plan"), f"{base}/state/#")


def price_filter(base: str) -> str:
    """Topic filter that covers every document in ``PRICE_DOCUMENTS``."""
    return f"{base}/price/#"


def signal_topic(base: str, ehal_id: str, direction: str) -> str:
    """Topic of one row of the Signalliste; ``direction`` is ``read`` or ``write``."""
    if ehal_id == HEARTBEAT_WRITE_ID:
        return heartbeat_topic(base)
    if ehal_id == REQUEST_OPTIMIZE_ID:
        return request_optimize_topic(base)
    return telemetry_topic(base, ehal_id) if direction == "read" else set_topic(base, ehal_id)


def broker_rights(
    base: str, *, publish_state: bool, publish_prices: bool
) -> dict[str, dict[str, tuple[str, ...]]]:
    """Topic filters per broker account: ``{"earnie" | "smarthome": {"write" | "read": filters}}``."""
    from_smarthome = (telemetry_filter(base), f"{base}/cmd/#", ack_filter(base))
    own = (status_topic(base), info_topic(base))
    state = state_filters(base) if publish_state else ()
    prices = (price_filter(base),) if publish_prices else ()
    return {
        "earnie": {
            "write": (f"{base}/set/#", heartbeat_topic(base), *own, *state, *prices),
            "read": (*from_smarthome, *own),
        },
        "smarthome": {"write": from_smarthome, "read": (f"{base}/#",)},
    }


def ehal_id_of_topic(base: str, topic: str, direction: str = "telemetry") -> str | None:
    """EHAL ID of a telemetry or ack topic, also when its dots are sent as levels; else ``None``."""
    prefix = f"{base}/{direction}/"
    if not topic.startswith(prefix):
        return None
    return topic[len(prefix):].replace("/", ".")


def parse_number(text: str) -> float | None:
    """Plain decimal number without unit; ``None`` for anything else."""
    if len(text) > MAX_RAW_LEN or not _NUMBER_RE.match(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def format_setpoint(value: float) -> str:
    """Plain decimal number with at most three decimals, without exponent."""
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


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
