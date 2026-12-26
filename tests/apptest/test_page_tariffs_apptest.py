"""AppTest-Smoketests für die Seite Tarife (eingebetteter Earnie-TarEd-Editor, Earnie-TarEd P7)."""
from __future__ import annotations

import json
import os
from dataclasses import fields
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.apptest.helpers import select_table_rows

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_tariffs.py"
_SCENARIO_SCRIPT = Path(__file__).parent / "scripts" / "run_page_scenario_editor.py"
_PREFIX = "earnie.tariffs."


def _config_dir() -> Path:
    return Path(os.environ["EARNIE_TARIFFS_PATH"]).parent


def _start() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT), default_timeout=60).run()
    assert not at.exception
    return at


def _form_key(at: AppTest, name: str) -> str:
    return f"{_PREFIX}{at.session_state[_PREFIX + 'ui.ver']}.{name}"


def test_renders_with_profile_select_and_read_only_house():
    at = _start()
    assert at.title[0].value == "💶 Tarife"
    assert any(sb.label == "Hausprofil" for sb in at.selectbox)
    captions = " ".join(c.value for c in at.caption)
    assert "Hausprofil „" in captions
    assert "Diese Werte kommen aus dem Hausprofil" in captions
    assert not (_config_dir() / "house.json").exists()


def test_editor_keys_stay_behind_the_prefix():
    at = _start()
    at.button(key=_PREFIX + "new.import").click().run()
    widgets = [
        *at.button, *at.selectbox, *at.text_input, *at.text_area, *at.number_input,
        *at.checkbox, *at.radio, *at.multiselect,
    ]
    keys = {w.key for w in widgets if w.key}
    leaked = sorted(k for k in keys if not k.startswith((_PREFIX, "tariffs_page_")))
    assert leaked == []
    assert any(k.startswith(_PREFIX) for k in keys)


def test_created_user_tariff_is_saved_and_selectable_in_scenarios():
    at = _start()
    at.button(key=_PREFIX + "new.import").click().run()
    at.text_input(key=_form_key(at, "label")).set_value("Mein Fixtarif").run()
    at.number_input(key=_form_key(at, "price")).set_value(24.5).run()
    assert not at.exception
    at.button(key=_PREFIX + "ui.save").click().run()
    assert not at.exception
    saved = json.loads((_config_dir() / "user_tariffs.json").read_text(encoding="utf-8"))
    assert saved["tariff_format"] == 1
    (tariff,) = saved["import_tariffs"]
    assert (tariff["id"], tariff["fix_cent_kwh"]) == ("user_mein_fixtarif", 24.5)
    assert any("user_mein_fixtarif" in s.value for s in at.success)

    scenarios = AppTest.from_file(str(_SCENARIO_SCRIPT), default_timeout=60).run()
    assert not scenarios.exception
    options = next(sb for sb in scenarios.selectbox if sb.label == "Bezugstarif").options
    assert "Mein Fixtarif · Benutzertarif" in options


def test_request_opens_the_user_tariff():
    from ui.pages.page_tariffs import REQUEST_KEY

    (_config_dir() / "user_tariffs.json").write_text(
        json.dumps(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": "user_offen", "label": "Offener Tarif", "type": "fixed_cent",
                        "land": "AT", "supplier_id": "user_me", "fix_cent_kwh": 21.0,
                        "vat_percent": 20,
                    }
                ],
                "export_tariffs": [],
            }
        ),
        encoding="utf-8",
    )
    at = AppTest.from_file(str(_SCRIPT), default_timeout=60)
    at.session_state[REQUEST_KEY] = {"profile_id": None, "open": ("import", "user_offen")}
    at.run()
    assert not at.exception
    assert at.text_input(key=_form_key(at, "label")).value == "Offener Tarif"


def test_request_for_an_unknown_tariff_shows_an_error():
    from ui.pages.page_tariffs import REQUEST_KEY

    at = AppTest.from_file(str(_SCRIPT), default_timeout=60)
    at.session_state[REQUEST_KEY] = {"profile_id": None, "open": ("import", "user_fehlt")}
    at.run()
    assert not at.exception
    assert any("user_fehlt" in e.value for e in at.error)


def _write_user_tariff(tariff_id: str = "user_offen") -> None:
    (_config_dir() / "user_tariffs.json").write_text(
        json.dumps(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": tariff_id, "label": "Offener Tarif", "type": "fixed_cent",
                        "land": "AT", "supplier_id": "user_me", "fix_cent_kwh": 21.0,
                        "vat_percent": 20,
                    }
                ],
                "export_tariffs": [],
            }
        ),
        encoding="utf-8",
    )


def _use_in_scenario(scenario_id: str, tariff_id: str) -> None:
    path = Path(os.environ["EARNIE_BACKTESTING_SCENARIOS_PATH"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    for entry in doc["scenarios"]:
        if entry["id"] == scenario_id:
            entry["settings"]["import_tariff_id"] = tariff_id
    path.write_text(json.dumps(doc), encoding="utf-8")


def _user_ids() -> list[str]:
    doc = json.loads((_config_dir() / "user_tariffs.json").read_text(encoding="utf-8"))
    return [t["id"] for t in doc["import_tariffs"]]


def _consent_file() -> Path:
    from runtime_store.persist_paths import tariff_share_state_file

    return Path(tariff_share_state_file())


def test_share_section_is_off_and_opt_in_without_consent():
    _write_user_tariff()
    at = _start()
    assert at.toggle(key="tariffs_page_share_consent").value is False
    assert not _consent_file().exists()
    captions = " ".join(c.value for c in at.caption)
    assert "Es wird nichts geteilt, bevor du einen Tarif auswählst." in captions
    assert "Teilen ist aus:" in captions
    assert "Ohne Zustimmung sendet und fragt der Editor nichts" in captions
    assert at.checkbox(key=_PREFIX + "share.import.user_offen").value is False
    assert at.button(key=_PREFIX + "share.send").disabled


def test_consent_turns_the_transport_on_and_revoking_turns_it_off(monkeypatch):
    # A closed local port: nothing in this test may reach the real tariff database.
    monkeypatch.setenv("TARED_EXCHANGE_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("TARED_EXCHANGE_OFF", raising=False)
    monkeypatch.delenv("EARNIE_OFFLINE", raising=False)
    _write_user_tariff()
    at = _start()
    at.toggle(key="tariffs_page_share_consent").set_value(True).run()
    assert not at.exception
    assert json.loads(_consent_file().read_text(encoding="utf-8"))["consent"] == "on"
    captions = " ".join(c.value for c in at.caption)
    assert "Teilen ist aus:" not in captions
    # Still opt-in: consent alone selects nothing.
    assert at.checkbox(key=_PREFIX + "share.import.user_offen").value is False
    at.checkbox(key=_PREFIX + "share.import.user_offen").check().run()
    assert not at.button(key=_PREFIX + "share.send").disabled

    at.toggle(key="tariffs_page_share_consent").set_value(False).run()
    assert not at.exception
    assert json.loads(_consent_file().read_text(encoding="utf-8"))["consent"] == "off"
    assert "Teilen ist aus:" in " ".join(c.value for c in at.caption)
    assert at.button(key=_PREFIX + "share.send").disabled


def test_tared_off_switch_wins_over_consent(monkeypatch):
    from runtime_store.tariff_share_consent import set_consent

    monkeypatch.setenv("TARED_EXCHANGE_OFF", "1")
    set_consent("on")
    _write_user_tariff()
    at = _start()
    assert at.toggle(key="tariffs_page_share_consent").value is True
    captions = " ".join(c.value for c in at.caption)
    assert "TARED_EXCHANGE_OFF=1" in captions
    assert "Teilen ist aus:" in captions


def _delete_in_overview(at: AppTest, tariff_id: str = "user_offen") -> None:
    """Delete route of the tariff overview: switch to it, select the row, click delete."""
    at.segmented_control(key=_PREFIX + "view.switch").set_value("overview").run()
    select_table_rows(at, _PREFIX + "ov.import.table.", [f"own:{tariff_id}"])
    button = at.button(key=_PREFIX + "ov.import.delete")
    assert not button.disabled, button.help
    button.click().run()


def test_unused_user_tariff_is_deleted_without_asking():
    _write_user_tariff()
    at = _start()
    _delete_in_overview(at)
    assert not at.exception
    assert _user_ids() == []
    assert not at.error, [e.value for e in at.error]


def test_delete_of_a_used_user_tariff_names_the_scenarios_and_waits():
    _write_user_tariff()
    _use_in_scenario("entity_test", "user_offen")
    at = _start()
    _delete_in_overview(at)
    assert not at.exception
    assert _user_ids() == ["user_offen"]
    (warning,) = [w.value for w in at.warning if "user_offen" in w.value]
    assert "Bezugstarif in Szenario entity_test" in warning
    at.button(key=_PREFIX + "delete.cancel").click().run()
    assert _user_ids() == ["user_offen"]


def test_confirmed_delete_reports_the_scenario_in_the_plausibility_check():
    _write_user_tariff()
    _use_in_scenario("entity_test", "user_offen")
    at = _start()
    _delete_in_overview(at)
    at.button(key=_PREFIX + "delete.confirm").click().run()
    assert not at.exception
    assert _user_ids() == []
    errors = " ".join(e.value for e in at.error)
    assert "Szenario 'entity_test': unbekannte import_tariff_id 'user_offen'" in errors
    at.run()  # the check runs once per write, not on every rerun
    assert not at.error


def test_save_runs_the_plausibility_check_once_without_findings():
    from ui.pages import page_tariffs

    at = _start()
    at.button(key=_PREFIX + "new.import").click().run()
    at.text_input(key=_form_key(at, "label")).set_value("Mein Fixtarif").run()
    at.number_input(key=_form_key(at, "price")).set_value(24.5).run()
    at.button(key=_PREFIX + "ui.save").click().run()
    assert not at.exception
    assert page_tariffs._CHECK_KEY not in at.session_state
    assert not at.error, [e.value for e in at.error]


def _write_monthly_export(cent: float) -> bytes:
    path = _config_dir() / "user_tariffs.json"
    today = date.today()  # the preview prices the current month
    rates = [{"year": today.year, "month": today.month, "tariff_cent_kwh": cent}]
    tariff = {
        "id": "user_monat", "label": "Monatstarif", "type": "monthly_table", "land": "AT",
        "supplier_id": "user_me", "monthly_rates": rates, "vat_percent": 0,
    }  # fmt: skip
    document = {"tariff_format": 1, "import_tariffs": [], "export_tariffs": [tariff]}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path.read_bytes()


def _open_monthly_export(cent: float) -> tuple[AppTest, bytes]:
    from ui.pages.page_tariffs import REQUEST_KEY

    before = _write_monthly_export(cent)
    at = AppTest.from_file(str(_SCRIPT), default_timeout=60)
    at.session_state[REQUEST_KEY] = {"profile_id": None, "open": ("export", "user_monat")}
    at.run()
    assert not at.exception
    return at, before


def _editor_has_save_guard() -> bool:
    from tared.ui.config import UiConfig

    return "save_guard" in {field.name for field in fields(UiConfig)}


@pytest.mark.skipif(
    not _editor_has_save_guard(),
    reason="Earnie-TarEd v0.1.20 has no save_guard; runs once the pinned release has it",
)
def test_a_monthly_feed_in_rate_of_zero_is_refused_before_saving():
    """It was saved, and then no page that reads the tariffs loaded any more."""
    at, before = _open_monthly_export(0.0)
    month = date.today().strftime("%m/%Y")
    assert any(f"Monatspreis für {month} muss über 0 ct/kWh liegen" in e.value for e in at.error)
    assert not [b for b in at.button if b.key == _PREFIX + "ui.save"]
    assert (_config_dir() / "user_tariffs.json").read_bytes() == before


def test_a_positive_monthly_feed_in_rate_can_be_saved():
    at, _before = _open_monthly_export(7.5)
    assert not at.error
    at.button(key=_PREFIX + "ui.save").click().run()
    assert not at.exception and not at.error
