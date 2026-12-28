"""EHAL-Signalliste in EHAL-Com (``ui/ehal_signal_list.py``): Optionsschalter und Export."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from house_config.components_store import clear_components_doc_cache
from runtime_store.shadow.errors import ConfigReadOnlyError
from tests.apptest.helpers import assert_clean, file_snapshot, messages
from ui.auto_persist import SHADOW_READONLY_CAPTION

_SCRIPT = Path(__file__).parent / "scripts" / "run_form_signal_list.py"
_TIMEOUT_S = 30.0
_PREFIX = "ehal_sig_opt::"

# (Binding-Schlüssel, Datei "house" | "comp", Pfad zum ehal_bindings-Objekt in der Rohdatei)
SIGNALS = [
    ("ess.test_battery.get_ess_soc_max", "comp", ("batteries", 0, "ehal_bindings")),
    ("pv.test_pv.sens_pv_production_active", "comp", ("pv_systems", 0, "ehal_bindings")),
    ("inv.wr_main.get_inv_max_ac_power", "comp", ("inverters", 0, "ehal_bindings")),
    ("get_grid_export_power_limit", "house", ("plant", "ehal_bindings")),
    ("sens_power_consumers", "house", ("plant", "ehal_bindings")),
    ("heatpump.wp.sens_power_act", "house", ("profiles", 0, "consumers", 0, "ehal_bindings")),
]
_IDS = [signal[0] for signal in SIGNALS]
_REQUIRED_EHAL_ID = "ess.test_battery.sens_ess_soc"


def _run() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert_clean(at)
    return at


def _path(kind: str) -> Path:
    env = "EARNIE_HOUSE_PROFILES_PATH" if kind == "house" else "EARNIE_COMPONENTS_PATH"
    return Path(os.environ[env])


def _bindings(kind: str, steps: tuple) -> dict:
    node = json.loads(_path(kind).read_text(encoding="utf-8"))
    for step in steps[:-1]:
        node = node[step]
    return node.get(steps[-1], {})


def _toggle(at: AppTest, key: str, value: bool) -> AppTest:
    at.checkbox(key=_PREFIX + key).set_value(value)
    return at.run(timeout=_TIMEOUT_S)


def _row(at: AppTest, key: str) -> dict:
    frame = at.dataframe[0].value
    return frame[frame["EHAL-ID"].isin([key, f"grid.meter.{key}"])].iloc[0].to_dict()


# --- Ein/Aus überlebt Speichern und neue Session


@pytest.mark.parametrize("key,kind,steps", SIGNALS, ids=_IDS)
def test_t1_activation_is_persisted_and_shown_in_new_session(key, kind, steps) -> None:
    at = _toggle(_run(), key, True)

    assert_clean(at)
    assert not at.error
    assert _bindings(kind, steps)[key] == ""
    fresh = _run()
    assert fresh.checkbox(key=_PREFIX + key).value is True
    assert _row(fresh, key)["aktiviert"] == "ja"


@pytest.mark.parametrize("key,kind,steps", SIGNALS, ids=_IDS)
def test_t1_deactivation_removes_the_key(key, kind, steps) -> None:
    at = _toggle(_run(), key, True)

    at = _toggle(at, key, False)

    assert_clean(at)
    assert key not in _bindings(kind, steps)
    fresh = _run()
    assert fresh.checkbox(key=_PREFIX + key).value is False
    assert _row(fresh, key)["aktiviert"] == "nein"


def test_t5_several_toggles_in_one_run_are_all_persisted() -> None:
    at = _run()
    picks = [SIGNALS[0], SIGNALS[3], SIGNALS[5]]
    for key, _kind, _steps in picks:
        at.checkbox(key=_PREFIX + key).set_value(True)
    at.run(timeout=_TIMEOUT_S)

    assert_clean(at)
    for key, kind, steps in picks:
        assert key in _bindings(kind, steps), key


def test_other_bindings_stay_when_one_signal_is_toggled() -> None:
    at = _toggle(_run(), SIGNALS[3][0], True)
    at = _toggle(at, SIGNALS[4][0], True)

    _toggle(at, SIGNALS[3][0], False)

    plant = _bindings("house", ("plant", "ehal_bindings"))
    assert SIGNALS[3][0] not in plant and plant[SIGNALS[4][0]] == ""


# --- Tabelle und Pflichtsignale


def test_required_signals_have_no_switch_and_are_marked_required() -> None:
    at = _run()

    assert _PREFIX + _REQUIRED_EHAL_ID not in {c.key for c in at.checkbox}
    row = _row(at, _REQUIRED_EHAL_ID)
    assert row["Pflicht"] == "Pflicht" and row["aktiviert"] == "ja"
    assert row["Richtung"] == "Lesen"


def test_every_optional_row_has_a_switch_and_starts_off() -> None:
    at = _run()

    frame = at.dataframe[0].value
    optional = {i.removeprefix("grid.meter.") for i in frame[frame["Pflicht"] == "optional"]["EHAL-ID"]}
    switches = {c.key.removeprefix(_PREFIX): c.value for c in at.checkbox if c.key.startswith(_PREFIX)}
    assert set(switches) == optional - {"request_optimize"}
    assert not any(switches.values())


def test_activation_changes_the_match_text_of_the_row() -> None:
    key = "ess.test_battery.get_ess_soc_max"
    before = _row(_run(), key)

    after = _row(_toggle(_run(), key, True), key)

    assert "nicht aktiviert" in before["Match"]
    assert after["Match"] != before["Match"] and "nicht aktiviert" not in after["Match"]


# --- Filtern und Sortieren der Schalter


def _shown(at: AppTest) -> list[str]:
    return [c.label for c in at.checkbox if c.key.startswith(_PREFIX)]


def test_device_filter_and_order_change_only_the_shown_switches() -> None:
    hp, cp = _path("house"), _path("comp")
    at = _run()
    everything = _shown(at)
    before = (file_snapshot(hp), file_snapshot(cp))

    at.selectbox(key="ehal_sig_order").set_value("EHAL-ID (A–Z)").run(timeout=_TIMEOUT_S)
    assert_clean(at)
    ids = [label.split(" — ")[0] for label in _shown(at)]
    assert ids == sorted(ids, key=str.casefold) and sorted(_shown(at)) == sorted(everything)

    at.selectbox(key="ehal_sig_device").set_value("ess").run(timeout=_TIMEOUT_S)
    assert_clean(at)
    assert _shown(at) and set(_shown(at)) == {label for label in everything if label.startswith("ess.")}
    assert (file_snapshot(hp), file_snapshot(cp)) == before

    at.selectbox(key="ehal_sig_device").set_value("plant").run(timeout=_TIMEOUT_S)
    assert _shown(at) and all("." not in label.split(" — ")[0] for label in _shown(at))


def test_a_switch_works_while_the_list_is_filtered() -> None:
    key, kind, steps = SIGNALS[0]
    at = _run()
    at.selectbox(key="ehal_sig_device").set_value("ess").run(timeout=_TIMEOUT_S)

    at = _toggle(at, key, True)

    assert_clean(at)
    assert _bindings(kind, steps)[key] == ""
    assert at.selectbox(key="ehal_sig_device").value == "ess"


def test_a_device_that_no_longer_exists_shows_all_switches() -> None:
    at = AppTest.from_file(str(_SCRIPT))
    at.session_state["ehal_sig_device"] = "gone"
    at.run(timeout=_TIMEOUT_S)

    assert_clean(at)
    assert at.selectbox(key="ehal_sig_device").value == "alle"
    assert _shown(at) == _shown(_run())


def test_meaning_order_ignores_case_and_umlauts() -> None:
    from types import SimpleNamespace

    from ui.ehal_signal_list import sorted_signals

    rows = [SimpleNamespace(meaning=text, ehal_id="x") for text in ("Zeit", "Übertragung", "strom", "Ändern")]
    assert [r.meaning for r in sorted_signals(rows, "Bedeutung (A–Z)")] == ["Ändern", "strom", "Übertragung", "Zeit"]


# --- Export


@pytest.fixture
def export_spy(monkeypatch):
    calls: list[dict] = []

    def fake_build_export_zip(house, components, *, host, port, mode, token, backend):
        calls.append({"host": host, "port": port, "mode": mode, "backend": backend, "token": token})
        return b"PK-fake"

    monkeypatch.setattr("ui.ehal_signal_list.build_export_zip", fake_build_export_zip)
    monkeypatch.setattr("ui.ehal_signal_list._default_host", lambda: "192.168.1.10")
    for name in ("EARNIE_PUSH_TOKEN", "EARNIE_PILOT_PUSH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return calls


def _download_buttons(at: AppTest) -> list:
    return at.get("download_button")


def test_export_offers_download_with_default_host_port_and_mode(export_spy) -> None:
    at = _run()

    assert at.text_input(key="ehal_signal_export_host").value == "192.168.1.10"
    assert at.radio(key="ehal_signal_export_mode").value == "needed"
    assert len(_download_buttons(at)) == 1
    assert export_spy[-1] == {
        "host": "192.168.1.10",
        "port": 8541,
        "mode": "needed",
        "backend": "loxone",
        "token": "PUSH_TOKEN_HIER_ERSETZEN",
    }


def test_export_passes_changed_values_through(export_spy) -> None:
    at = _run()

    at.text_input(key="ehal_signal_export_host").set_value("  10.0.0.5 ")
    at.number_input(key="ehal_signal_export_port").set_value(9000)
    at.radio(key="ehal_signal_export_mode").set_value("all")
    at.run(timeout=_TIMEOUT_S)

    assert_clean(at)
    assert export_spy[-1] == {
        "host": "10.0.0.5",
        "port": 9000,
        "mode": "all",
        "backend": "loxone",
        "token": "PUSH_TOKEN_HIER_ERSETZEN",
    }


def test_export_carries_the_push_token_into_the_templates(export_spy, monkeypatch) -> None:
    """The export uses the push token from the environment or the entered one."""
    monkeypatch.setenv("EARNIE_PUSH_TOKEN", "tok_from_env_123")

    at = _run()

    assert at.text_input(key="ehal_signal_export_token").value == "tok_from_env_123"
    assert export_spy[-1]["token"] == "tok_from_env_123"

    at.text_input(key="ehal_signal_export_token").set_value("  other_tok  ").run(timeout=_TIMEOUT_S)

    assert_clean(at)
    assert export_spy[-1]["token"] == "other_tok"


def test_export_refuses_a_token_that_cannot_stand_in_a_url(export_spy) -> None:
    at = _run()
    calls = len(export_spy)

    at.text_input(key="ehal_signal_export_token").set_value("bad token&x").run(timeout=_TIMEOUT_S)

    assert not at.exception
    assert any("Push-Token" in text for text in messages(at)["error"])
    assert not _download_buttons(at)
    assert len(export_spy) == calls


def test_export_without_host_hides_download_and_shows_hint(export_spy) -> None:
    at = _run()

    at.text_input(key="ehal_signal_export_host").set_value("   ").run(timeout=_TIMEOUT_S)

    assert not _download_buttons(at)
    assert "Host eingeben, um den ZIP-Download freizuschalten." in messages(at)["caption"]


def test_export_error_is_shown_as_message_not_as_exception(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise ValueError("boom")

    monkeypatch.setattr("ui.ehal_signal_list.build_export_zip", boom)
    monkeypatch.setattr("ui.ehal_signal_list._default_host", lambda: "192.168.1.10")

    at = _run()

    assert messages(at)["error"] == ["Export fehlgeschlagen: boom"]
    assert not _download_buttons(at)


def test_export_settings_are_not_persisted(export_spy) -> None:
    at = _run()
    at.text_input(key="ehal_signal_export_host").set_value("10.0.0.5").run(timeout=_TIMEOUT_S)

    fresh = _run()

    assert fresh.text_input(key="ehal_signal_export_host").value == "192.168.1.10"


def test_page_render_does_not_write_config_files() -> None:
    hp, cp = _path("house"), _path("comp")
    first = _run()
    before = (file_snapshot(hp), file_snapshot(cp))

    _run()

    assert (file_snapshot(hp), file_snapshot(cp)) == before
    assert first.dataframe


# --- Shadow-Modus und unlesbare Konfiguration


def test_t3_shadow_mode_disables_the_switches_and_shows_the_hint(monkeypatch) -> None:
    monkeypatch.setenv("EARNIE_SHADOW", "1")
    hp, cp = _path("house"), _path("comp")
    before = (file_snapshot(hp), file_snapshot(cp))

    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)

    assert_clean(at)
    switches = [c for c in at.checkbox if c.key.startswith(_PREFIX)]
    assert switches and all(c.disabled for c in switches)
    assert SHADOW_READONLY_CAPTION in messages(at)["caption"]
    assert (file_snapshot(hp), file_snapshot(cp)) == before


def test_t3_read_only_write_error_is_shown_as_hint_not_as_exception(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise ConfigReadOnlyError("config schreibgeschützt")

    monkeypatch.setattr("ui.ehal_signal_list._persist_docs", refuse)
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)

    at = _toggle(at, "get_grid_export_power_limit", True)

    assert_clean(at)
    assert SHADOW_READONLY_CAPTION in messages(at)["caption"]


@pytest.fixture
def broken_components():
    """Eine unlesbare ``components.json``; der Originalinhalt wird nach dem Test wiederhergestellt."""
    path = _path("comp")
    original = path.read_bytes()
    path.write_text("{ das ist kein json", encoding="utf-8")
    clear_components_doc_cache()
    yield path
    path.write_bytes(original)
    clear_components_doc_cache()


def test_t3_unreadable_components_file_is_reported(broken_components) -> None:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)

    assert not at.exception
    assert messages(at)["error"], "unlesbare components.json muss als Fehler sichtbar sein"
    assert not at.dataframe, "ohne lesbare Konfiguration keine (unvollständige) Tabelle"


def test_t3_toggle_never_overwrites_an_unreadable_components_file(broken_components) -> None:
    before = broken_components.read_bytes()

    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)

    assert not at.exception
    assert not [c for c in at.checkbox if c.key.startswith(_PREFIX)], "keine Schalter ohne lesbare Konfiguration"
    assert broken_components.read_bytes() == before


def test_export_caption_points_to_the_ha_yaml_package_on_the_ha_backend(
    export_spy, monkeypatch
) -> None:
    """Issue #60: on the HA backend the export caption names the HA Push-Carrier."""
    monkeypatch.setattr("ui.ehal_signal_list.active_ehal_backend", lambda: "ha")

    at = _run()

    captions = " ".join(messages(at)["caption"])
    assert "HA Push-Carrier" in captions
    assert "folgt" not in captions
    assert "P5c" not in captions


def test_stale_switch_state_never_changes_the_config() -> None:
    """A stale switch state from an old tab leaves the config unchanged."""
    key, kind, steps = SIGNALS[5]
    _toggle(_run(), key, True)
    before = _path(kind).read_text(encoding="utf-8")

    at = AppTest.from_file(str(_SCRIPT))
    at.session_state[_PREFIX + key] = False
    at.run(timeout=_TIMEOUT_S)

    assert_clean(at)
    assert _path(kind).read_text(encoding="utf-8") == before
    assert _bindings(kind, steps)[key] == ""
    assert at.checkbox(key=_PREFIX + key).value is True
