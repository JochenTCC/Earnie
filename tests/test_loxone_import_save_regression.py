"""Regression: the Loxone import saves, in the current format (found 2026-12-25).

Backlog: "the Loxone import failed for a house with a heating system" and "after a Loxone
import the optimizer did not start". Both ran into the example configuration (data model 6)
with ``tests/fixtures/loxapp3_greenfield.json``.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from integrations.loxone_greenfield_import import (
    HeatingPowerRequiredError,
    run_greenfield_import,
)
from runtime_store.migration.gate import (
    migration_blocks_normal_startup,
    plan_for_active_config,
)
from tests.conftest import _reinit_config_offline
from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _ROOT / "share" / "config"
_LOXAPP3 = Path(__file__).parent / "fixtures" / "loxapp3_greenfield.json"


@pytest.fixture
def pack(tmp_path, monkeypatch):
    """Active config directory with the example configuration."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copy(_EXAMPLES / "grid_fees.json", config_dir)
    for source in _EXAMPLES.glob("*.example.json"):
        shutil.copy(source, config_dir / source.name.replace(".example.json", ".json"))
    for name in (
        "TARIFFS",
        "HOUSE_PROFILES",
        "BACKTESTING_SCENARIOS",
        "COMPONENTS",
        "GRID_FEES",
    ):
        monkeypatch.delenv(f"EARNIE_{name}_PATH", raising=False)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir / "config.json"))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(config_dir / ".env"))
    monkeypatch.setenv("EARNIE_OFFLINE", "1")
    install_open_meteo_climate_mock(monkeypatch)
    _reinit_config_offline()
    assert not migration_blocks_normal_startup(plan_for_active_config())
    yield config_dir
    monkeypatch.undo()
    _reinit_config_offline()


def _loxapp3() -> dict:
    return json.loads(_LOXAPP3.read_text(encoding="utf-8"))


def _read(pack: Path, name: str) -> dict:
    return json.loads((pack / name).read_text(encoding="utf-8"))


def _edit_profile(pack: Path, edit) -> None:
    doc = _read(pack, "house_profiles.json")
    edit(doc["profiles"][0])
    (pack / "house_profiles.json").write_text(json.dumps(doc), encoding="utf-8")
    _reinit_config_offline()


def _drop_heating(profile: dict) -> None:
    profile["consumers"] = [c for c in profile["consumers"] if c["type"] != "thermal_annual"]


def _import_and_save(**kwargs) -> dict:
    from ui.house_config_io import load_house_profiles, save_house_profiles

    result = run_greenfield_import(_loxapp3(), load_house_profiles(), **kwargs)
    save_house_profiles(result["house_doc"])
    return result["report"]


def _heating_consumers(pack: Path) -> list[dict]:
    consumers = _read(pack, "house_profiles.json")["profiles"][0]["consumers"]
    return [c for c in consumers if c["type"] == "thermal_annual"]


# --- Bug 1: house with a heating system ---


def test_import_into_house_with_heating_system_attaches_the_heat_pump_meter(pack) -> None:
    """Unfixed: ValueError "heating_example_efh_2: heating_power_kw fehlt", nothing saved."""
    systems = _read(pack, "components.json")["heating_systems"]

    report = _import_and_save()

    assert "waermepumpe" not in report["efm_created"]
    (heating,) = _heating_consumers(pack)
    assert heating["id"] == "wp_heating"
    assert heating["ehal_bindings"]["heatpump.wp_heating.sens_power_act"] == ""
    assert _read(pack, "components.json")["heating_systems"] == systems


def test_import_finds_the_heating_of_a_house_with_heating_switched_off(pack) -> None:
    _edit_profile(pack, lambda profile: profile.update(heating_enabled=False))

    _import_and_save()

    assert [c["id"] for c in _heating_consumers(pack)] == ["wp_heating"]
    assert _read(pack, "house_profiles.json")["profiles"][0]["heating_enabled"] is False


@pytest.mark.parametrize("with_signals", [True, False], ids=["merker", "meter_only"])
def test_new_heat_pump_needs_its_heating_power(pack, with_signals) -> None:
    """Unfixed: 3.5 kW without a word (Merker), or a save error (meter only)."""
    from ui.house_config_io import load_house_profiles

    _edit_profile(pack, _drop_heating)
    doc = _loxapp3()
    if not with_signals:
        doc["controls"] = {
            key: control
            for key, control in doc["controls"].items()
            if not str(control.get("name") or "").startswith("Earnie_")
        }

    with pytest.raises(HeatingPowerRequiredError, match="Heizleistung"):
        run_greenfield_import(doc, load_house_profiles())

    result = run_greenfield_import(doc, load_house_profiles(), heating_power_kw=8.0)
    (profile,) = result["house_doc"]["profiles"].values()
    (heating,) = [c for c in profile["consumers"] if c["type"] == "thermal_annual"]
    assert heating["heating_power_kw"] == 8.0


# --- Bug 2: the saved files are in the current format ---


@pytest.mark.parametrize("heating", [True, False], ids=["with_heating", "without_heating"])
def test_no_pending_migration_after_import(pack, heating) -> None:
    """Unfixed: ``dm6.wallbox_charger_keys`` pending, the optimizer refuses its start."""
    if not heating:
        _edit_profile(pack, _drop_heating)

    _import_and_save(**({} if heating else {"heating_power_kw": 8.0}))

    plan = plan_for_active_config()
    assert plan.pending_step_ids == ()
    assert not migration_blocks_normal_startup(plan)
    (wallbox,) = _read(pack, "components.json")["wallboxes"]
    assert "evcs.ev.sens_evcs_connected" in wallbox["ehal_bindings"]
    assert all(key.startswith("evcs.ev.") for key in wallbox["ehal_bindings"])


def test_import_keeps_a_mapped_charger_signal(pack) -> None:
    """Unfixed: the import's empty flag replaced the address of the wallbox signal."""
    doc = _read(pack, "components.json")
    doc["wallboxes"][0]["ehal_bindings"]["evcs.ev.set_evcs_max_current"] = "Soll_A"
    (pack / "components.json").write_text(json.dumps(doc), encoding="utf-8")
    _edit_profile(pack, _drop_heating)

    _import_and_save(heating_power_kw=8.0)

    (wallbox,) = _read(pack, "components.json")["wallboxes"]
    assert wallbox["ehal_bindings"]["evcs.ev.set_evcs_max_current"] == "Soll_A"
