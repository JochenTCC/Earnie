"""Loxone VI/VO templates and HA package: units, push token, CLI output, battery mode."""
from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import yaml

from ehal.push_signals import Signal
from integrations.ha_carrier_automations import _watchdog_automation
from integrations.ha_carrier_yaml import build_carrier_yaml
from scripts import pilot_vi_template_gen as vi
from scripts import pilot_vo_template_gen as vo

_MODE = "ess.haus.set_ess_mode"
_ACTIVE = "ess.haus.set_ess_active_power"
_DISCHARGE = "ess.haus.set_ess_discharge_power_limit"


def _signal(ehal_id: str) -> Signal:
    return Signal(group="X", ehal_id=ehal_id, old_name="", title=ehal_id.replace(".", "_"), digital=False)


@pytest.mark.parametrize(
    ("ehal_id", "unit", "def_val"),
    [
        ("inv.wr.set_inv_ac_power_limit", "<v.3> kW", "22"),
        ("ess.haus.set_ess_target_soc", "<v.1> %", "0"),
        ("ess.haus.set_ess_min_soc", "<v.1> %", "0"),
        (_MODE, "<v>", "0"),
    ],
)
def test_vi_template_shows_unit_and_default_of_the_signal(ehal_id: str, unit: str, def_val: str) -> None:
    text = vi.render_template("X", [_signal(ehal_id)], host="h", port=8541)
    cmd = next(c for c in ET.fromstring(text.encode("utf-8")) if c.tag == "VirtualInHttpCmd")
    assert cmd.get("Unit") == unit
    assert cmd.get("DefVal") == def_val


def _run_vo_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str) -> Path:
    out = tmp_path / "out"
    monkeypatch.setattr(
        "sys.argv", ["pilot_vo_template_gen", "--host", "10.0.0.1", "--out-dir", str(out), *args]
    )
    assert vo.main() == 0
    return out


def _empty_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config"
    cfg.mkdir()
    house = {"plant": {"ehal_bindings": {"sens_grid_power_active": ""}}, "profiles": {}}
    (cfg / "house_profiles.json").write_text(json.dumps(house), encoding="utf-8")
    (cfg / "components.json").write_text("{}", encoding="utf-8")
    return cfg


def test_vo_cli_writes_the_status_template_on_the_daemon_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = _run_vo_cli(tmp_path, monkeypatch, "--config-dir", str(_empty_config(tmp_path)))

    for path in out.glob("VO_Earnie_*.xml"):
        assert ET.parse(path).getroot().get("Address") == "http://10.0.0.1:8541", path.name
    status = ET.parse(out / "VO_Earnie_Status.xml").getroot()
    assert [c.get("CmdOn") for c in status if c.tag == "VirtualOutCmd"] == ["/ehal/loxone/request_optimize"]
    with open(out / "Earnie-VO-Signalliste.csv", encoding="utf-8-sig", newline="") as handle:
        files = [row[0] for row in csv.reader(handle, delimiter=";")]
    assert files.count("VO_Earnie_Status.xml") == 1


def test_vo_cli_grid_phases_writes_no_status_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = _run_vo_cli(tmp_path, monkeypatch, "--grid-phases")

    assert [p.name for p in out.glob("*.xml")] == ["VO_Earnie_Netz_Phasen.xml"]


@pytest.mark.parametrize("token", ["abc+def=/x", "a&b#c", "{{ 1 }}%2B", "kurz"])
def test_ha_package_token_arrives_unchanged(token: str) -> None:
    house = {"plant": {"ehal_bindings": {"sens_grid_power_active": ""}}, "profiles": {}}
    package = yaml.safe_load(
        build_carrier_yaml(
            house, {}, earnie_host="h", earnie_port=8541, token=token, boolean_invert={}
        )
    )
    urls = [cmd["url"] for cmd in package["rest_command"].values()]
    urls.append(package["sensor"][0]["resource"])
    for url in urls:
        parsed = urlparse(url)
        assert parsed.fragment == ""
        assert parse_qs(parsed.query) == {"t": [token]}


@pytest.mark.parametrize(
    ("fail_safe", "skipped"),
    [
        ({_ACTIVE: -1500.0, _DISCHARGE: 5000.0}, _DISCHARGE),
        ({_ACTIVE: 5.0, _DISCHARGE: 0.0}, _ACTIVE),
    ],
)
def test_one_skipped_battery_value_sets_the_mode_to_automatik(
    fail_safe: dict[str, float], skipped: str
) -> None:
    lines = _watchdog_automation(
        [_signal(_ACTIVE), _signal(_DISCHARGE), _signal(_MODE)],
        None,
        timeout_s=300,
        fail_safe=fail_safe,
        boolean_invert={},
    )
    actions = yaml.safe_load("\n".join(lines))[0]["actions"]
    entity = "ENTITY_" + skipped.replace(".", "_")
    branch = next(
        a for a in actions if "else" in a and a["else"][0]["target"]["entity_id"] == entity
    )
    assert branch["then"][-1]["target"]["entity_id"] == "ENTITY_" + _MODE.replace(".", "_")
    assert branch["then"][-1]["data"]["value"] == 0
