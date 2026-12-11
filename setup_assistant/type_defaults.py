"""Type defaults of the setup assistant (``share/config/setup_type_defaults.json``).

The file is checked against its schema on load: a missing key or a wrong type is an error,
never a fallback to a value in code.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

import jsonschema

_SHARE_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "share", "config"
)
DEFAULTS_PATH = os.path.join(_SHARE_CONFIG, "setup_type_defaults.json")
SCHEMA_PATH = os.path.join(_SHARE_CONFIG, "setup_type_defaults.schema.json")


def _read(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_type_defaults(path: str = DEFAULTS_PATH) -> dict[str, Any]:
    """The type defaults at ``path``, validated against the schema (``ValueError`` if invalid)."""
    doc = _read(path)
    try:
        jsonschema.validate(doc, _read(SCHEMA_PATH))
    except jsonschema.ValidationError as exc:
        where = "/".join(str(part) for part in exc.absolute_path) or "(Wurzel)"
        raise ValueError(
            f"Typ-Vorgaben '{os.path.basename(path)}' ungültig bei {where}: {exc.message}"
        ) from None
    tilt = doc["pv"]["tilt_deg"]
    battery = doc["battery"]
    if battery["min_soc_percent"] >= battery["max_soc_percent"]:
        raise ValueError(
            "Typ-Vorgaben: battery.min_soc_percent muss kleiner als max_soc_percent sein."
        )
    if not tilt["flat"] < tilt["normal"] < tilt["steep"]:
        raise ValueError("Typ-Vorgaben: pv.tilt_deg muss flat < normal < steep sein.")
    ev = doc["ev"]
    if ev["min_rest_soc_percent"] >= ev["target_soc_percent"]:
        raise ValueError(
            "Typ-Vorgaben: ev.min_rest_soc_percent muss kleiner als target_soc_percent sein."
        )
    return doc


@lru_cache(maxsize=1)
def type_defaults() -> dict[str, Any]:
    """The shipped type defaults (cached)."""
    return load_type_defaults(DEFAULTS_PATH)
