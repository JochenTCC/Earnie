"""Powerstation links follow the live house profile, not the profile just saved.

Bug (2026-11-21 review, slice 2a-7): saving any house profile rebuilt the
``attached_consumer_ids`` of every Powerstation from that profile's consumers only, so
saving a second profile without a reserve consumer emptied the links of the live
profile (the runtime reads them against the live profile's consumers). Decision
2026-11-30: the links are built from the live profile; saving another profile leaves
them alone. Runs on the isolated config copy of ``tests/apptest/conftest.py``
(live scenario ``live`` → profile ``test_home``).
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from house_config.components_store import clear_components_doc_cache
from house_config.profiles_store import clear_house_profiles_doc_cache

_PS = {
    "label": "Eco Pack",
    "type": "powerstation",
    "backing": "physical",
    "role": "single_use",
    "battery_capacity_kwh": 1.0,
    "battery_max_charge_power_kw": 1.0,
    "battery_max_discharge_power_kw": 0.0,
    "battery_efficiency": 0.9,
    "battery_min_soc": 10.0,
    "battery_max_soc": 100.0,
    "battery_wear": {"enabled": False},
}


def _reserve_consumer(ps_id: str, cid: str = "kuehl") -> dict:
    return {
        "id": cid,
        "label": f"Kühlbox {cid}",
        "type": "generic",
        "earnie_role": "manual",
        "nominal_power_kw": 0.1,
        "schedule": {
            "runs_per_week": 7,
            "duration_h": 1.0,
            "start_hour": 8,
            "start_shift_h": 0.0,
        },
        "appliance_recommendation": {
            "mode": "reserve",
            "power_source": "manual",
            "default_power_kw": 0.1,
            "default_runtime_h": 1.0,
            "powerstation_id": ps_id,
        },
    }


def _consumer(profile_id: str, cid: str) -> dict:
    profile = next(p for p in _profiles() if p["id"] == profile_id)
    return next(c for c in profile["consumers"] if c["id"] == cid)


def _profiles() -> list[dict]:
    path = Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])
    return list(json.loads(path.read_text(encoding="utf-8"))["profiles"])


def _attached(ps_id: str) -> list[str]:
    path = Path(os.environ["EARNIE_COMPONENTS_PATH"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    ps = next(b for b in doc["batteries"] if b["id"] == ps_id)
    return list(ps.get("attached_consumer_ids") or [])


def _save(profile: dict) -> None:
    from ui.house_config_io import upsert_house_profile

    upsert_house_profile(profile)
    clear_house_profiles_doc_cache()
    clear_components_doc_cache()


def _setup() -> tuple[str, dict]:
    """Powerstation linked from the live profile, plus a second profile without links."""
    from ui.house_config_entities_io import upsert_battery

    ps_id = upsert_battery(dict(_PS))
    live = next(p for p in _profiles() if p["id"] == "test_home")
    other = copy.deepcopy(live)
    live = copy.deepcopy(live)
    live["consumers"] = list(live.get("consumers") or []) + [_reserve_consumer(ps_id)]
    _save(live)
    assert _attached(ps_id) == ["kuehl"]
    # A heating system belongs to one house: the second profile has none.
    other.update(id="zweitprofil", label="Zweitprofil", heating_enabled=False, consumers=[])
    return ps_id, other


def test_saving_another_profile_keeps_the_live_profile_links() -> None:
    ps_id, other = _setup()
    _save(other)
    assert _attached(ps_id) == ["kuehl"]


def test_a_reserve_link_in_another_profile_does_not_reach_the_powerstation() -> None:
    ps_id, other = _setup()
    live = next(p for p in _profiles() if p["id"] == "test_home")
    live["consumers"] = [c for c in live["consumers"] if c["id"] != "kuehl"]
    _save(live)
    assert _attached(ps_id) == []
    other["consumers"] = list(other.get("consumers") or []) + [_reserve_consumer(ps_id)]
    _save(other)
    assert _attached(ps_id) == []


def test_saving_the_live_profile_still_rebuilds_the_links() -> None:
    ps_id, _other = _setup()
    live = next(p for p in _profiles() if p["id"] == "test_home")
    live["consumers"] = [c for c in live["consumers"] if c["id"] != "kuehl"]
    _save(live)
    assert _attached(ps_id) == []


# --- Review 2026-11-30: battery form and live-scenario switch -------------------------


def _with_other_profile_link(ps_id: str, other: dict, cid: str = "box") -> None:
    other["consumers"] = [_reserve_consumer(ps_id, cid)]
    _save(other)
    assert _attached(ps_id) == ["kuehl"]


def test_battery_form_detach_leaves_another_profiles_link_alone() -> None:
    from ui.house_config_entities_io import upsert_battery

    ps_id, other = _setup()
    _with_other_profile_link(ps_id, other)
    upsert_battery(
        {**_PS, "attached_consumer_ids": [], "attached_consumer_id": ""}, stable_id=ps_id
    )
    clear_house_profiles_doc_cache()
    assert _attached(ps_id) == []
    live_rec = _consumer("test_home", "kuehl")["appliance_recommendation"]
    assert live_rec["mode"] == "advice"
    other_rec = _consumer("zweitprofil", "box")["appliance_recommendation"]
    assert other_rec["mode"] == "reserve"
    assert other_rec["powerstation_id"] == ps_id


def _live_scenario() -> dict:
    path = Path(os.environ["EARNIE_BACKTESTING_SCENARIOS_PATH"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    return copy.deepcopy(next(s for s in doc["scenarios"] if s["id"] == "live"))


def test_switching_the_live_profile_rebuilds_the_links() -> None:
    from ui.house_config_entities_io import upsert_scenario

    ps_id, other = _setup()
    _with_other_profile_link(ps_id, other)
    scenario = _live_scenario()
    scenario["settings"]["house_profile_id"] = "zweitprofil"
    assert upsert_scenario(scenario) is None
    clear_components_doc_cache()
    assert _attached(ps_id) == ["box"]


def test_saving_reserve_links_without_a_live_profile_warns_the_user(monkeypatch) -> None:
    from ui import house_config_entities_io
    from ui.house_config_io import upsert_house_profile

    ps_id, _other = _setup()
    monkeypatch.setattr(house_config_entities_io, "resolve_live_profile_id", lambda _doc: "")
    live = next(p for p in _profiles() if p["id"] == "test_home")
    warning = upsert_house_profile(live)
    assert warning is not None
    assert "kein Live-Szenario mit gültigem Hausprofil" in warning
    assert _attached(ps_id) == ["kuehl"]


def test_battery_form_link_change_without_a_live_profile_is_refused(monkeypatch) -> None:
    import pytest

    from ui import house_config_entities_io
    from ui.house_config_entities_io import upsert_battery

    ps_id, _other = _setup()
    before = Path(os.environ["EARNIE_COMPONENTS_PATH"]).read_bytes()
    monkeypatch.setattr(house_config_entities_io, "resolve_live_profile_id", lambda _doc: "")
    with pytest.raises(ValueError, match="kein Live-Szenario mit gültigem Hausprofil"):
        upsert_battery(
            {**_PS, "attached_consumer_ids": [], "attached_consumer_id": ""},
            stable_id=ps_id,
        )
    assert Path(os.environ["EARNIE_COMPONENTS_PATH"]).read_bytes() == before


def test_profile_form_shows_the_missing_live_profile_warning(monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    from ui import house_config_entities_io

    ps_id, _other = _setup()
    monkeypatch.setattr(house_config_entities_io, "resolve_live_profile_id", lambda _doc: "")
    script = Path(__file__).parent / "scripts" / "run_page_house_config.py"
    at = AppTest.from_file(str(script)).run(timeout=30.0)
    assert not at.exception, [e.value for e in at.exception]
    at.number_input(key="test_home__house_annual_kwh").set_value(4100.0).run(timeout=30.0)
    assert not at.exception, [e.value for e in at.exception]
    assert next(p for p in _profiles() if p["id"] == "test_home")["annual_kwh"] == 4100.0
    warnings = [w.value for w in at.warning]
    assert any("kein Live-Szenario mit gültigem Hausprofil" in w for w in warnings), warnings
    assert _attached(ps_id) == ["kuehl"]


def test_battery_form_offers_only_live_profile_consumers() -> None:
    from ui.planning_battery_fields import _manual_consumer_options

    ps_id, other = _setup()
    _with_other_profile_link(ps_id, other)
    clear_house_profiles_doc_cache()
    options, _labels = _manual_consumer_options()
    assert "kuehl" in options
    assert "box" not in options
