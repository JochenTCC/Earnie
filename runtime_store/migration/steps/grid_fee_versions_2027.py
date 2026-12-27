"""Step tf1.grid_fee_versions_2027 (not registered yet): price versions with dates in ``grid_fees.json``."""
from __future__ import annotations

import copy
from typing import Any, NamedTuple

from runtime_store.migration.steps import grid_area_levies as levies_2026
from runtime_store.migration.steps import grid_fees_2027 as fees_2027
from runtime_store.migration.types import (
    Answers,
    Blocker,
    Docs,
    ManualTodo,
    MigrationStep,
    Question,
    StepResult,
)

STEP_ID = "tf1.grid_fee_versions_2027"
GRID_FEES = levies_2026.GRID_FEES
Q_AREA_PREFIX = f"{STEP_ID}.area:"
CHOICE_REGULATION = "Preise der Verordnungen eintragen"
CHOICE_KEEP = fees_2027.CHOICE_KEEP
_CHOICES = (CHOICE_REGULATION, CHOICE_KEEP)
LAST_DAY_2026 = "2026-12-31"
FIRST_DAY_2027 = "2027-01-01"
_CHECKED_AT = "2026-12-27"
_HINT = (
    " Die Antwort zählt nur, wenn dieser Netzbereich nach den anderen Fragen noch eigene Werte hat."
)


class _CapacityStart(NamedTuple):
    """Prices of SNE-T-V 2027 § 5 Abs. 2: work price [cent/kWh], capacity [cent/kW and month]."""

    letter: str
    valid_from: str
    previous_valid_to: str
    work: float
    up_to_10_kw: float
    above_10_kw: float


CAPACITY_STARTS: dict[str, _CapacityStart] = {
    "AT-KTN": _CapacityStart("a", "2027-07-01", "2027-06-30", 7.79, 351.0, 527.0),
    "AT-KLGF": _CapacityStart("b", "2027-07-01", "2027-06-30", 5.68, 250.0, 375.0),
    "AT-SBG": _CapacityStart("c", "2027-10-01", "2027-09-30", 5.18, 210.0, 315.0),
}


def _areas(docs: Docs) -> list[dict[str, Any]]:
    doc = docs.get(GRID_FEES)
    areas = doc.get("areas") if isinstance(doc, dict) else None
    return [area for area in areas or () if isinstance(area, dict)]


def _is_open(area: dict[str, Any]) -> bool:
    return (
        str(area.get("id")) in levies_2026.AREAS
        and area.get("levy_set") == fees_2027.LEVY_SET_ID
        and not fees_2027.is_dated(area)
    )


def _undecided_areas(docs: Docs) -> list[dict[str, Any]]:
    return [area for area in _areas(docs) if levies_2026.is_open(area)]


def detect(docs: Docs) -> bool:
    return any(_is_open(area) for area in _areas(docs)) or bool(_undecided_areas(docs))


def _area_question(area: dict[str, Any]) -> Question:
    area_id = str(area["id"])
    old = levies_2026.AREAS[area_id]
    start = CAPACITY_STARTS.get(area_id)
    change = (
        f" Ab {_german_date(start.valid_from)} kommen ein Arbeitspreis von {start.work} Cent/kWh und das "
        "leistungsabhängige Netzentgelt dazu."
        if start
        else ""
    )
    return Question(
        id=f"{Q_AREA_PREFIX}{area_id}",
        step_id=STEP_ID,
        prompt_de=(
            f"Netzbereich „{area.get('label') or area_id}“ ({area_id}): Die Netzentgelte in `grid_fees.json` "
            f"(Arbeitspreis {area.get('base_cent_kwh')}) weichen von der Verordnung für 2027 ab. Earnie kann die "
            f"verordneten Preise mit ihrem Datum eintragen: bis 31.12.2026 {old.unmetered} Cent/kWh, ab 01.01.2027 "
            f"{fees_2027.AREAS[area_id].unmetered} Cent/kWh (nicht gemessene Leistung).{change} "
            f"„{CHOICE_KEEP}“ ist richtig, wenn du die Werte selbst pflegst. Sie gelten dann ohne Preiswechsel "
            f"weiter.{_HINT}"
        ),
        kind="choice",
        required=True,
        choices=_CHOICES,
    )


def _german_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}.{month}.{year}"


def questions_for(docs: Docs) -> tuple[Question, ...]:
    own = [area for area in _areas(docs) if _is_open(area) and fees_2027.has_own_prices_2027(area)]
    return tuple(_area_question(area) for area in (*own, *_undecided_areas(docs)))


def _blocked(docs: Docs, message: str) -> StepResult:
    return StepResult(docs=docs, changed_files=(), blockers=(Blocker(step_id=STEP_ID, message_de=message),))


def _unknown_answer(docs: Docs, answers: Answers) -> str | None:
    for question in questions_for(docs):
        choice = answers.get(question.id)
        if choice not in (None, "", *_CHOICES):
            return f"Unbekannte Antwort '{choice}' für {question.id} (erlaubt: {', '.join(_CHOICES)})."
    return None


def _dated(area: dict[str, Any], valid_from: str | None, valid_to: str | None) -> dict[str, Any]:
    dates = {"valid_from": valid_from, "valid_to": valid_to}
    head = {key: area[key] for key in ("id", "label") if key in area}
    rest = {key: copy.deepcopy(value) for key, value in area.items() if key not in {*head, *dates}}
    return {**head, **{key: value for key, value in dates.items() if value is not None}, **rest}


def _capacity_version(area: dict[str, Any], start: _CapacityStart) -> dict[str, Any]:
    prices = f"{fees_2027.SNE_T_V}: § 5 Abs. 2 lit. {start.letter} (Netzebene 7)"
    source = f"{prices}, § 11 lit. b Z {fees_2027.AREAS[str(area['id'])].number} (Netzverlustentgelt)"
    version = _dated(area, start.valid_from, None)
    version["base_cent_kwh"] = {"unmetered_power": start.work, "metered_power": start.work}
    version["fixed_eur_year"] = []
    version["capacity_charges"] = [
        {
            "id": "capacity_price",
            "label": "Leistungsabhängiges Netzentgelt",
            "status": "verordnet",
            "basis": "monthly_peak_15min",
            "min_kw": 2.0,
            "bands": [
                {"up_to_kw": 10.0, "cent_per_kw_month": start.up_to_10_kw},
                {"up_to_kw": None, "cent_per_kw_month": start.above_10_kw},
            ],
            "source": f"{prices}; Mindestleistung: SNE-G-V, BGBl. II Nr. 299/2026, § 6 Abs. 3 Z 2",
        }
    ]
    version["source"] = source
    version["check"] = {"state": "checked", "checked_at": _CHECKED_AT, "source": source}
    return version


def _regulation_versions(area: dict[str, Any], levy_set_2026: str) -> list[dict[str, Any]]:
    start = CAPACITY_STARTS.get(str(area["id"]))
    old = _dated(area, None, LAST_DAY_2026)
    levies_2026.write_regulation(old)
    old["levy_set"] = levy_set_2026
    new = _dated(area, FIRST_DAY_2027, start.previous_valid_to if start else None)
    fees_2027.write_regulation(new)
    return [old, new, _capacity_version(new, start)] if start else [old, new]


def _own_versions(area: dict[str, Any], levy_set_2026: str) -> list[dict[str, Any]]:
    old = _dated(area, None, LAST_DAY_2026)
    old["levy_set"] = levy_set_2026
    return [old, _dated(area, FIRST_DAY_2027, None)]


def _versions(area: dict[str, Any], levy_set_2026: str, answers: Answers) -> list[dict[str, Any]]:
    if fees_2027.has_own_prices_2027(area) and answers.get(f"{Q_AREA_PREFIX}{area['id']}") != CHOICE_REGULATION:
        return _own_versions(area, levy_set_2026)
    return _regulation_versions(area, levy_set_2026)


def apply(docs: Docs, answers: Answers) -> StepResult:
    if fees_2027.CONTRIBUTION_2027 is None:
        return _blocked(docs, "Der Erneuerbaren-Förderbeitrag für 2027 ist in dieser Earnie-Version nicht hinterlegt.")
    message = _unknown_answer(docs, answers)
    if message is not None:
        return _blocked(docs, message)
    if not any(_is_open(area) for area in _areas(docs)):
        return StepResult(docs=docs, changed_files=())
    out = {key: copy.deepcopy(value) for key, value in docs.items()}
    doc = out[GRID_FEES]
    levy_sets = doc["levy_sets"]
    own_levies = fees_2027.has_own_levies_2027(levy_sets[fees_2027.LEVY_SET_ID])
    levy_set_2026 = fees_2027.LEVY_SET_ID if own_levies else levies_2026.LEVY_SET_ID
    if not own_levies and levy_sets.setdefault(levy_set_2026, copy.deepcopy(levies_2026.LEVY_SET)) != levies_2026.LEVY_SET:
        return _blocked(
            docs,
            f"grid_fees.json: Der Abgabensatz {levy_set_2026} ist schon vorhanden und weicht ab. "
            "Bitte den Eintrag prüfen, dann erneut migrieren.",
        )
    areas: list[Any] = []
    for area in doc["areas"]:
        is_open = isinstance(area, dict) and _is_open(area)
        areas.extend(_versions(area, levy_set_2026, answers) if is_open else [area])
    doc["areas"] = areas
    return StepResult(docs=out, changed_files=(GRID_FEES,))


def _own_dated_ids(docs: Docs) -> list[str]:
    return [
        str(area["id"])
        for area in _areas(docs)
        if area.get("valid_from") == FIRST_DAY_2027 and fees_2027.has_own_prices_2027(area)
    ]


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    if before.get(GRID_FEES) == after.get(GRID_FEES):
        return []
    texts = [
        "Der Netzkatalog enthält jetzt Preise mit Datum: bis 31.12.2026, ab 01.01.2027 und für Kärnten und "
        "Klagenfurt ab 01.07.2027, für Salzburg ab 01.10.2027, dort mit dem leistungsabhängigen Netzentgelt. "
        "Zeiträume vor 2027 rechnen wieder mit den Preisen von 2026. Ältere Ergebnisse im Szenario-Explorer sind "
        "dadurch nicht direkt vergleichbar."
    ]
    kept = _own_dated_ids(after)
    if kept:
        texts.append(f"Diese Netzbereiche behalten eigene Werte ohne Preiswechsel: {', '.join(kept)}.")
    dated_with_capacity = sorted(set(kept) & set(CAPACITY_STARTS))
    if dated_with_capacity:
        starts = ", ".join(f"{i} ab {_german_date(CAPACITY_STARTS[i].valid_from)}" for i in dated_with_capacity)
        texts.append(
            f"Dort fehlt das leistungsabhängige Netzentgelt ({starts}). "
            "Bitte zum Stichtag selbst eintragen, wenn dein Haus einen dieser Netzbereiche nutzt."
        )
    return [ManualTodo(step_id=STEP_ID, text_de=text) for text in texts]


STEP = MigrationStep(
    id=STEP_ID,
    data_model=5,
    title_de="Netzbereiche: Preise mit Datum für 2026 und 2027",
    files=(GRID_FEES,),
    detect=detect,
    apply=apply,
    manual_todos=manual_todos,
    questions_for=questions_for,
    attended_only=True,
)
