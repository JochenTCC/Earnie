"""Step tf1.grid_fees_2027 — a site's ``grid_fees.json`` from the 2026 to the 2027 regulations.

**Not registered yet:** the renewables contribution for 2027 is set by an ordinance that is not
published (``CONTRIBUTION_2027 is None``). Everything else is final; passages and tables:
``docs/dev/AT-levies-2027-research.md`` and ``docs/dev/SNE-G-V-2027-Research.md``. How to switch it
on: ``backlog/Backlog.md``, **Grid catalog upkeep**.

Like ``tf1.grid_area_levies`` a correction of data without a format change, in the wizard only
(``attended_only``): a recorder snapshot keeps the prices its plan was made with. It follows that
step in the chain. An area is open while it names the levy set of 2026, so every answer closes it.
Grid prices that differ from the 2026 regulation, and changed levies, may be kept by hand: the user
decides. The dry run of the wizard has no answers, so an area ``tf1.grid_area_levies`` asks about is
still without levies there; it counts as undecided and its question is part of the plan. In the run
with answers that step has settled it. Areas without the levy set (``components: []``) and ``user_grid_fees.json`` stay untouched.
"""
from __future__ import annotations

import copy
from typing import Any, NamedTuple

from runtime_store.migration.steps import grid_area_levies as levies_2026
from runtime_store.migration.types import (
    Answers,
    Blocker,
    Docs,
    ManualTodo,
    MigrationStep,
    Question,
    StepResult,
)

STEP_ID = "tf1.grid_fees_2027"
GRID_FEES = levies_2026.GRID_FEES
USER_GRID_FEES = "user_grid_fees.json"
OLD_LEVY_SET_ID = levies_2026.LEVY_SET_ID
LEVY_SET_ID = "AT_NE7_LEVIES_2027"
RULE_SET_ID = "AT_NE7"
Q_AREA_PREFIX = f"{STEP_ID}.area:"
Q_LEVIES = f"{STEP_ID}.levies"
CHOICE_UPDATE = "Auf 2027 umstellen"
CHOICE_KEEP = "Eigene Werte behalten"
_CHOICES = (CHOICE_UPDATE, CHOICE_KEEP)
_SNE_T_V = "SNE-T-V 2027, BGBl. II Nr. 381/2026 (in Kraft ab 01.01.2027)"
_CHECKED_AT = "2026-12-26"
_HINT_UNDECIDED = (
    f" Die Antwort zählt nur, wenn du bei diesem Netzbereich „{levies_2026.CHOICE_ADD}“ gewählt hast."
)
_OLD_FLAT_EUR = 54.0
_FLAT_EUR = 82.8  # 690 cent per month


class Contribution(NamedTuple):
    """Erneuerbaren-Förderbeitrag, Netzebene 7: cent/kWh on work price and grid loss, EUR/year on the flat fee."""

    unmetered: float
    metered: float
    loss: float
    flat: float
    source: str


# Set from the Erneuerbaren-Förderbeitragsverordnung 2027 (EAG § 75 Abs. 2) once it is in BGBl. II.
CONTRIBUTION_2027: Contribution | None = None


class _Area(NamedTuple):
    letter: str  # of § 5 Abs. 1 Z 6
    number: int  # of the table in § 11 lit. b
    unmetered: float
    metered: float
    grid_loss: float
    tiered_from: str | None = None  # § 5 Abs. 2: capacity price for every house within 2027


_AREAS: dict[str, _Area] = {
    "AT-BGLD": _Area("a", 2, 8.43, 5.82, 0.0),
    "AT-KTN": _Area("b", 3, 10.52, 5.95, 0.667, "1. Juli 2027"),
    "AT-KLGF": _Area("c", 4, 6.26, 4.05, 0.629, "1. Juli 2027"),
    "AT-NOE": _Area("d", 5, 7.52, 5.96, 0.269),
    "AT-OOE": _Area("e", 6, 6.42, 4.75, 0.559),
    "AT-LINZ": _Area("f", 7, 5.96, 3.44, 0.306),
    "AT-SBG": _Area("g", 8, 6.4, 3.81, 0.494, "1. Oktober 2027"),
    "AT-STMK": _Area("h", 9, 8.29, 6.44, 0.346),
    "AT-GRAZ": _Area("i", 10, 5.36, 4.32, 0.707),
    "AT-TIROL": _Area("j", 11, 6.66, 3.59, 0.514),
    "AT-IBK": _Area("k", 12, 8.31, 5.9, 0.612),
    "AT-VBG": _Area("l", 13, 4.21, 2.57, 0.487),
    "AT-WIEN": _Area("m", 14, 6.58, 4.03, 0.588),
    "AT-KLWT": _Area("n", 15, 16.67, 10.72, 0.35),
}

_WINAP: dict[str, Any] = {
    "id": "WiNAP",
    "label": "Winter-Nieder-Arbeitspreis",
    "status": "verordnet",
    "valid_from": "2027-10-01",
    "valid_to": None,
    "months": [10, 11, 12, 1, 2, 3],
    "time": {"from": "23:00", "to": "05:00"},
    "weekdays": None,
    "effect": {"mode": "percent_off", "value": 20.0},
    "requires": ["quarter_hour_meter"],
    "source": "SNE-G-V, BGBl. II Nr. 299/2026, § 7 Abs. 4 und § 32 Abs. 4; Höhe: SNE-T-V 2027, BGBl. II Nr. 381/2026, § 5",
    "note": "Voraussetzung: gemessene Viertelstundenwerte (SNE-G-V § 7 Abs. 5).",
}
_SNAP_SOURCE = "SNE-G-V, BGBl. II Nr. 299/2026, § 7 Abs. 3; Höhe: SNE-T-V 2027, BGBl. II Nr. 381/2026, § 5"


def _levy_set(contribution: Contribution) -> dict[str, Any]:
    return {
        "label": "Bundesweite Abgaben, Netzebene 7, 2027",
        "components": [
            {
                "id": "renewables_contribution",
                "label": "Erneuerbaren-Förderbeitrag auf den Arbeitspreis",
                "cent_kwh": {"unmetered_power": contribution.unmetered, "metered_power": contribution.metered},
                "source": contribution.source,
            },
            {
                "id": "renewables_contribution_loss",
                "label": "Erneuerbaren-Förderbeitrag auf das Netzverlustentgelt",
                "cent_kwh": contribution.loss,
                "source": contribution.source,
            },
            {
                "id": "electricity_levy",
                "label": "Elektrizitätsabgabe",
                "cent_kwh": 1.5,
                "source": "Elektrizitätsabgabegesetz § 4 Abs. 2 (die Ermäßigung nach § 7 Abs. 16 endet mit 2026)",
            },
        ],
        "fixed_eur_year": [
            {
                "id": "renewables_contribution_flat",
                "label": "Erneuerbaren-Förderbeitrag auf die Grundpauschale",
                "eur_year": {"unmetered_power": contribution.flat, "metered_power": None},
                "source": contribution.source,
                "note": "Der Betrag je kW für gemessene Leistung ist nicht modelliert.",
            },
            {
                "id": "renewables_flat_fee",
                "label": "Erneuerbaren-Förderpauschale",
                "eur_year": 0.0,
                "source": "EAG § 73 Abs. 1 in der Fassung BGBl. I Nr. 112/2026: 2027 nicht zu entrichten",
            },
        ],
        "source": "Gesetze und Verordnungen für das Kalenderjahr 2027, je Position angegeben",
    }


def _doc_part(docs: Docs, key: str, kind: type) -> Any:
    doc = docs.get(GRID_FEES)
    part = doc.get(key) if isinstance(doc, dict) else None
    return part if isinstance(part, kind) else kind()


def _open_areas(docs: Docs) -> list[dict[str, Any]]:
    areas = _doc_part(docs, "areas", list)
    return [area for area in areas if isinstance(area, dict) and area.get("levy_set") == OLD_LEVY_SET_ID]


def _undecided_areas(docs: Docs) -> list[dict[str, Any]]:
    """Dry run only: areas whose question of ``tf1.grid_area_levies`` has no answer yet."""
    areas = _doc_part(docs, "areas", list)
    return [area for area in areas if isinstance(area, dict) and levies_2026.is_open(area)]


def _values(parts: Any, key: str) -> dict[str, Any]:
    """Only the amounts: a site may have older labels, sources or notes."""
    return {str(part.get("id")): part.get(key) for part in parts or () if isinstance(part, dict)}


def _levy_values(levy_set: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    data = levy_set if isinstance(levy_set, dict) else {}
    return _values(data.get("components"), "cent_kwh"), _values(data.get("fixed_eur_year"), "eur_year")


def _own_levies(docs: Docs) -> bool:
    current = _doc_part(docs, "levy_sets", dict).get(OLD_LEVY_SET_ID)
    return _levy_values(current) != _levy_values(levies_2026.LEVY_SET)


def _own_prices(area: dict[str, Any]) -> bool:
    """A catalog area whose grid prices are not those of the 2026 regulation."""
    old = levies_2026.AREAS.get(str(area.get("id")))
    return old is not None and (
        area.get("base_cent_kwh") != {"unmetered_power": old.unmetered, "metered_power": old.metered}
        or _values(area.get("components"), "cent_kwh") != {"grid_loss": old.grid_loss}
        or _values(area.get("fixed_eur_year"), "eur_year")
        != {"grid_base_fee": {"unmetered_power": _OLD_FLAT_EUR, "metered_power": None}}
    )


def detect(docs: Docs) -> bool:
    return bool(_open_areas(docs) or _undecided_areas(docs))


def _area_question(area: dict[str, Any], hint: str = "") -> Question:
    new = _AREAS[str(area["id"])]
    return Question(
        id=f"{Q_AREA_PREFIX}{area['id']}",
        step_id=STEP_ID,
        prompt_de=(
            f"Netzbereich „{area.get('label') or area['id']}“ ({area['id']}): Die Netzentgelte in "
            f"`grid_fees.json` (Arbeitspreis {area.get('base_cent_kwh')}) weichen von der Verordnung für 2026 ab. "
            f"Die Verordnung für 2027 nennt {new.unmetered} Cent/kWh (nicht gemessene Leistung) und "
            f"{new.metered} Cent/kWh (gemessene Leistung), {new.grid_loss} Cent/kWh Netzverlustentgelt und "
            f"{_FLAT_EUR} Euro Grundpauschale im Jahr. „{CHOICE_KEEP}“ ist richtig, wenn du die Werte selbst pflegst."
            f"{hint}"
        ),
        kind="choice",
        required=True,
        choices=_CHOICES,
    )


def questions_for(docs: Docs) -> tuple[Question, ...]:
    open_areas = _open_areas(docs)
    questions = [_area_question(area) for area in open_areas if _own_prices(area)]
    questions += [_area_question(area, _HINT_UNDECIDED) for area in _undecided_areas(docs)]
    if open_areas and _own_levies(docs):
        questions.append(
            Question(
                id=Q_LEVIES,
                step_id=STEP_ID,
                prompt_de=(
                    f"Die bundesweiten Abgaben in `grid_fees.json` ({OLD_LEVY_SET_ID}) wurden geändert, zum Beispiel "
                    "wegen einer Befreiung. Sollen die Abgaben für 2027 eingetragen werden oder bleiben deine Werte?"
                ),
                kind="choice",
                required=True,
                choices=_CHOICES,
            )
        )
    return tuple(questions)


def _blocked(docs: Docs, message: str) -> StepResult:
    return StepResult(docs=docs, changed_files=(), blockers=(Blocker(step_id=STEP_ID, message_de=message),))


def _unknown_answer(docs: Docs, answers: Answers) -> str | None:
    for question in questions_for(docs):
        choice = answers.get(question.id)
        if choice not in (None, "", *_CHOICES):
            return f"Unbekannte Antwort '{choice}' für {question.id} (erlaubt: {', '.join(_CHOICES)})."
    return None


def _write_area_prices(area: dict[str, Any]) -> None:
    new = _AREAS[str(area["id"])]
    note = (
        "Gemessene Leistung zahlt stattdessen einen Leistungspreis. Das ist nicht modelliert; "
        "ein Haus mit gemessener Leistung trägt eigene Werte ein."
    )
    if new.tiered_from:
        note += (
            f" Ab {new.tiered_from} gelten in diesem Netzbereich ein Leistungspreis für alle und ein anderer "
            "Arbeitspreis (SNE-T-V 2027 § 5 Abs. 2). Diese Werte sind hier noch nicht enthalten."
        )
    source = f"{_SNE_T_V}: § 5 Abs. 1 Z 6 lit. {new.letter} (Netzebene 7), § 11 lit. b Z {new.number} (Netzverlustentgelt)"
    area["base_cent_kwh"] = {"unmetered_power": new.unmetered, "metered_power": new.metered}
    area["components"] = [{"id": "grid_loss", "label": "Netzverlustentgelt", "cent_kwh": new.grid_loss}]
    area["fixed_eur_year"] = [
        {
            "id": "grid_base_fee",
            "label": "Netznutzungsentgelt Grundpauschale (nicht gemessene Leistung)",
            "eur_year": {"unmetered_power": _FLAT_EUR, "metered_power": None},
            "note": note,
        }
    ]
    area["source"] = source
    area["check"] = {"state": "checked", "checked_at": _CHECKED_AT, "source": source}


def _is_draft_winap(rule: Any) -> bool:
    if not isinstance(rule, dict) or rule.get("id") != "WiNAP" or rule.get("status") != "entwurf":
        return False
    return (rule.get("effect") or {}).get("value") is None


def _update_rules(doc: dict[str, Any]) -> None:
    """The catalog's draft WiNAP becomes the decided one; a rule the user gave a value stays."""
    rules = (doc.get("rule_sets") or {}).get(RULE_SET_ID) or []
    for index, rule in enumerate(rules):
        if _is_draft_winap(rule):
            rules[index] = copy.deepcopy(_WINAP)
        elif isinstance(rule, dict) and rule.get("id") == "SNAP" and str(rule.get("source")).startswith("SNE-V 2018"):
            rule["source"] = _SNAP_SOURCE


def _new_levies(docs: Docs, contribution: Contribution, answers: Answers) -> dict[str, Any]:
    if _own_levies(docs) and answers.get(Q_LEVIES) == CHOICE_KEEP:
        own = copy.deepcopy(_doc_part(docs, "levy_sets", dict).get(OLD_LEVY_SET_ID))
        own["label"] = "Bundesweite Abgaben, Netzebene 7, eigene Werte"
        return own
    return _levy_set(contribution)


def apply(docs: Docs, answers: Answers) -> StepResult:
    if CONTRIBUTION_2027 is None:
        return _blocked(docs, "Der Erneuerbaren-Förderbeitrag für 2027 ist in dieser Earnie-Version nicht hinterlegt.")
    message = _unknown_answer(docs, answers)
    if message is not None:
        return _blocked(docs, message)
    if not _open_areas(docs):  # dry run with undecided areas only
        return StepResult(docs=docs, changed_files=())
    levies = _new_levies(docs, CONTRIBUTION_2027, answers)
    out = {key: copy.deepcopy(value) for key, value in docs.items()}
    doc = out[GRID_FEES]
    levy_sets = doc.setdefault("levy_sets", {})
    if levy_sets.get(LEVY_SET_ID, levies) != levies:
        return _blocked(
            docs,
            f"grid_fees.json: Der Abgabensatz {LEVY_SET_ID} ist schon vorhanden und weicht ab. "
            "Bitte den Eintrag prüfen, dann erneut migrieren.",
        )
    for area in _open_areas(out):
        known = str(area.get("id")) in _AREAS
        # A planner dry run has no answers yet; the runner requires them.
        if known and (not _own_prices(area) or answers.get(f"{Q_AREA_PREFIX}{area['id']}") == CHOICE_UPDATE):
            _write_area_prices(area)
        area["levy_set"] = LEVY_SET_ID
    levy_sets.pop(OLD_LEVY_SET_ID, None)
    levy_sets[LEVY_SET_ID] = levies
    _update_rules(doc)
    return StepResult(docs=out, changed_files=(GRID_FEES,))


def _keeps_own_prices(area: Any) -> bool:
    new = _AREAS.get(str(area.get("id"))) if isinstance(area, dict) else None
    return new is not None and (
        area.get("base_cent_kwh") != {"unmetered_power": new.unmetered, "metered_power": new.metered}
        or area.get("levy_set") != LEVY_SET_ID
        or _values(area.get("components"), "cent_kwh") != {"grid_loss": new.grid_loss}
        or _values(area.get("fixed_eur_year"), "eur_year")
        != {"grid_base_fee": {"unmetered_power": _FLAT_EUR, "metered_power": None}}
    )


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    if before.get(GRID_FEES) == after.get(GRID_FEES):
        return []
    texts = [
        "Der Netzkatalog enthält jetzt die Netzentgelte und Abgaben für 2027. Pläne, Spar-Ledger und neue "
        "Läufe im Szenario-Explorer rechnen ab sofort damit, auch für frühere Zeiträume. Ältere Ergebnisse sind "
        "dadurch nicht direkt vergleichbar."
    ]
    kept = [str(area["id"]) for area in _doc_part(after, "areas", list) if _keeps_own_prices(area)]
    if kept:
        texts.append(
            f"Diese Netzbereiche behalten eigene Werte: {', '.join(kept)}. "
            "Bitte mit dem Preisblatt 2027 vergleichen, wenn dein Haus einen davon nutzt."
        )
    user_doc = after.get(USER_GRID_FEES)
    if isinstance(user_doc, dict) and user_doc.get("areas"):
        texts.append(
            "Eigene Netzbereiche (`user_grid_fees.json`) hat Earnie nicht geändert. "
            "Bitte Arbeitspreis, Abgaben und Zeitfenster (SNAP, WiNAP) dort mit dem Preisblatt 2027 vergleichen."
        )
    return [ManualTodo(step_id=STEP_ID, text_de=text) for text in texts]


STEP = MigrationStep(
    id=STEP_ID,
    data_model=5,
    title_de="Netzbereiche: Netzentgelte und bundesweite Abgaben 2027",
    files=(GRID_FEES,),
    detect=detect,
    apply=apply,
    manual_todos=manual_todos,
    questions_for=questions_for,
    attended_only=True,
)
