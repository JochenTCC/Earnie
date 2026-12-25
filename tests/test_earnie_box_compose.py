"""The Earnie-Box Compose stack: no OpenEMS UI, no scenario explorer, restarts after power loss."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BOX = ROOT / "docker/compose/earnie-box.yml"
TEST_UI = ROOT / "docker/compose/earnie-box.test-ui.yml"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _env(service: dict) -> dict[str, str]:
    env = service["environment"]
    assert isinstance(env, dict), "box compose uses the mapping form for environment"
    return {key: str(value) for key, value in env.items()}


def test_box_runs_without_openems_ui() -> None:
    services = _load(BOX)["services"]
    assert set(services) == {"earnie", "openems-edge"}
    images = [svc["image"] for svc in services.values()]
    assert not any("openems/ui" in image for image in images)


def test_box_ui_modes_exclude_scenario_explorer() -> None:
    modes = _env(_load(BOX)["services"]["earnie"])["EARNIE_UI_MODES"].split(",")
    assert modes == ["sunset2sunset", "live_environment"]


def test_box_services_restart_after_reboot() -> None:
    for name, svc in _load(BOX)["services"].items():
        assert svc["restart"] == "unless-stopped", name


def test_box_limits_container_logs() -> None:
    for name, svc in _load(BOX)["services"].items():
        logging = svc["logging"]
        assert logging["driver"] == "local", name
        assert logging["options"]["max-size"], name


def test_box_keeps_openems_rest_off_the_lan() -> None:
    ports = _load(BOX)["services"]["openems-edge"]["ports"]
    rest = [p for p in ports if str(p).endswith(":8084")]
    assert rest == ["127.0.0.1:8084:8084"]


def test_box_earnie_skips_loxone_checks() -> None:
    env = _env(_load(BOX)["services"]["earnie"])
    assert env["EARNIE_VERIFY_LOXONE_ON_START"] == "0"
    assert env["EARNIE_AUTO_START_MAIN"] == "1"


def test_test_ui_override_only_adds_ui_and_websocket() -> None:
    services = _load(TEST_UI)["services"]
    assert set(services) == {"openems-edge", "openems-ui"}
    assert services["openems-edge"] == {"ports": ["8085:8085"]}
    assert services["openems-ui"]["image"].startswith("openems/ui-edge:")


def test_box_container_names_differ_from_lab() -> None:
    lab = _load(ROOT / "docker/compose/openems-lab.yml")["services"]
    lab_names = {svc.get("container_name") for svc in lab.values()}
    box_names = {
        svc.get("container_name")
        for path in (BOX, TEST_UI)
        for svc in _load(path)["services"].values()
        if svc.get("container_name")
    }
    assert box_names.isdisjoint(lab_names)


def test_test_ui_pins_same_openems_version_as_box() -> None:
    edge_tag = _load(BOX)["services"]["openems-edge"]["image"].split(":", 1)[1]
    ui_tag = _load(TEST_UI)["services"]["openems-ui"]["image"].split(":", 1)[1]
    assert edge_tag == ui_tag


def test_web_ui_override_only_changes_image_ui_and_java_heap() -> None:
    services = _load(ROOT / "docker/compose/earnie-box.web-ui.yml")["services"]
    assert set(services) == {"earnie", "openems-edge"}
    assert set(services["earnie"]) == {"image", "build", "environment"}
    assert _env(services["earnie"]) == {"EARNIE_UI": "${EARNIE_UI:-web}"}
    assert set(services["openems-edge"]) == {"environment"}
    assert set(_env(services["openems-edge"])) == {"JAVA_TOOL_OPTIONS"}
