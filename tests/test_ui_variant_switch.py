"""Development switch between the Streamlit UI and the web UI (``EARNIE_UI_SWITCH=1``)."""
from __future__ import annotations

import socket
import sys

import pytest

from runtime_store import ui_variant
from scripts import run_web
from ui.web import service


@pytest.fixture
def switch(monkeypatch, tmp_path):
    monkeypatch.setattr(ui_variant, "variant_path", lambda: tmp_path / "runtime" / "ui_variant")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "orig_argv", ["python", "-m", "scripts.run_streamlit"])
    monkeypatch.setenv("EARNIE_UI_SWITCH", "1")
    monkeypatch.setenv("EARNIE_UI", "streamlit")
    return tmp_path


def test_choice_outlives_the_process_and_beats_the_variable(switch, monkeypatch):
    assert run_web.web_ui_selected() is False
    ui_variant.choose(ui_variant.WEB)
    assert run_web.web_ui_selected() is True
    monkeypatch.setenv("EARNIE_UI", "web")
    ui_variant.choose(ui_variant.STREAMLIT)
    assert run_web.web_ui_selected() is False


def test_without_the_variable_the_choice_does_nothing(switch, monkeypatch):
    ui_variant.choose(ui_variant.WEB)
    monkeypatch.delenv("EARNIE_UI_SWITCH")
    assert run_web.web_ui_selected() is False
    assert not ui_variant.switch_available()
    with pytest.raises(ValueError, match="EARNIE_UI_SWITCH"):
        ui_variant.choose(ui_variant.STREAMLIT)


def test_no_switch_in_an_image_without_streamlit(switch, monkeypatch):
    monkeypatch.setattr(ui_variant.importlib.util, "find_spec", lambda _name: None)
    assert not ui_variant.switch_available()


def test_unknown_choice_stops_with_the_file_named(switch):
    ui_variant.choose(ui_variant.WEB)
    ui_variant.variant_path().write_text("beides", encoding="utf-8")
    with pytest.raises(ValueError, match="ui_variant"):
        run_web.web_ui_selected()


def test_web_page_switches_to_streamlit(switch, monkeypatch):
    restarts: list = []
    monkeypatch.setattr(ui_variant, "restart_with_chosen_variant", lambda: restarts.append(1))
    monkeypatch.setattr(service, "page", lambda message=None: {"message": message})
    answer = service.change({"kind": "switch_ui"})
    assert answer["switching"] and not answer["restarting"]
    assert ui_variant.chosen_variant() == ui_variant.STREAMLIT and restarts == [1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the switch exists on Linux only")
def test_the_port_of_streamlit_is_free_for_the_next_process(monkeypatch):
    with socket.socket() as listening:
        listening.set_inheritable(True)
        monkeypatch.setattr(ui_variant.os, "execv", lambda *_args: None)
        ui_variant._replace_process()
        assert not listening.get_inheritable()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the switch exists on Linux only")
def test_the_web_port_does_not_reach_streamlit(monkeypatch):
    replaced: list = []
    monkeypatch.setenv("EARNIE_WEB_UI_PORT", "8501")
    monkeypatch.setattr(ui_variant.os, "execv", lambda *args: replaced.append(args))
    ui_variant._replace_process()
    assert replaced and "EARNIE_WEB_UI_PORT" not in ui_variant.os.environ
