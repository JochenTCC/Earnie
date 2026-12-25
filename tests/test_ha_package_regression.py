"""Regression tests for the Home Assistant package: Huawei force, digital push, CLI (code review December 2026)."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from jinja2 import Environment

from integrations.ha_carrier_yaml import build_carrier_yaml

_SHARE = Path(__file__).resolve().parents[1] / "share" / "config"
_POWER = "ess.house.set_ess_active_power"
_STATUS = "sensor.earnie_ehal_status"


class _Loader(yaml.SafeLoader):
    """Home Assistant tags (``!secret``) as plain text."""


_Loader.add_multi_constructor("!", lambda loader, _suffix, node: loader.construct_scalar(node))


class _Stop(Exception):
    pass


def _is_number(value: Any) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return True


def _package(duration: int | None = 20, *, batteries: tuple[str, ...] = ("house",)) -> list[dict[str, Any]]:
    force = {"driver": "huawei_solar", "device_id": "dev-1", "duration_min": duration}
    house = {
        "plant": {"ehal_bindings": {"sens_absent_mode": ""}, **({"ha_ess_force": force} if duration else {})},
        "consumers": [],
    }
    components = {
        "batteries": [
            {"id": name, "type": "house", "ehal_bindings": {f"ess.{name}.set_ess_active_power": ""}} for name in batteries
        ]
    }
    text = build_carrier_yaml(house, components, earnie_host="h", earnie_port=8541, token="T", repeat_s=10.0, boolean_invert={})
    return yaml.load(text, _Loader)["automation"]


def _automation(package: list[dict[str, Any]], auto_id: str) -> dict[str, Any]:
    return next(auto for auto in package if auto["id"] == auto_id)


def _run(automation: dict[str, Any], *, attributes: dict[str, Any] | None = None, state: str = "", trigger: str = "0") -> list[dict[str, Any]]:
    """The service calls of one run (only the action kinds these automations use)."""
    env = Environment()
    env.filters["is_number"] = _is_number
    env.globals.update(
        state_attr=lambda entity, name: (attributes or {}).get(name) if entity == _STATUS else None,
        states=lambda _entity: state,
        is_state=lambda _entity, wanted: state == wanted,
    )
    variables: dict[str, Any] = {"trigger": {"id": trigger}}
    calls: list[dict[str, Any]] = []

    def native(template: str) -> Any:
        match = re.fullmatch(r"\{\{(.*)\}\}", template.strip(), re.DOTALL)
        assert match, template
        return env.compile_expression(match.group(1).strip(), undefined_to_none=True)(**variables)

    def walk(actions: list[dict[str, Any]]) -> None:
        for action in actions:
            if "variables" in action:
                variables.update({name: native(template) for name, template in action["variables"].items()})
            elif "if" in action:
                hit = all(native(condition["value_template"]) for condition in action["if"])
                walk(action["then"] if hit else action.get("else", []))
            elif "stop" in action:
                raise _Stop
            else:
                calls.append(action)

    try:
        walk(automation["actions"])
    except _Stop:
        pass
    return calls


def _names(calls: list[dict[str, Any]]) -> list[str]:
    return [call["action"] for call in calls]


# --- Huawei force ends after its duration although the power stays the same ---------------------------------------


@pytest.mark.parametrize("duration", [1, 2, 3, 20, 1440])
def test_a_force_is_renewed_before_its_duration_ends(duration):
    automation = _automation(_package(duration), "earnie_ha_ess_force_ess_house_set_ess_active_power")
    pattern = next(trigger for trigger in automation["triggers"] if trigger["trigger"] == "time_pattern")
    seconds = int(pattern["seconds"][1:]) if "seconds" in pattern else 60 * int(pattern["minutes"][1:])
    assert 0 < seconds < 60 * duration
    calls = _run(automation, attributes={_POWER: -5000}, trigger=pattern["id"])
    assert _names(calls) == ["huawei_solar.forcible_charge"]
    assert calls[0]["data"]["duration"] == duration


def test_a_restart_of_home_assistant_applies_the_force_again():
    automation = _automation(_package(), "earnie_ha_ess_force_ess_house_set_ess_active_power")
    assert {"trigger": "homeassistant", "event": "start"} in automation["triggers"]


@pytest.mark.parametrize(
    ("power", "changed", "renewed"),
    [
        (-5000, ["huawei_solar.forcible_charge"], ["huawei_solar.forcible_charge"]),
        (3000, ["huawei_solar.forcible_discharge"], ["huawei_solar.forcible_discharge"]),
        (0, ["huawei_solar.stop_forcible_charge"], []),
        (None, [], []),
        ("unavailable", [], []),
    ],
)
def test_the_force_follows_only_a_published_value(power, changed, renewed):
    automation = _automation(_package(), "earnie_ha_ess_force_ess_house_set_ess_active_power")
    attributes = {} if power is None else {_POWER: power}
    assert _names(_run(automation, attributes=attributes)) == changed
    assert _names(_run(automation, attributes=attributes, trigger="renew")) == renewed


def test_a_second_battery_of_the_catalogue_does_not_end_the_force():
    package = _package(batteries=("house", "old"))
    calls = []
    for name in ("house", "old"):
        automation = _automation(package, f"earnie_ha_ess_force_ess_{name}_set_ess_active_power")
        calls += _names(_run(automation, attributes={_POWER: -5000}, trigger="renew"))
    assert calls == ["huawei_solar.forcible_charge"]


# --- digital push while the entity is unavailable -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "suffix"),
    [("on", "_on"), ("off", "_off"), ("1", "_on"), ("0", "_off"), ("unavailable", None), ("unknown", None), ("", None)],
)
def test_an_unavailable_digital_entity_pushes_nothing(state, suffix):
    package = _package(None)
    automation = next(auto for auto in package if auto["id"].endswith("sens_absent_mode"))
    names = _names(_run(automation, state=state))
    if suffix is None:
        assert names == ["system_log.write"]
    else:
        assert len(names) == 1
        assert names[0].startswith("rest_command.")
        assert names[0].endswith(suffix)


# --- the CLI package lacked the setpoints of an EV at a fixed wallbox ------------------------------------------------


def test_the_cli_package_contains_the_setpoints_of_a_fixed_wallbox(tmp_path):
    from scripts.ha_carrier_yaml_gen import main

    for name in ("house_profiles", "components", "config"):
        shutil.copy(_SHARE / f"{name}.example.json", tmp_path / f"{name}.json")
    out = tmp_path / "package.yaml"
    assert main(["--config-dir", str(tmp_path), "--host", "h", "--out", str(out)]) == 0
    package = yaml.load(out.read_text(encoding="utf-8"), _Loader)
    assert [auto["id"] for auto in package["automation"] if auto["id"].startswith("earnie_setpoint_evcs_")]
