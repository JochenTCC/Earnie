# tests/test_setup_readiness.py
"""Tests für Greenfield-Onboarding und UI-Freischaltung."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from house_config.scenario_resolution import DEFAULT_LIVE_SCENARIO_ID
from ui import setup_readiness


def _bind_config_paths(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir / "config.json"))
    monkeypatch.setenv(
        "EARNIE_HOUSE_PROFILES_PATH",
        str(config_dir / "house_profiles.json"),
    )
    monkeypatch.setenv("EARNIE_TARIFFS_PATH", str(config_dir / "tariffs.json"))
    monkeypatch.setenv(
        "EARNIE_BACKTESTING_SCENARIOS_PATH",
        str(config_dir / "backtesting_scenarios.json"),
    )
    monkeypatch.setenv(
        "EARNIE_COMPONENTS_PATH",
        str(config_dir / "components.json"),
    )
    return config_dir


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _minimal_config():
    return {
    }


def _empty_components():
    return {"batteries": [], "pv_systems": []}


def test_needs_planning_onboarding_after_minimal_bootstrap(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", _minimal_config())
    _write(config_dir / "components.json", _empty_components())

    assert setup_readiness.needs_planning_onboarding() is True


def test_prod_config_skips_onboarding(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", {})
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "p",
                    "consumers": [
                        {"id": "swimspa", "loxone_inputs": {"power_name": "Swimspa_P"}}
                    ],
                }
            ]
        },
    )
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat"}], "pv_systems": []},
    )

    assert setup_readiness.needs_planning_onboarding() is False
    assert setup_readiness.is_planning_ready() is True
    assert setup_readiness.is_setup_navigation_restricted() is False


def test_missing_house_config_items_lists_gaps(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", _minimal_config())
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat", "battery_capacity_kwh": 5.0}], "pv_systems": []},
    )
    _write(config_dir / "house_profiles.json", {"profiles": []})

    missing = setup_readiness.missing_house_config_items()

    assert missing == ["Hausprofil anlegen (Einrichtung oder Hauskonfigurator → Hausprofil)"]


def test_house_without_battery_is_house_config_ready(tmp_path, monkeypatch):
    """A plant without battery is valid (SetupAssistant P1): no battery gap is listed."""
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", _minimal_config())
    _write(config_dir / "components.json", _empty_components())
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [{"id": "wp", "type": "thermal_annual"}],
                }
            ]
        },
    )

    missing = setup_readiness.missing_house_config_items()

    assert missing == []


def test_missing_runtime_scenario_items_lists_gaps(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", _minimal_config())
    _write(config_dir / "components.json", _empty_components())
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [{"id": "wp", "type": "thermal_annual"}],
                }
            ]
        },
    )
    _write(config_dir / "tariffs.json", {"import_tariffs": [], "export_tariffs": []})
    _write(
        config_dir / "backtesting_scenarios.json",
        {
            "scenarios": [
                {
                    "id": DEFAULT_LIVE_SCENARIO_ID,
                    "label": "Live",
                    "settings": {
                        "battery_ids": [],
                        "import_tariff_id": "",
                        "export_tariff_id": "",
                        "house_profile_id": "",
                    },
                }
            ]
        },
    )

    missing = setup_readiness.missing_runtime_scenario_items()

    assert "Batterie anlegen (Hauskonfigurator → Batterien)" not in missing
    assert "Bezugstarif wählen (Echtzeit-Umgebung)" in missing


def test_planning_ready_unlocks_scenario_explorer(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(
        config_dir / "config.json",
        {
            "live_scenario_id": DEFAULT_LIVE_SCENARIO_ID,
        },
    )
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat", "battery_capacity_kwh": 5.0}], "pv_systems": []},
    )
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "label": "EFH",
                    "annual_kwh": 4000.0,
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [],
                }
            ]
        },
    )
    _write(
        config_dir / "tariffs.json",
        {
            "import_tariffs": [{"id": "imp", "label": "Import", "type": "spot_hourly", "land": "AT"}],
            "export_tariffs": [
                {"id": "exp", "label": "Export", "type": "fixed", "k_push_cent": 3.7}
            ],
        },
    )
    _write(
        config_dir / "backtesting_scenarios.json",
        {
            "scenarios": [
                {
                    "id": DEFAULT_LIVE_SCENARIO_ID,
                    "label": "Live",
                    "settings": {
                        "battery_ids": ["bat"],
                        "pv_system_ids": [],
                        "house_profile_id": "efh",
                        "import_tariff_id": "imp",
                        "export_tariff_id": "exp",
                    },
                }
            ]
        },
    )

    assert setup_readiness.is_house_config_ready() is True
    assert setup_readiness.is_runtime_scenario_ready() is True
    assert setup_readiness.is_planning_ready() is True
    assert setup_readiness.is_setup_navigation_restricted() is False
    assert setup_readiness.is_betrieb_unlocked() is False


def test_loxone_sidebar_deferred_after_planning_unlock(tmp_path, monkeypatch):
    """Greenfield: Szenario-Explorer frei, aber Loxone-.env noch Platzhalter."""
    from runtime_store import dotenv_io
    from runtime_store.dotenv_io import format_loxone_dotenv
    from runtime_store.dotenv_loader import load_app_dotenv

    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(
        config_dir / "config.json",
        {
            "live_scenario_id": DEFAULT_LIVE_SCENARIO_ID,
        },
    )
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat", "battery_capacity_kwh": 5.0}], "pv_systems": []},
    )
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "label": "EFH",
                    "annual_kwh": 4000.0,
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [],
                }
            ]
        },
    )
    _write(
        config_dir / "tariffs.json",
        {
            "import_tariffs": [{"id": "imp", "label": "Import", "type": "spot_hourly", "land": "AT"}],
            "export_tariffs": [
                {"id": "exp", "label": "Export", "type": "fixed", "k_push_cent": 3.7}
            ],
        },
    )
    _write(
        config_dir / "backtesting_scenarios.json",
        {
            "scenarios": [
                {
                    "id": DEFAULT_LIVE_SCENARIO_ID,
                    "label": "Live",
                    "settings": {
                        "battery_ids": ["bat"],
                        "pv_system_ids": [],
                        "house_profile_id": "efh",
                        "import_tariff_id": "imp",
                        "export_tariff_id": "exp",
                    },
                }
            ]
        },
    )
    dotenv_path = config_dir / ".env"
    dotenv_path.write_text(
        'LOXONE_USER="name-des-benutzers-in-der-loxone"\n'
        'LOXONE_PASS="Passwort-des-benutzers-in-der-loxone"\n'
        "LOXONE_IP=192.168.178.1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(dotenv_path))
    monkeypatch.delenv("EARNIE_OFFLINE", raising=False)
    for key in ("LOXONE_IP", "LOXONE_USER", "LOXONE_PASS"):
        monkeypatch.delenv(key, raising=False)
    load_app_dotenv(override=True)

    assert setup_readiness.is_planning_ready() is True
    assert setup_readiness.needs_planning_onboarding() is True
    from runtime_store import env_vars

    assert env_vars.is_effective_offline() is False
    assert dotenv_io.loxone_credentials_configured() is False
    assert dotenv_io.loxone_setup_deferred() is True
    assert dotenv_io.needs_loxone_setup() is False

    dotenv_path.write_text(
        format_loxone_dotenv("192.168.178.99", "greenfield", "dev-only"),
        encoding="utf-8",
    )
    load_app_dotenv(override=True)
    monkeypatch.setenv("LOXONE_IP", "192.168.178.99")
    monkeypatch.setenv("LOXONE_USER", "greenfield")
    monkeypatch.setenv("LOXONE_PASS", "dev-only")

    assert dotenv_io.loxone_credentials_configured() is True
    assert dotenv_io.loxone_setup_deferred() is False


def test_needs_planning_onboarding_true_without_live_profile_consumers():
    assert setup_readiness.needs_planning_onboarding_from_profiles() is True
    assert setup_readiness.needs_planning_onboarding_from_profiles({"profiles": []}) is True


def test_needs_planning_onboarding_false_for_migrated_profile_loxone():
    profiles_doc = {
        "profiles": [
            {
                "id": "example_efh",
                "consumers": [
                    {
                        "id": "ev",
                        "loxone_inputs": {"power_name": "Ernie_EAuto_P_act"},
                    }
                ],
            }
        ]
    }
    assert (
        setup_readiness.needs_planning_onboarding_from_profiles(profiles_doc)
        is False
    )


def test_needs_planning_onboarding_false_for_ehal_bindings_consumers():
    """Binding P5: live stack uses ehal_bindings without legacy loxone_inputs."""
    profiles_doc = {
        "profiles": [
            {
                "id": "example_efh",
                "consumers": [
                    {
                        "id": "ev",
                        "type": "ev",
                        "ehal_bindings": {"evcs.ev.set_evcs_max_current": ""},
                    }
                ],
            }
        ]
    }
    assert (
        setup_readiness.needs_planning_onboarding_from_profiles(profiles_doc)
        is False
    )


def test_betrieb_unlocked_after_live_config(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", {})
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "p",
                    "consumers": [
                        {"id": "swimspa", "loxone_inputs": {"power_name": "Swimspa_P"}}
                    ],
                }
            ]
        },
    )
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat"}], "pv_systems": []},
    )

    assert setup_readiness.is_betrieb_unlocked() is True


def test_betrieb_unlocked_with_ehal_consumers_without_plant_pv(
    tmp_path, monkeypatch
):
    """After dm4.retire_plant_pv_binding, Cockpit must not require plant PV."""
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(
        config_dir / "config.json",
        {"live_scenario_id": DEFAULT_LIVE_SCENARIO_ID},
    )
    _write(
        config_dir / "components.json",
        {
            "batteries": [{"id": "bat"}],
            "inverters": [
                {
                    "id": "wr",
                    "control": "read_only",
                    "ehal_bindings": {"inv.wr.sens_inv_power_pv": ""},
                }
            ],
            "pv_systems": [{"id": "dach", "inverter_id": "wr"}],
        },
    )
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "consumers": [
                        {
                            "id": "wp",
                            "type": "flex",
                            "ehal_bindings": {"flex.wp.set_enable": ""},
                        }
                    ],
                }
            ],
            "plant": {
                "ehal_bindings": {
                    "sens_grid_power_active": "grid.meter.sens_grid_power_active",
                }
            },
        },
    )

    assert setup_readiness.needs_planning_onboarding() is False
    assert setup_readiness.is_betrieb_unlocked() is True
    assert "sens_pv_production_active" not in setup_readiness._REQUIRED_PLANT_LIVE_FIELDS


def test_scenario_editor_unlocked_after_house_config(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _write(config_dir / "config.json", _minimal_config())
    _write(
        config_dir / "components.json",
        {"batteries": [{"id": "bat", "battery_capacity_kwh": 5.0}], "pv_systems": []},
    )
    _write(
        config_dir / "house_profiles.json",
        {
            "profiles": [
                {
                    "id": "efh",
                    "label": "EFH",
                    "annual_kwh": 4000.0,
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [],
                }
            ]
        },
    )

    assert setup_readiness.is_scenario_editor_unlocked() is True
    assert setup_readiness.is_planning_ready() is False


def test_sb_not_configured_without_any_credentials(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    monkeypatch.delenv("LOXONE_IP", raising=False)
    monkeypatch.delenv("LOXONE_USER", raising=False)
    monkeypatch.delenv("LOXONE_PASS", raising=False)
    _write(config_dir / "config.json", _minimal_config())

    assert setup_readiness.is_sb_configured() is False
    assert setup_readiness.needs_sb_setup() is True


def test_sb_configured_with_loxone_env_credentials(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    monkeypatch.setenv("LOXONE_IP", "192.168.178.20")
    monkeypatch.setenv("LOXONE_USER", "earnie")
    monkeypatch.setenv("LOXONE_PASS", "secret")
    _write(config_dir / "config.json", _minimal_config())

    assert setup_readiness.is_sb_configured() is True
    assert setup_readiness.needs_sb_setup() is False


def test_sb_configured_with_ha_backend_credentials(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    monkeypatch.setenv("EHAL_HA_BASE_URL", "http://homeassistant:8123")
    monkeypatch.setenv("EHAL_HA_TOKEN", "secret-token")
    _write(
        config_dir / "config.json",
        {
            "ehal": {
                "backend": "ha",
                "ha": {},
            },
        },
    )

    assert setup_readiness.is_sb_configured() is True


def test_sb_configured_with_ha_backend_without_url_or_token(tmp_path, monkeypatch):
    # HA testbed F1: HA is push-only (Home Assistant calls Earnie), so selecting the
    # backend is enough — no HA URL / token may be required.
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    monkeypatch.delenv("EHAL_HA_BASE_URL", raising=False)
    monkeypatch.delenv("EHAL_HA_TOKEN", raising=False)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    _write(
        config_dir / "config.json",
        {
            "ehal": {"backend": "ha", "ha": {}},
        },
    )

    assert setup_readiness.is_sb_configured() is True


def test_live_profile_items_flag_a_deleted_profile():
    """A live scenario pointing to a deleted profile is not ready (UI review 4d)."""
    profiles_doc = {"profiles": [{"id": "other", "netznutzung": {"area_id": "x"}}]}
    items = setup_readiness._missing_live_profile_items(  # noqa: SLF001
        {"house_profile_id": "gone"}, profiles_doc
    )
    assert items == ["Hausprofil zuordnen (Echtzeit-Umgebung)"]


def test_broken_json_is_an_error_not_an_empty_setup(tmp_path):
    broken = tmp_path / "house_profiles.json"
    broken.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError, match="kein gültiges JSON"):
        setup_readiness._read_json_document(str(broken))  # noqa: SLF001


# --- G6: Loxone live readiness follows the per-control required ESS signals ---

# The house battery sits on a grid-tied inverter, so sens_ess_power is required too.
_READ_KINDS = ("sens_ess_soc", "sens_ess_power")
_LIMITS_KINDS = _READ_KINDS + ("set_ess_charge_power_limit", "set_ess_discharge_power_limit")


def _loxone_live_pack(config_dir: Path, *, control: str, kinds: tuple[str, ...]) -> None:
    _write(config_dir / "config.json", {"ehal": {"backend": "loxone"}})
    _write(
        config_dir / "house_profiles.json",
        {"plant": {"ehal_bindings": {"sens_grid_power_active": "Grid_P"}}, "profiles": []},
    )
    _write(
        config_dir / "components.json",
        {
            "batteries": [
                {
                    "id": "bat",
                    "control": control,
                    "inverter_id": "wr",
                    "regulates_on": "grid",
                    "battery_capacity_kwh": 10.0,
                    "battery_max_charge_power_kw": 5.0,
                    "battery_max_discharge_power_kw": 5.0,
                    "battery_efficiency": 0.95,
                    "ehal_bindings": {f"ess.bat.{kind}": "" for kind in kinds},
                }
            ],
            "inverters": [
                {
                    "id": "wr",
                    "type": "hybrid",
                    "ac_connection": "grid_tied",
                    "control": "full",
                    "efficiency": 0.97,
                }
            ],
            "pv_systems": [],
        },
    )


@pytest.mark.parametrize(
    ("control", "kinds"),
    [
        ("read_only", _READ_KINDS),
        ("limits_only", _LIMITS_KINDS),
    ],
)
def test_loxone_battery_below_full_is_ready_without_ess_mode(
    tmp_path, monkeypatch, control, kinds
):
    # The signal list marks set_ess_mode (and below limits_only the setpoints)
    # optional, so onboarding must not wait for them.
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    _loxone_live_pack(config_dir, control=control, kinds=kinds)
    assert setup_readiness._required_plant_live_bindings_present() is True  # noqa: SLF001


def test_loxone_full_battery_needs_ess_mode_for_readiness(tmp_path, monkeypatch):
    config_dir = _bind_config_paths(tmp_path, monkeypatch)
    full = _LIMITS_KINDS + ("set_ess_active_power",)
    _loxone_live_pack(config_dir, control="full", kinds=full)
    assert setup_readiness._required_plant_live_bindings_present() is False  # noqa: SLF001
    _loxone_live_pack(config_dir, control="full", kinds=full + ("set_ess_mode",))
    assert setup_readiness._required_plant_live_bindings_present() is True  # noqa: SLF001
