"""The exported topic contract is what Earnie reads and publishes, complete and without secrets."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import timezone
from pathlib import Path

import jsonschema
import pytest

from ehal import loxone_push_source
from ehal.field_catalog import EVCS_MODE_VALUES
from ehal.heat_fields import OPERATING_MODES
from ehal.profiles import list_device_roles
from ehal.qualified_ids import field_kind
from ehal.signal_catalog import _role_kinds, set_binding_activation
from ehal.signal_list import build_signal_rows
from ehal.validate import schema_path
from house_config.components_store import load_components_document
from house_config.ha_fail_safe import CHOICE_FAIL_SAFE_VALUES
from house_config.profiles_store import load_house_profiles_document
from house_sim.device_sim import smarthome
from integrations import ehal_debug_fields, ehal_transport, ehal_write, mqtt_contract
from integrations.ha_push_read import setpoint_qualified_ids
from integrations.mqtt_contract_export import (
    FROM_EARNIE,
    HEADER,
    README_FILENAME,
    TO_EARNIE,
    TOPICS_FILENAME,
    build_contract_zip,
    contract_rows,
)
from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_setpoints import SetpointPublisher, load_setpoint_state
from integrations.mqtt_signal_contract import SIGN_TEXTS, VALUE_TEXTS, field_contract, safe_value
from integrations.mqtt_prices import PriceBoard, PricePublisher
from integrations.mqtt_retained import RetainedGroups
from integrations.mqtt_state import StateBoard, StatePublisher
from integrations.mqtt_status import LinkReport, load_mqtt_status
from runtime_store.ehal_push_inbox import READY_BY_KIND
from settings.mqtt_settings import MqttSettings
from tests.mqtt_price_plan import NOON, planned
from tests.test_mqtt_setpoints import _until, broker, plant  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "house_sim" / "mqtt_lab" / "earnie"
FULL_PLANT = ROOT / "tests" / "fixtures" / "migration" / "goldens" / "v4_pre_tariff_track"
USER_DOC = ROOT / "docs" / "einrichtung" / "mqtt-broker.md"
BASE = "earnie"


def _docs(folder: Path) -> tuple[dict, dict]:
    house = load_house_profiles_document(str(folder / "house_profiles.json"))
    components = load_components_document(str(folder / "components.json"))
    for row in build_signal_rows(house, components, backend="mqtt"):
        if row.is_required and not row.is_activated:
            house, components = set_binding_activation(
                house, components, component_kind=row.component_kind, entity_id=row.entity_id,
                binding_key=row.binding_key, activated=True, consumer_type=row.consumer_type,
            )
    return house, components


def _unpack(
    house: dict, components: dict, base: str = BASE, *, publish_state: bool = False,
    publish_prices: bool = False,
) -> tuple[list[dict[str, str]], str]:
    data = build_contract_zip(
        house, components, base=base, version="2.9.0", publish_state=publish_state,
        publish_prices=publish_prices,
    )
    archive = zipfile.ZipFile(io.BytesIO(data))
    schemas = [
        *([schema_path(kind).name for kind in mqtt_contract.STATE_DOCUMENTS.values()] if publish_state else []),
        *(["mqtt_price.schema.json"] if publish_prices else []),
    ]
    assert archive.namelist() == [TOPICS_FILENAME, README_FILENAME, *schemas]
    for name in archive.namelist()[2:]:
        jsonschema.Draft7Validator.check_schema(json.loads(archive.read(name)))
    table, readme = (archive.read(name).decode("utf-8-sig") for name in (TOPICS_FILENAME, README_FILENAME))
    return list(csv.DictReader(io.StringIO(table), delimiter=";")), readme


@pytest.mark.parametrize("publish_prices", [False, True], ids=["prices-off", "prices-on"])
@pytest.mark.parametrize("publish_state", [False, True], ids=["state-off", "state-on"])
@pytest.mark.parametrize("folder", [LAB, FULL_PLANT], ids=["lab", "full"])
def test_exported_topics_are_those_the_link_reads_and_uses_for_written_setpoints(
    plant, broker, monkeypatch, folder, publish_state, publish_prices  # noqa: F811
):
    house, components = _docs(folder)
    index = loxone_push_source.build_ehal_index(house, components)
    monkeypatch.setattr(loxone_push_source, "get_ehal_index", lambda: index)
    exported, _readme = _unpack(
        house, components, publish_state=publish_state, publish_prices=publish_prices
    )
    state = StatePublisher(StateBoard(zone=lambda: timezone.utc))
    state.set_enabled(publish_state)
    board = PriceBoard(now=lambda: NOON)
    board.note(planned(NOON))
    prices = PricePublisher(board)
    prices.set_enabled(publish_prices)
    settings = MqttSettings(host="127.0.0.1", port=broker.port)
    read: set[str] = set()
    requests: list[int] = []
    link = MqttLink(
        settings, "aaaa", "2.9.0",
        LinkHandlers(
            ehal_transport._is_activated, lambda qid, *_row: read.add(qid), lambda: requests.append(1)
        ),
        LinkReport(settings), SetpointPublisher({}, allowed=lambda _confirmed: True), RetainedGroups(state, prices),
    )
    link.start()
    try:
        _until(lambda: link.setpoint_error() is None)
        for qid in setpoint_qualified_ids(house, components).values():
            ehal_write.write_field(qid, 1.0)
        link.send_heartbeat()
        _until(link.wait_until_delivered)
        to_earnie = [row for row in exported if row["Richtung"] == TO_EARNIE]
        for row in to_earnie:
            broker.send(row["Topic"], "1")
        acks = {row["EHAL-ID"] for row in to_earnie if row["Topic"].startswith(f"{BASE}/ack/")}
        signals = {row["EHAL-ID"] for row in to_earnie if row["Topic"].startswith(f"{BASE}/telemetry/")}
        _until(lambda: read >= signals and requests and set(load_setpoint_state()["acks"]) >= acks)
    finally:
        link.stop()
    status = load_mqtt_status()
    assert not status["not_activated"] and not status["invalid_topics"]
    assert signals == {*index, "heartbeat_smarthome", "hub_write_failed"}
    assert {row["Topic"] for row in exported if row["Richtung"] == FROM_EARNIE} == {
        topic for topic, _payload, _retain, sender in broker.published if sender != "smarthome"
    }
    assert len({row["Topic"] for row in exported}) == len(exported)


@pytest.mark.parametrize("folder", [LAB, FULL_PLANT], ids=["lab", "full"])
def test_every_topic_has_its_fields(folder):
    house, components = _docs(folder)
    exported, readme = _unpack(house, components, "earnie/haus2", publish_state=True, publish_prices=True)
    assert tuple(exported[0]) == HEADER
    for row in exported:
        assert row["Topic"].startswith("earnie/haus2/")
        assert all(row[name] for name in ("Bedeutung", "Erlaubte Werte", "Pflicht", "Senden", "QoS")), row
        assert not any(value.startswith(("=", "+", "-", "@")) for value in row.values()), row
        is_state = row["Topic"].endswith(("/status", "/info", "/plan")) or "/state/" in row["Topic"] or "/price/" in row["Topic"]
        assert row["Retained"] == ("ja" if is_state else "nein")
        assert bool(row["Sicherer Wert im Rückfall"]) is ("/set/" in row["Topic"])
        if "/set/" in row["Topic"]:
            assert re.search(rf"^  {re.escape(row['EHAL-ID'])}  +\S", readme, re.MULTILINE)


def test_lab_house_rows_in_detail():
    exported, readme = _unpack(*_docs(LAB))
    rows = {row["Topic"]: row for row in exported}
    power = rows["earnie/set/ess.haus.set_ess_active_power"]
    assert (power["Einheit"], power["Vorzeichen"]) == ("W", "Entladen +, Laden −")
    assert (power["Senden"], power["Sicherer Wert im Rückfall"]) == ("bei Änderung und alle 30 s", "0")
    limit = rows["earnie/set/ess.haus.set_ess_charge_power_limit"]
    assert limit["Sicherer Wert im Rückfall"] == "5000 (Höchstleistung der Batterie)"
    assert rows["earnie/set/ess.haus.set_ess_mode"]["Erlaubte Werte"].startswith("0 = Automatik, 1 = ")
    grid = rows["earnie/telemetry/grid.meter.sens_grid_power_active"]
    assert (grid["Pflicht"], grid["Senden"]) == ("Pflicht", "mindestens alle 10 s")
    assert rows["earnie/heartbeat"]["Senden"] == "alle 10 s"
    assert rows["earnie/ack/ess.haus.set_ess_mode"]["Pflicht"] == "optional"
    assert "weniger als 60 s" in readme and "der 90 s nicht mehr kommt" in readme
    assert "earnie/set/#, earnie/heartbeat, earnie/status, earnie/info\n" in readme
    assert not any("/state/" in topic or topic.endswith("/plan") for topic in rows)
    _rows, with_state = _unpack(*_docs(LAB), publish_state=True)
    assert "earnie/info, earnie/plan, earnie/state/#\n" in with_state
    assert not any("/price/" in topic for topic in rows) and "Preise" not in readme
    _rows, with_prices = _unpack(*_docs(LAB), publish_prices=True)
    assert "earnie/info, earnie/price/#\n" in with_prices


POWERSTATION = {
    "id": "ps", "type": "powerstation", "backing": "physical",
    "battery_max_charge_power_kw": 1.2, "battery_max_discharge_power_kw": 1.8,
}


def test_the_charge_limit_of_a_powerstation_is_the_one_earnie_releases(monkeypatch):
    from integrations.ehal_live_release import _release_modes
    from optimizer import powerstation_live

    charge = "ess.ps.set_ess_charge_power_limit"
    house = {"id": "haus", "battery_max_charge_power_kw": 5, "battery_max_discharge_power_kw": 4}
    components = {"batteries": [house, POWERSTATION]}
    written: dict[str, float] = {}
    monkeypatch.setattr(powerstation_live, "_planning_powerstations", lambda: [POWERSTATION])
    monkeypatch.setattr(ehal_write, "write_field", lambda qid, value: written.update({qid: value}))
    monkeypatch.setattr("integrations.ehal_live_adapters.ha_boolean_invert", lambda: {})
    _release_modes({charge: 800.0})
    assert float(safe_value(charge, components).split()[0]) == written[charge] == 0.0
    assert safe_value("ess.haus.set_ess_charge_power_limit", components).startswith("5000 ")


def test_readme_names_the_signals_with_another_cadence_or_format():
    exported, readme = _unpack(*_docs(FULL_PLANT))
    rules = readme.split("1. Messwerte")[1].split("2. Sollwerte")[0]
    general, exceptions = rules.split("Ausnahmen:")
    assert "Spalte Senden" in general and "Jedes Signal mindestens" not in rules
    other = {
        row["EHAL-ID"] for row in exported
        if row["Richtung"] == TO_EARNIE and "/ack/" not in row["Topic"]
        and (not row["Senden"].startswith("mindestens alle") or row["Erlaubte Werte"].startswith("Text"))
    }
    assert {field_kind(qid) for qid in other} == {"request_optimize", "hub_write_failed", READY_BY_KIND}
    for qid in other:
        assert qid in exceptions, qid
    house, components = _docs(LAB)
    house["profiles"]["testhaus"]["consumers"] = []
    assert READY_BY_KIND not in _unpack(house, components)[1]


def test_readme_explains_the_battery_modes_only_with_the_mode_signal():
    rules = _unpack(*_docs(LAB))[1].split("2. Sollwerte")[1].split("3. Rückfall")[0]
    assert "set_ess_active_power nicht beachten" in rules and "nicht entladen" in rules
    house, components = _docs(LAB)
    for battery in components["batteries"]:
        battery["ehal_bindings"] = {
            key: value for key, value in battery["ehal_bindings"].items() if not key.endswith("set_ess_mode")
        }
    assert "nicht entladen" not in _unpack(house, components)[1]


def test_no_login_and_no_broker_address_in_the_file(monkeypatch):
    monkeypatch.setenv("EARNIE_MQTT_USER", "geheimer_benutzer")
    monkeypatch.setenv("EARNIE_MQTT_PASSWORD", "geheimes_passwort")
    house, components = _docs(LAB)
    house["plant"]["ehal_bindings"]["sens_grid_power_active"] = "alter_merker"
    data = build_contract_zip(house, components, base=BASE, version="2.9.0", publish_state=True, publish_prices=True)
    archive = zipfile.ZipFile(io.BytesIO(data))
    text = "".join(archive.read(name).decode("utf-8") for name in archive.namelist())
    assert not re.search(r"geheim|alter_merker|EARNIE_MQTT|\d+\.\d+\.\d+\.\d+", text)


def test_a_missing_required_signal_stops_the_export():
    house, components = _docs(LAB)
    house["plant"]["ehal_bindings"].pop("sens_grid_power_active")
    with pytest.raises(ValueError, match="grid.meter.sens_grid_power_active"):
        contract_rows(house, components, BASE, publish_state=False, publish_prices=False)


def _all_kinds() -> set[str]:
    kinds = {kind for role in list_device_roles() for kind in _role_kinds(role)}
    for name in dir(ehal_debug_fields):
        if name.endswith(("_FIELDS", "_KINDS")):
            kinds |= {field_kind(field) for field in getattr(ehal_debug_fields, name)}
    return kinds


@pytest.mark.parametrize("kind", sorted(_all_kinds()))
def test_every_ehal_field_has_a_contract(kind):
    field = field_contract(kind)
    assert field.values
    if kind.startswith("set_"):
        components = {
            "batteries": [{"id": "x", "battery_max_charge_power_kw": 5, "battery_max_discharge_power_kw": 4}],
            "inverters": [{"id": "x", "max_ac_power_kw": 10}],
        }
        assert safe_value(f"ess.x.{kind}", components)


def test_an_unknown_field_is_refused():
    with pytest.raises(ValueError, match="sens_new_thing"):
        field_contract("sens_new_thing")


def test_texts_cover_the_values_of_the_code():
    assert set(VALUE_TEXTS["set_evcs_mode"]) == {int(value) for value in EVCS_MODE_VALUES.values()}
    assert set(VALUE_TEXTS["sens_operating_mode"]) == set(OPERATING_MODES)
    for kind, choices in CHOICE_FAIL_SAFE_VALUES.items():
        assert set(VALUE_TEXTS[kind]) == set(choices)
    assert set(SIGN_TEXTS) <= _all_kinds()


def test_time_limits_match_the_simulated_smarthome():
    assert mqtt_contract.HEARTBEAT_LIMIT_S == smarthome.HEARTBEAT_LIMIT_S
    assert mqtt_contract.SETPOINT_LIMIT_S == smarthome.SETPOINT_LIMIT_S


def _acl(text: str) -> dict[str, dict[str, set[str]]]:
    rights: dict[str, dict[str, set[str]]] = {}
    account = ""
    for line in text.splitlines():
        if line.startswith("user "):
            account = line.split()[1]
            rights[account] = {"write": set(), "read": set()}
        elif line.startswith("topic ") and account:
            _word, access, topic = line.split()
            rights[account][access].add(topic)
    return rights


def test_broker_rights_match_user_docs_and_lab():
    wanted = {
        account: {access: set(topics) for access, topics in rights.items()}
        for account, rights in mqtt_contract.broker_rights(
            BASE, publish_state=True, publish_prices=True
        ).items()
    }
    assert _acl(USER_DOC.read_text(encoding="utf-8")) == wanted
    assert _acl((LAB.parent / "acl").read_text(encoding="utf-8")) == wanted


def test_safe_values_match_the_table_of_the_user_docs():
    table = re.findall(r"^\| (`set_[^|]+) \| ([^|]+) \|$", USER_DOC.read_text(encoding="utf-8"), re.MULTILINE)
    documented = {
        kind: value.strip() for names, value in table for kind in re.findall(r"`(set_\w+)`", names)
    }
    setpoints = {kind for kind in _all_kinds() if kind.startswith("set_")} - {"set_ess_min_soc"}
    assert set(documented) == setpoints
    components = {
        "batteries": [{"id": "x", "battery_max_charge_power_kw": 5, "battery_max_discharge_power_kw": 4}],
        "inverters": [{"id": "x"}],
    }
    for kind, text in documented.items():
        exported = safe_value(f"ess.x.{kind}", components)
        if text.startswith("`"):
            assert exported == text.split("`")[1], kind
        else:
            assert re.split("[,;]", text)[0] in exported, kind
    charge = "set_ess_charge_power_limit"
    powerstation = safe_value(f"ess.ps.{charge}", {"batteries": [POWERSTATION]})
    assert documented[charge].endswith(f"Powerstation: `{powerstation.split()[0]}`")
