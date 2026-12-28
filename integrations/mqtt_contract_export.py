"""Export of the MQTT topic contract for the activated signals (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import astuple, dataclass
from typing import Any

from ehal.push_signals import HEARTBEAT_WRITE_ID, HUB_WRITE_FAILED_ID, REQUEST_OPTIMIZE_ID
from ehal.qualified_ids import field_kind
from ehal.signal_list import SignalRow, build_signal_rows, signals_for_export
from ehal.validate import load_schema, schema_path
from integrations import mqtt_contract as contract
from integrations.mqtt_setpoints import REPEAT_S
from integrations.mqtt_signal_contract import ESS_MODE_KIND, MIN_SOC_KIND, field_contract, safe_value
from runtime_store.ehal_push_inbox import READY_BY_KIND
from runtime_store.push_signal_state import expected_repeat_s
from runtime_store.signal_thread import FAST_INTERVAL_SEC

TOPICS_FILENAME = "Earnie-MQTT-Topics.csv"
README_FILENAME = "LIESMICH.txt"

HEADER = (
    "Topic", "Richtung", "EHAL-ID", "Gerät", "Bedeutung", "Einheit", "Vorzeichen", "Erlaubte Werte",
    "Pflicht", "Senden", "Retained", "QoS", "Sicherer Wert im Rückfall",
)
TO_EARNIE = "Smarthome an Earnie"
FROM_EARNIE = "Earnie an Smarthome"


@dataclass(frozen=True)
class ContractRow:
    """One topic; the fields are the columns of ``HEADER``."""

    topic: str
    direction: str
    ehal_id: str
    entity: str
    meaning: str
    unit: str
    sign: str
    values: str
    required: str
    cadence: str
    retained: str
    qos: str
    safe: str = ""


def _signal_row(row: SignalRow, base: str, components: dict[str, Any]) -> ContractRow:
    field = field_contract(row.ehal_id)
    is_read = row.direction == "read"
    is_setpoint = not is_read and row.ehal_id != HEARTBEAT_WRITE_ID
    if row.ehal_id == HEARTBEAT_WRITE_ID:
        cadence, qos = f"alle {FAST_INTERVAL_SEC:g} s", "0"
    elif row.ehal_id == REQUEST_OPTIMIZE_ID:
        cadence, qos = "bei Bedarf", "1"
    elif is_setpoint:
        cadence, qos = f"bei Änderung und alle {REPEAT_S:g} s", "1"
    else:
        cadence, qos = f"mindestens alle {expected_repeat_s():g} s", "0 oder 1"
    if row.ehal_id == HUB_WRITE_FAILED_ID:
        cadence = f"bei einer Störung {cadence}"
    return ContractRow(
        topic=contract.signal_topic(base, row.ehal_id, row.direction),
        direction=TO_EARNIE if is_read else FROM_EARNIE,
        ehal_id=row.ehal_id,
        entity=row.entity_label,
        meaning=row.meaning,
        unit=field.unit,
        sign=field.sign,
        values=field.values,
        required="Pflicht" if row.is_required else "optional",
        cadence=cadence,
        retained="nein",
        qos=qos,
        safe=safe_value(row.ehal_id, components) if is_setpoint else "",
    )


def _ack_row(setpoint: ContractRow, base: str) -> ContractRow:
    return ContractRow(
        topic=contract.ack_topic(base, setpoint.ehal_id),
        direction=TO_EARNIE,
        ehal_id=setpoint.ehal_id,
        entity=setpoint.entity,
        meaning=f"Rückmeldung, vom Gerät übernommener Wert: {setpoint.meaning}",
        unit=setpoint.unit,
        sign=setpoint.sign,
        values=setpoint.values,
        required="optional",
        cadence="bei jedem neuen Sollwert und bei Änderung im Gerät",
        retained="nein",
        qos="0 oder 1",
    )


def _state_rows(base: str) -> list[ContractRow]:
    def row(topic: str, meaning: str, values: str, required: str) -> ContractRow:
        return ContractRow(
            topic=topic, direction=FROM_EARNIE, ehal_id="", entity="Status", meaning=meaning, unit="",
            sign="", values=values, required=required, cadence="beim Verbinden", retained="ja", qos="1",
        )

    return [
        row(
            contract.status_topic(base),
            "Earnie ist mit dem Broker verbunden; offline setzt der Broker auch bei einem Ausfall",
            f"{contract.ONLINE} oder {contract.OFFLINE}",
            "Pflicht",
        ),
        row(
            contract.info_topic(base),
            "Angaben zu diesem Earnie",
            "JSON mit instance, version, contract, setpoints",
            "optional",
        ),
    ]


_DOCUMENT_MEANINGS = {
    "plan": "Plan je Viertelstunde: Netz, PV, Grundlast, Batterie, Geräte",
    "state/decision": "Entscheidungen für die laufende Viertelstunde, nur zur Anzeige",
    "state/run": "Betriebszustand, letzter Lauf und Störungen",
    "state/savings": "Ersparnis mit Earnie, Zeitraum und Vergleich",
}


def _document_rows(base: str) -> list[ContractRow]:
    return [
        ContractRow(
            topic=contract.document_topic(base, name),
            direction=FROM_EARNIE,
            ehal_id="",
            entity="Zustand und Plan",
            meaning=_DOCUMENT_MEANINGS[name],
            unit="im Schema",
            sign="Netz: Bezug +, Einspeisung −; Batterie: Entladen +, Laden −"
            if name in ("plan", "state/decision")
            else "",
            values=f"JSON, Schema {schema_path(kind).name}",
            required="optional",
            cadence="bei Änderung",
            retained="ja",
            qos="1",
        )
        for name, kind in contract.STATE_DOCUMENTS.items()
    ]


_PRICE_MEANINGS = {
    "availability": ("Preis gültig oder nicht", "online oder offline", ""),
    "state": ("Preis der laufenden Viertelstunde", "Zahl", "EUR/kWh (Schweizer Tarif: CHF/kWh)"),
    "attributes": (
        "Preise für heute und morgen, Preisbestandteile, Prognose",
        f"JSON, Schema {schema_path(contract.PRICE_SCHEMA_KIND).name}",
        "im Schema",
    ),
}
_PRICE_LABELS = {"import": "Bezugspreis", "export": "Einspeisepreis"}


def _price_rows(base: str) -> list[ContractRow]:
    rows = []
    for name in contract.PRICE_DOCUMENTS:
        _price, direction, _tariff, leaf = name.split("/")
        meaning, values, unit = _PRICE_MEANINGS[leaf]
        rows.append(
            ContractRow(
                topic=contract.document_topic(base, name),
                direction=FROM_EARNIE,
                ehal_id="",
                entity=_PRICE_LABELS[direction],
                meaning=meaning,
                unit=unit,
                sign="",
                values=values,
                required="optional",
                cadence="bei Änderung",
                retained="ja",
                qos="1",
            )
        )
    return rows


def contract_rows(
    house: dict[str, Any],
    components: dict[str, Any],
    base: str,
    *,
    publish_state: bool,
    publish_prices: bool,
) -> list[ContractRow]:
    """Every topic Earnie reads or publishes for the activated signals; a missing required one raises."""
    signals_for_export(house, components, mode="needed", backend="mqtt")
    signals = [
        _signal_row(row, base, components)
        for row in build_signal_rows(house, components, backend="mqtt")
        if row.is_activated
    ]
    reads = [row for row in signals if row.direction == TO_EARNIE]
    writes = [row for row in signals if row.direction == FROM_EARNIE]
    acks = [_ack_row(row, base) for row in writes if row.safe]
    documents = _document_rows(base) if publish_state else []
    prices = _price_rows(base) if publish_prices else []
    return [*reads, *writes, *_state_rows(base), *documents, *prices, *acks]


def _csv_text(rows: list[ContractRow]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(astuple(row) for row in rows)
    return out.getvalue()


def _fallback_lines(rows: list[ContractRow]) -> list[str]:
    setpoints = [row for row in rows if row.safe]
    if not setpoints:
        return ["  (kein Sollwert aktiviert)"]
    width = max(len(row.ehal_id) for row in setpoints)
    return [
        f"  {row.ehal_id:<{width}}  {row.safe}{f' [{row.unit}]' if row.safe[0].isdigit() and row.unit else ''}"
        for row in setpoints
    ]


def _rights_lines(rights_by_account: dict[str, dict[str, tuple[str, ...]]]) -> list[str]:
    lines = []
    for account, label in (("earnie", "Earnie"), ("smarthome", "Smarthome")):
        rights = rights_by_account[account]
        lines += [
            f"  Benutzer für {label}",
            f"    schreiben: {', '.join(rights['write'])}",
            f"    lesen:     {', '.join(rights['read'])}",
        ]
    return lines


def _exception_lines(rows: list[ContractRow]) -> list[str]:
    ready_by = [
        f"  {row.ehal_id}: auch Text erlaubt, siehe Spalte Erlaubte Werte."
        for row in rows
        if field_kind(row.ehal_id) == READY_BY_KIND
    ]
    return [
        "- Ausnahmen:",
        f"  {REQUEST_OPTIMIZE_ID}: nur bei Bedarf einmal 1 senden, nie regelmäßig. Jede 1 fordert einen",
        "  Lauf an.",
        f"  {HUB_WRITE_FAILED_ID}: nur senden, solange ein Sollwert nicht übernommen ist.",
        *ready_by,
    ]


def _mode_lines(rows: list[ContractRow]) -> list[str]:
    if not any(field_kind(row.ehal_id) == ESS_MODE_KIND for row in rows):
        return []
    return [
        f"- {ESS_MODE_KIND} sagt, wie set_ess_active_power gilt:",
        "  0: Die Batterie regelt selbst, set_ess_active_power nicht beachten.",
        "  1: Bei einer negativen Leistung laden, auch aus dem Netz. Bei 0 W nicht entladen; Laden aus PV",
        "     bleibt erlaubt.",
        "  2: Mit der Leistung entladen.",
    ]


def _document_lines(base: str) -> list[str]:
    names = [schema_path(kind).name for kind in contract.STATE_DOCUMENTS.values()]
    return [
        "",
        "Zustand und Plan anzeigen (optional)",
        "------------------------------------",
        *(
            f"- {contract.document_topic(base, name)}: {_DOCUMENT_MEANINGS[name]}"
            for name in contract.STATE_DOCUMENTS
        ),
        "",
        "Der Inhalt ist JSON, beschrieben in den Dateien",
        *(f"  {name}" for name in names),
        "Der Broker speichert die Nachrichten (retain). Plan und Entscheidungen gelten nur, solange",
        f"{contract.status_topic(base)} {contract.ONLINE} ist, status im Inhalt current ist und valid_until",
        "nicht vorbei ist. Eine leere Nachricht heißt: Earnie hat den Inhalt gelöscht.",
        "Geräte nur mit den Sollwerten steuern, nicht mit diesen Topics.",
        "Der Plan verrät, wann niemand zu Hause ist: Leserechte nur vergeben, wo sie nötig sind.",
    ]


def _price_lines(base: str) -> list[str]:
    return [
        "",
        "Preise (optional)",
        "-----------------",
        f"Unter {base}/price/import/active/ steht der Bezugspreis, unter {base}/price/export/active/ der",
        "Einspeisepreis des Tarifs, mit dem Earnie gerade plant:",
        "- state: Preis der laufenden Viertelstunde je kWh, nur die Zahl",
        f"- attributes: JSON, beschrieben in {schema_path(contract.PRICE_SCHEMA_KIND).name}",
        "- availability: online oder offline",
        "Der Broker speichert die Nachrichten (retain). Ein Preis gilt nur, solange",
        f"{contract.status_topic(base)} und availability beide online sind. Eine leere Nachricht heißt:",
        "Earnie hat den Inhalt gelöscht. Prognosepreise stehen nur in attributes unter forecast.",
    ]


def _readme(
    rows: list[ContractRow], base: str, version: str, *, publish_state: bool, publish_prices: bool
) -> str:
    rights = contract.broker_rights(
        base, publish_state=publish_state, publish_prices=publish_prices
    )
    status, heartbeat = contract.status_topic(base), contract.heartbeat_topic(base)
    lines = [
        "Earnie: Topic-Vertrag für MQTT",
        "==============================",
        "",
        f"Earnie {version}, Vertrag Version {contract.CONTRACT_VERSION}, Topic-Präfix {base}",
        "",
        f"{TOPICS_FILENAME} enthält jedes Topic der aktivierten Signale, eine Zeile je Topic",
        "(Trennzeichen Semikolon, UTF-8). Nach jeder Änderung an Geräten, Signalen oder am",
        "Topic-Präfix neu herunterladen.",
        "",
        "1. Messwerte an Earnie senden",
        "-----------------------------",
        "- Nur die Zahl senden, mit Dezimalpunkt, ohne Einheit, in der Einheit aus der Tabelle.",
        "- Das Vorzeichen aus der Tabelle einhalten.",
        "- Jedes Signal im Takt der Spalte Senden schicken, auch wenn es sich nicht ändert.",
        "- Ohne retain senden. Gespeicherte Werte ignoriert Earnie.",
        "- Gibt es keinen Wert, nichts senden, auf keinen Fall 0.",
        "- Statt der Punkte in der EHAL-ID sind auch Schrägstriche erlaubt, aber nur eine der Formen.",
        *_exception_lines(rows),
        "",
        "2. Sollwerte von Earnie übernehmen",
        "----------------------------------",
        f"- Earnie sendet bei einer Änderung sofort und alle Sollwerte alle {REPEAT_S:g} s, ohne retain.",
        "- Nur bei einer Änderung in das Gerät schreiben. Wiederholungen sind keine neuen Befehle.",
        f"- Ein Sollwert, der {contract.SETPOINT_LIMIT_S} s nicht mehr kommt, gilt nicht mehr: sicheren Wert schreiben.",
        f"  Ausnahme: {MIN_SOC_KIND} bleibt im Gerät.",
        f"- Vom Broker gespeicherte Nachrichten (retain) unter {base}/set/ und {heartbeat} nicht beachten.",
        *_mode_lines(rows),
        "",
        "3. Rückfall im Smarthome (Pflicht)",
        "----------------------------------",
        "Sollwerte nur anwenden, solange beides gilt:",
        f"- {status} ist {contract.ONLINE}.",
        f"- Der letzte {heartbeat} ist vor weniger als {contract.HEARTBEAT_LIMIT_S} s angekommen.",
        "",
        "Sonst diese sicheren Werte in die Geräte schreiben:",
        "",
        *_fallback_lines(rows),
        "",
        "Beginnt der Rückfall, alle bis dahin empfangenen Sollwerte verwerfen, außer",
        f"{MIN_SOC_KIND}. Danach gilt ein Sollwert erst wieder, wenn er neu angekommen ist und beide",
        "Bedingungen erfüllt sind. Sollwerte, die während des Rückfalls ankommen, behalten.",
        "",
        "4. Rückmeldung (optional)",
        "-------------------------",
        f"Unter {base}/ack/ und der EHAL-ID den Wert zurücksenden, den das Gerät wirklich übernommen",
        "hat: bei jedem neuen Sollwert, auch wenn sich im Gerät nichts ändert, und bei jeder Änderung",
        "im Gerät. Ohne Rückmeldung zeigt Earnie nur, dass der Broker den Sollwert bestätigt hat.",
        "",
        "5. Rechte am Broker",
        "-------------------",
        *_rights_lines(rights),
        *(_document_lines(base) if publish_state else []),
        *(_price_lines(base) if publish_prices else []),
        "",
        "Diese Dateien enthalten keine Zugangsdaten.",
        "Anleitung: docs/einrichtung/mqtt-broker.md in der Earnie-Dokumentation.",
    ]
    return "\n".join(lines) + "\n"


def build_contract_zip(
    house: dict[str, Any],
    components: dict[str, Any],
    *,
    base: str,
    version: str,
    publish_state: bool,
    publish_prices: bool,
) -> bytes:
    """ZIP with the topic table and the rules of the contract."""
    rows = contract_rows(
        house, components, base, publish_state=publish_state, publish_prices=publish_prices
    )
    schemas = [
        *(contract.STATE_DOCUMENTS.values() if publish_state else ()),
        *((contract.PRICE_SCHEMA_KIND,) if publish_prices else ()),
    ]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(TOPICS_FILENAME, "\ufeff" + _csv_text(rows))
        readme = _readme(
            rows, base, version, publish_state=publish_state, publish_prices=publish_prices
        )
        archive.writestr(README_FILENAME, "\ufeff" + readme)
        for kind in schemas:
            text = json.dumps(load_schema(kind), indent=2, ensure_ascii=False)
            archive.writestr(schema_path(kind).name, text + "\n")
    return out.getvalue()
