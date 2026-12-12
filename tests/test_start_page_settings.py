"""Start page setting (Cockpit P1): ``ui.start_page`` and ``EARNIE_DEFAULT_START_PAGE``."""
from __future__ import annotations

import json

import pytest

from settings.system_settings import load_ui_start_page, set_ui_start_page


def test_unset_everywhere_is_monitor():
    assert load_ui_start_page({}, environ={}) == "monitor"


@pytest.mark.parametrize("value", ["cockpit", "monitor", " Cockpit "])
def test_packaging_default_from_env(value):
    expected = value.strip().lower()
    assert load_ui_start_page({}, environ={"EARNIE_DEFAULT_START_PAGE": value}) == expected


def test_invalid_env_value_is_an_error_not_monitor():
    with pytest.raises(ValueError, match="EARNIE_DEFAULT_START_PAGE"):
        load_ui_start_page({}, environ={"EARNIE_DEFAULT_START_PAGE": "home"})


def test_invalid_env_value_is_an_error_even_with_a_user_choice():
    raw = {"ui": {"start_page": "monitor"}}
    with pytest.raises(ValueError, match="EARNIE_DEFAULT_START_PAGE"):
        load_ui_start_page(raw, environ={"EARNIE_DEFAULT_START_PAGE": "home"})


def test_user_choice_overrides_env():
    raw = {"ui": {"start_page": "monitor"}}
    env = {"EARNIE_DEFAULT_START_PAGE": "cockpit"}
    assert load_ui_start_page(raw, environ=env) == "monitor"


@pytest.mark.parametrize("value", ["home", 1, True, ""])
def test_invalid_config_value_is_an_error(value):
    with pytest.raises(ValueError, match="ui.start_page"):
        load_ui_start_page({"ui": {"start_page": value}}, environ={})


def test_set_writes_ui_start_page_and_keeps_other_keys(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"ui": {"streamlit_port": 8501}, "system": {"loop_timeout": 900}}))
    set_ui_start_page(str(path), "cockpit")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ui"] == {"streamlit_port": 8501, "start_page": "cockpit"}
    assert data["system"] == {"loop_timeout": 900}
    assert load_ui_start_page(data, environ={}) == "cockpit"


def test_set_creates_ui_block(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}")
    set_ui_start_page(str(path), "monitor")
    assert json.loads(path.read_text(encoding="utf-8"))["ui"] == {"start_page": "monitor"}


def test_set_refuses_unknown_page(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}")
    with pytest.raises(ValueError):
        set_ui_start_page(str(path), "home")
    assert json.loads(path.read_text(encoding="utf-8")) == {}
