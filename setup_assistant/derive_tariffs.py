"""Derivation of the tariff settings of the reference scenario from the step Strom (§ 5.6)."""
from __future__ import annotations

from typing import Any

from house_config.tariffs_store import (
    USER_EXPORT_CENT_KEY,
    USER_FIXED_TARIFF_ID,
    USER_IMPORT_CENT_KEY,
)
from setup_assistant.proposal import ORIGIN_ANSWER, ORIGIN_CALCULATED, Card, Item, fmt_number
from setup_assistant.questions import OWN_PRICE, PLAN, STEP_PV_BATTERIE, STEP_STROM


def _side(
    tariff_id: str,
    cent: Any,
    *,
    direction: str,
    label: str,
    cent_key: str,
    tariff_labels: dict[tuple[str, str], str],
) -> tuple[dict[str, Any], Item]:
    if tariff_id == OWN_PRICE:
        value = float(cent)
        settings = {f"{direction}_tariff_id": USER_FIXED_TARIFF_ID, cent_key: value}
        return settings, Item(
            label, f"eigener Festpreis {fmt_number(value, 2)} Cent/kWh", ORIGIN_ANSWER
        )
    key = (direction, tariff_id)
    if key not in tariff_labels:
        raise ValueError(f"{label} '{tariff_id}' steht nicht im Tarifkatalog.")
    return {f"{direction}_tariff_id": tariff_id}, Item(label, tariff_labels[key], ORIGIN_ANSWER)


def derive_tariffs(
    answers: dict[str, dict[str, Any]], *, tariff_labels: dict[tuple[str, str], str]
) -> tuple[dict[str, Any], Card, dict[str, Any] | None]:
    """Reference settings for both tariffs, the card Strom and the export settings of a
    planned PV system (``None`` without one).

    Without PV nothing is fed in: the reference exports at a fixed 0 Cent/kWh, shown as
    calculated; a planned PV system uses the answered export tariff in its scenario.
    """
    values = answers[STEP_STROM]
    settings, import_item = _side(
        values["import_tariff_id"],
        values.get("import_cent_kwh"),
        direction="import",
        label="Stromtarif (Bezug)",
        cent_key=USER_IMPORT_CENT_KEY,
        tariff_labels=tariff_labels,
    )
    has_pv = answers[STEP_PV_BATTERIE]["has_pv"]
    planned_export: dict[str, Any] | None = None
    if has_pv in ("yes", PLAN):
        answered, export_item = _side(
            values["export_tariff_id"],
            values.get("export_cent_kwh"),
            direction="export",
            label="Einspeisetarif",
            cent_key=USER_EXPORT_CENT_KEY,
            tariff_labels=tariff_labels,
        )
        export_settings = answered
    if has_pv == PLAN:
        planned_export = answered
        export_item = Item(
            "Einspeisetarif",
            f"{export_item.value} (für die geplante PV-Anlage; heute 0 Cent/kWh)",
            ORIGIN_ANSWER,
        )
    if has_pv != "yes":
        export_settings = {"export_tariff_id": USER_FIXED_TARIFF_ID, USER_EXPORT_CENT_KEY: 0.0}
    if has_pv == "no":
        export_item = Item(
            "Einspeisetarif", "0 Cent/kWh", ORIGIN_CALCULATED, "ohne PV-Anlage keine Einspeisung"
        )
    settings.update(export_settings)
    return settings, Card(STEP_STROM, "Strom", (import_item, export_item)), planned_export
