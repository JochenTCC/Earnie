"""Comparison scenarios next to the Ist-Szenario (design § 5.5, decision D7).

- „planen“ PV: the reference plus the planned PV system.
- „planen“ battery: the reference plus the planned battery (and the planned PV, if planned too).
- With a ``TariffComparisonSet`` (user test environment): its tariffs instead of the next rule.
- A fixed import price (own price or a catalog tariff that is not dynamic): the reference with
  the country's dynamic tariff (type defaults ``planning.dynamic_import_tariff_by_land``).

Ids and labels are the assistant's own; ``apply`` replaces only those (``created.scenario_ids``).
"""
from __future__ import annotations

from typing import Any

from house_config.tariffs_store import USER_EXPORT_CENT_KEY, USER_IMPORT_CENT_KEY
from setup_assistant.comparisons import TariffComparison, TariffComparisonSet
from setup_assistant.proposal import ORIGIN_ANSWER, ORIGIN_TYPE_DEFAULT, Card, Item, fmt_number

# The card sums up steps PV und Batterie and Strom; it has no single step to go back to.
STEP_SCENARIOS = "vorschlag"
REFERENCE_TEXT = "Ihr Haus heute: Hausprofil, vorhandene Anlagen, Ihre Tarife"


def _settings(reference: dict[str, Any], **changes: Any) -> dict[str, Any]:
    settings = {key: (list(value) if isinstance(value, list) else value) for key, value in reference.items()}
    if "export_tariff_id" in changes:
        # The reference without PV exports at a fixed 0 Cent; the planned PV brings its tariff.
        settings.pop(USER_EXPORT_CENT_KEY, None)
    settings.update(changes)
    return settings


def comparison_conflicts(
    comparison: TariffComparisonSet | None, *, grid_area_id: str, grid_area_labels: dict[str, str]
) -> tuple[str, ...]:
    """Why the comparison tariffs do not hold for this house (empty: they do)."""
    if comparison is None or grid_area_id == comparison.grid_area_id:
        return ()
    area = grid_area_labels[comparison.grid_area_id]
    return (
        f"Der Vergleich mit den dynamischen Tarifen der {comparison.supplier} gilt nur im "
        f"Netzgebiet {area}. Bitte im Schritt „Haus“ einen Ort und das Netzgebiet {area} wählen.",
    )


def _comparison_settings(
    reference: dict[str, Any], entry: TariffComparison
) -> dict[str, Any]:
    changes: dict[str, Any] = {"import_tariff_id": entry.import_tariff_id}
    if entry.export_tariff_id is not None:
        changes["export_tariff_id"] = entry.export_tariff_id
    settings = _settings(reference, **changes)
    settings.pop(USER_IMPORT_CENT_KEY, None)
    return settings


def _derive_comparisons(
    reference: dict[str, Any],
    comparison: TariffComparisonSet,
    tariff_labels: dict[tuple[str, str], str],
) -> tuple[list[dict[str, Any]], list[Item]]:
    """The present house with each comparison tariff; one that changes nothing is named as such."""
    scenarios: list[dict[str, Any]] = []
    items: list[Item] = []
    for entry in comparison.comparisons:
        if entry.export_tariff_id is not None and not reference.get("pv_system_ids"):
            continue  # nothing is fed in, so a feed-in tariff changes nothing
        used = [tariff_labels.get(("import", entry.import_tariff_id))]
        if entry.export_tariff_id is not None:
            used.append(tariff_labels.get(("export", entry.export_tariff_id)))
        if None in used:
            raise ValueError(f"Ein Tarif für „{entry.label}“ steht nicht im Tarifkatalog.")
        settings = _comparison_settings(reference, entry)
        if settings == _settings(reference):
            items.append(Item(entry.label, "entfällt: das sind schon Ihre Tarife", ORIGIN_ANSWER))
            continue
        scenarios.append({"id": entry.id, "label": entry.label, "settings": settings})
        items.append(
            Item(
                entry.label,
                "Ist-Szenario mit " + " und ".join(str(label) for label in used),
                ORIGIN_TYPE_DEFAULT,
                "fester Vergleich der Testumgebung",
            )
        )
    return scenarios, items


def derive_scenarios(
    reference: dict[str, Any],
    *,
    pv_planned: tuple[dict[str, Any], ...],
    battery_planned: dict[str, Any] | None,
    planned_export: dict[str, Any] | None,
    import_is_dynamic: bool,
    land: str,
    defaults: dict[str, Any],
    tariff_labels: dict[tuple[str, str], str],
    comparison: TariffComparisonSet | None = None,
) -> tuple[list[dict[str, Any]], Card]:
    """(scenario entries ``{"id", "label", "settings"}``, card Szenarien)."""
    scenarios: list[dict[str, Any]] = []
    items = [Item("Ist-Szenario", REFERENCE_TEXT, ORIGIN_ANSWER)]
    pv_ids = list(reference.get("pv_system_ids") or [])
    planned_ids = [field["id"] for field in pv_planned]
    planned_kwp = sum(float(field["kwp"]) for field in pv_planned)
    with_pv = dict(planned_export or {})
    if pv_planned:
        label = f"Mit PV {fmt_number(planned_kwp, 1)} kWp"
        scenarios.append(
            {
                "id": "einrichtung_mit_pv",
                "label": label,
                "settings": _settings(
                    reference, pv_system_ids=[*pv_ids, *planned_ids], **with_pv
                ),
            }
        )
        items.append(Item(label, "Ist-Szenario mit der geplanten PV-Anlage", ORIGIN_ANSWER))
    if battery_planned is not None:
        label = f"Mit Batterie {fmt_number(battery_planned['battery_capacity_kwh'], 1)} kWh"
        changes: dict[str, Any] = {"battery_ids": [battery_planned["id"]]}
        text = "Ist-Szenario mit der geplanten Batterie"
        if pv_planned:
            label += f" und PV {fmt_number(planned_kwp, 1)} kWp"
            changes.update(pv_system_ids=[*pv_ids, *planned_ids], **with_pv)
            text += " und der geplanten PV-Anlage"
        scenarios.append(
            {"id": "einrichtung_mit_batterie", "label": label, "settings": _settings(reference, **changes)}
        )
        items.append(Item(label, text, ORIGIN_ANSWER))
    if comparison is not None:
        compared, compared_items = _derive_comparisons(reference, comparison, tariff_labels)
        scenarios.extend(compared)
        items.extend(compared_items)
    elif not import_is_dynamic:
        tariff_id = defaults["planning"]["dynamic_import_tariff_by_land"][land]
        key = ("import", tariff_id)
        if key not in tariff_labels:
            raise ValueError(
                f"Dynamischer Tarif '{tariff_id}' für {land} steht nicht im Tarifkatalog."
            )
        settings = _settings(reference, import_tariff_id=tariff_id)
        settings.pop(USER_IMPORT_CENT_KEY, None)
        scenarios.append(
            {"id": "einrichtung_dynamischer_tarif", "label": "Mit dynamischem Tarif", "settings": settings}
        )
        items.append(
            Item(
                "Mit dynamischem Tarif",
                f"Ist-Szenario mit {tariff_labels[key]}",
                ORIGIN_TYPE_DEFAULT,
                "Ihr Bezugstarif ist ein Festpreis; der Vergleich zeigt, was ein stündlicher "
                "Börsenpreis bringt",
            )
        )
    return scenarios, Card(STEP_SCENARIOS, "Szenarien", tuple(items))
