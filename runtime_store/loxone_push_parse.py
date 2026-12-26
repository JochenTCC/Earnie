"""EHAL push ID validation and value parsing."""
from __future__ import annotations

import math
import re

from ehal.push_signals import HEARTBEAT_ID, HUB_WRITE_FAILED_ID
from ehal.qualified_ids import (
    id_namespace_alternation,
)

REQUEST_OPTIMIZE_ID = "request_optimize"


SHADOW_FEED_SOURCE = "shadow_feed"


_ID_PATTERN = re.compile(
    r"^(?:"
    + HEARTBEAT_ID
    + r"|"
    + HUB_WRITE_FAILED_ID
    + r"|"
    + REQUEST_OPTIMIZE_ID
    + r"|(?:(?:"
    + id_namespace_alternation()
    + r")\.[a-z0-9_]{1,64}\.)?(?:sens|get)_[a-z0-9_]{1,64})$"
)


_UNIT_SUFFIXES = ("kWh", "kW", "W", "%", "°C", "A", "h")


_RETIRED_PLANT_FLAT_PUSH_IDS: frozenset[str] = frozenset({"sens_ess_soc"})


def is_valid_ehal_id(ehal_id: object) -> bool:
    text = str(ehal_id or "")
    if text in _RETIRED_PLANT_FLAT_PUSH_IDS:
        return False
    return bool(_ID_PATTERN.match(text))


def parse_push_value(raw: object) -> float | None:
    """Parse a pushed value; ``None`` when empty, too long, not a number or not finite."""
    text = str(raw if raw is not None else "").strip().replace(",", ".")
    if not text or len(text) > MAX_RAW_LEN:
        return None
    for suffix in _UNIT_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
            break
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


MAX_RAW_LEN = 32
