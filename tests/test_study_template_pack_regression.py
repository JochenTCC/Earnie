"""The viability study's pack template loads with the current code."""
from __future__ import annotations

import json
from pathlib import Path

from house_config.profiles_store import load_house_profiles_document
from house_config.wallbox_catalog import normalize_wallboxes

TEMPLATE = Path(__file__).resolve().parents[1] / "studies" / "poc_cloud" / "pack" / "config"


def test_the_template_wallboxes_normalize():
    components = json.loads((TEMPLATE / "components.json").read_text(encoding="utf-8"))
    wallboxes = normalize_wallboxes(components.get("wallboxes"))
    for wallbox in wallboxes:
        prefix = f"evcs.{wallbox['id']}."
        assert all(key.startswith(prefix) for key in wallbox["ehal_bindings"])


def test_the_template_house_profiles_load():
    load_house_profiles_document(str(TEMPLATE / "house_profiles.json"))
