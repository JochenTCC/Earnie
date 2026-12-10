"""Greenfield Loxone import: device map loading and Merker presence probe (LoxAPP3)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from integrations.greenfield_match import device_map_marker_names

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_MAP = _REPO_ROOT / "share" / "loxone" / "greenfield_device_map.json"


@dataclass(frozen=True)
class MarkerProbeResult:
    """Outcome of classifying known Merker names against LoxAPP3 control names."""

    present: frozenset[str]
    missing: frozenset[str]
    errors: frozenset[str] = frozenset()
    codes: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "present": sorted(self.present),
            "missing": sorted(self.missing),
            "errors": sorted(self.errors),
            "codes": dict(self.codes),
        }


def default_device_map_path() -> Path:
    return _DEFAULT_MAP


def load_device_map(path: str | Path | None = None) -> dict[str, Any]:
    """Load greenfield_device_map.json; raise if markers missing."""
    map_path = Path(path) if path else _DEFAULT_MAP
    if not map_path.is_file():
        raise FileNotFoundError(f"greenfield device map not found: {map_path}")
    raw = json.loads(map_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("markers"), list):
        raise ValueError(f"device map '{map_path}' must contain a markers list")
    return raw


def _control_names(doc: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for ctrl in (doc.get("controls") or {}).values():
        if not isinstance(ctrl, dict):
            continue
        name = str(ctrl.get("name") or "").strip()
        if name:
            names.add(name)
    return names


def _loxapp3_name_index(doc: dict[str, Any]) -> dict[str, str]:
    """casefold → first-seen control name spelling from LoxAPP3."""
    index: dict[str, str] = {}
    for name in _control_names(doc):
        key = name.casefold()
        if key not in index:
            index[key] = name
    return index


def probe_marker_names(
    names: list[str] | tuple[str, ...] | set[str],
    *,
    loxapp3_doc: dict[str, Any] | None = None,
    host: str = "",
    username: str = "",
    password: str = "",
    timeout_sec: float = 15.0,
) -> MarkerProbeResult:
    """Classify names against LoxAPP3 control names (no Merker HTTP).

    Pass ``loxapp3_doc`` when already loaded; otherwise fetch ``/data/LoxAPP3.json``.
    Invisible VO/VI titles not listed in LoxAPP3 are reported as missing.
    """
    doc = loxapp3_doc
    if doc is None:
        from integrations.loxone_structure import fetch_loxapp3_json

        doc = fetch_loxapp3_json(
            host=host,
            username=username,
            password=password,
            timeout_sec=timeout_sec,
        )
    index = _loxapp3_name_index(doc)
    present: set[str] = set()
    missing: set[str] = set()
    codes: dict[str, str] = {}
    for raw in names:
        name = str(raw or "").strip()
        if not name:
            continue
        if name.casefold() in index:
            present.add(name)
            codes[name] = "loxapp3"
        else:
            missing.add(name)
            codes[name] = "missing"
    return MarkerProbeResult(
        present=frozenset(present),
        missing=frozenset(missing),
        errors=frozenset(),
        codes=codes,
    )


def probe_device_map_markers(
    device_map: dict[str, Any] | None = None,
    *,
    host: str = "",
    username: str = "",
    password: str = "",
    timeout_sec: float = 15.0,
    loxapp3_doc: dict[str, Any] | None = None,
) -> MarkerProbeResult:
    """Classify every exact name in greenfield_device_map.json against LoxAPP3."""
    dmap = device_map if device_map is not None else load_device_map()
    return probe_marker_names(
        device_map_marker_names(dmap),
        loxapp3_doc=loxapp3_doc,
        host=host,
        username=username,
        password=password,
        timeout_sec=timeout_sec,
    )
