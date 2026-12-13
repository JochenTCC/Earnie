"""The viability study's pack template loads with the current code.

Regression: since data model 6 (2026-11-09) the template's wallbox carried
``set_evcs_max_current`` next to ``evcs.ev.set_evcs_max_current``; the refusal of two keys of
one charger kind (2026-11-30) then stopped every study build (``make_houses``) at import, before
a single house was made.
"""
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
