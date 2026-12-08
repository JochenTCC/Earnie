# tests/test_bootstrap_runtime.py
from __future__ import annotations

import json
from pathlib import Path

import pytest

from runtime_store import bootstrap


@pytest.mark.usefixtures("relative_default_env_root")
def test_bootstrap_creates_missing_files_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", "config/config.json")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.example.json").write_text(
        json.dumps({"system": {"global_timeout": 10, "loop_timeout": 900}}),
        encoding="utf-8",
    )
    (config_dir / "config.minimal.json").write_text(
        json.dumps(
            {
                "batteries": [],
                "pv_systems": [],
                    }
        ),
        encoding="utf-8",
    )

    bootstrap.run()

    config_path = tmp_path / "config" / "config.json"
    cons_data_path = tmp_path / "runtime" / "cons_data.csv"
    assert config_path.is_file()
    assert cons_data_path.is_file()
    config_payload = json.loads(config_path.read_text(encoding="utf-8"))
    assert config_payload["batteries"] == []

    original_cons_data = "timestamp;total_kw;baseload_kw;pv_kw;source\n2020-01-01 00:00:00;1;1;0;measured\n"
    cons_data_path.write_text(original_cons_data, encoding="utf-8")

    bootstrap.run()

    assert cons_data_path.read_text(encoding="utf-8") == original_cons_data


def test_bootstrap_copies_config_templates_from_image_bundle(tmp_path, monkeypatch):
    """NAS-Szenario: ./config-Volume enthält nur config.json, Vorlagen liegen im Image."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", "config/config.json")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    share_dir = tmp_path / "share" / "config"
    share_dir.mkdir(parents=True)
    example_payload = {"system": {"loop_timeout": 900}, "market_prices": {}}
    schema_payload = {"title": "schema"}
    deviation_example_payload = {"version": 1, "rules": []}
    deviation_schema_payload = {"title": "deviation-schema"}
    grid_fees_payload = {"rule_sets": {}, "areas": [{"id": "AT-VBG"}]}
    (share_dir / "config.example.json").write_text(
        json.dumps(example_payload),
        encoding="utf-8",
    )
    (share_dir / "config.schema.json").write_text(
        json.dumps(schema_payload),
        encoding="utf-8",
    )
    (share_dir / "deviation_rules.example.json").write_text(
        json.dumps(deviation_example_payload),
        encoding="utf-8",
    )
    (share_dir / "deviation_rules.schema.json").write_text(
        json.dumps(deviation_schema_payload),
        encoding="utf-8",
    )
    (share_dir / "grid_fees.json").write_text(
        json.dumps(grid_fees_payload),
        encoding="utf-8",
    )

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")

    bootstrap.run()

    example_path = config_dir / "config.example.json"
    schema_path = config_dir / "config.schema.json"
    deviation_example_path = config_dir / "deviation_rules.example.json"
    deviation_schema_path = config_dir / "deviation_rules.schema.json"
    deviation_rules_path = config_dir / "deviation_rules.json"
    grid_fees_path = config_dir / "grid_fees.json"
    assert example_path.is_file()
    assert schema_path.is_file()
    assert deviation_example_path.is_file()
    assert deviation_schema_path.is_file()
    assert deviation_rules_path.is_file()
    assert grid_fees_path.is_file()
    assert json.loads(example_path.read_text(encoding="utf-8"))["system"]["loop_timeout"] == 900
    assert json.loads(schema_path.read_text(encoding="utf-8"))["title"] == "schema"
    assert json.loads(deviation_example_path.read_text(encoding="utf-8"))["version"] == 1
    assert json.loads(deviation_rules_path.read_text(encoding="utf-8"))["version"] == 1
    assert json.loads(grid_fees_path.read_text(encoding="utf-8"))["areas"][0]["id"] == "AT-VBG"


def test_bootstrap_rejects_directory_instead_of_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", "config/config.json")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.example.json").write_text("{}", encoding="utf-8")
    (config_dir / "config.json").mkdir()

    with pytest.raises(bootstrap.BootstrapError, match="Verzeichnis"):
        bootstrap.run()


@pytest.mark.usefixtures("relative_default_env_root")
def test_bootstrap_creates_dotenv_from_template(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", "config/config.json")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    share_dir = tmp_path / "share" / "config"
    share_dir.mkdir(parents=True)
    (share_dir / ".env.example").write_text(
        "LOXONE_USER=test\nLOXONE_PASS=secret\nLOXONE_IP=10.0.0.1\n",
        encoding="utf-8",
    )

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.example.json").write_text("{}", encoding="utf-8")
    (config_dir / "config.minimal.json").write_text("{}", encoding="utf-8")

    bootstrap.run()

    dotenv_path = config_dir / ".env"
    assert dotenv_path.is_file()
    content = dotenv_path.read_text(encoding="utf-8")
    assert "LOXONE_USER=test" in content


@pytest.mark.usefixtures("relative_default_env_root")
def test_bootstrap_does_not_copy_legacy_root_dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", "config/config.json")
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.example.json").write_text("{}", encoding="utf-8")
    (config_dir / "config.minimal.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".env").write_text("LOXONE_USER=legacy\n", encoding="utf-8")

    bootstrap.run()

    # Fail-fast: root ./.env is not copied; canonical dotenv comes from template only.
    canonical = config_dir / ".env"
    if canonical.is_file():
        assert "LOXONE_USER=legacy" not in canonical.read_text(encoding="utf-8")


def test_bootstrap_upgrades_stale_schema_from_bundled(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(tmp_path / "config"))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))

    share_dir = tmp_path / "share" / "config"
    share_dir.mkdir(parents=True)
    (share_dir / "tariffs.schema.json").write_text(
        json.dumps(
            {
                "properties": {
                    "earnie_data_model": {"const": 4},
                    "oemag_monthly_feed_in_rates": {"type": "array"},
                }
            }
        ),
        encoding="utf-8",
    )

    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    (config_dir / "tariffs.json").write_text(
        json.dumps({"earnie_data_model": 4, "import_tariffs": [], "export_tariffs": []}),
        encoding="utf-8",
    )
    (config_dir / "tariffs.schema.json").write_text(
        json.dumps({"properties": {"earnie_data_model": {"const": 1}}}),
        encoding="utf-8",
    )

    bootstrap.run()

    schema = json.loads((config_dir / "tariffs.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["earnie_data_model"]["const"] == 4
    assert "oemag_monthly_feed_in_rates" in schema["properties"]


def test_bootstrap_stamps_templates_not_live_pack(tmp_path, monkeypatch):
    """ConfigMigration P2: templates get CURRENT; live pack files stay as-is."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(tmp_path / "config"))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    for suffix in (
        "COMPONENTS_PATH",
        "TARIFFS_PATH",
        "HOUSE_PROFILES_PATH",
        "BACKTESTING_SCENARIOS_PATH",
        "DEVIATION_RULES_PATH",
    ):
        monkeypatch.delenv(f"EARNIE_{suffix}", raising=False)

    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "config.json").write_text(
        json.dumps({"earnie_data_model": 1, "live_scenario_id": "live"}),
        encoding="utf-8",
    )
    (config_dir / "components.json").write_text(
        json.dumps({"earnie_data_model": 1, "batteries": [], "pv_systems": []}),
        encoding="utf-8",
    )
    (config_dir / "tariffs.json").write_text(
        json.dumps(
            {
                "earnie_data_model": 2,
                "import_tariffs": [],
                "export_tariffs": [],
            }
        ),
        encoding="utf-8",
    )
    (config_dir / "config.minimal.json").write_text(
        json.dumps({"earnie_data_model": 1}),
        encoding="utf-8",
    )

    bootstrap.run()

    from runtime_store.data_model import CURRENT_DATA_MODEL

    config = json.loads((config_dir / "config.json").read_text(encoding="utf-8"))
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    minimal = json.loads((config_dir / "config.minimal.json").read_text(encoding="utf-8"))
    tariffs = json.loads((config_dir / "tariffs.json").read_text(encoding="utf-8"))
    assert config["earnie_data_model"] == 1
    assert components["earnie_data_model"] == 1
    assert tariffs["earnie_data_model"] == 2
    assert minimal["earnie_data_model"] == CURRENT_DATA_MODEL
