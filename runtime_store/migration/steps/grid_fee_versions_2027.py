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


def _doc(docs: Docs) -> dict[str, Any]:
    doc = docs.get(GRID_FEES)
    return doc if isinstance(doc, dict) else {}


def _areas(docs: Docs) -> list[dict[str, Any]]:
    return [area for area in _doc(docs).get("areas") or () if isinstance(area, dict)]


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
        f" Ab {_german_date(start.valid_from)} gilt ein Arbeitspreis von {start.work} Cent/kWh, und das "
        "leistungsabhängige Netzentgelt ersetzt die Grundpauschale."
        if start
        else ""
    )
    own_charge = (
        " Dein eigener Eintrag für das leistungsabhängige Netzentgelt entfällt dabei."
        if area.get("capacity_charges")
        else ""
    )
    return Question(
        id=f"{Q_AREA_PREFIX}{area_id}",
        step_id=STEP_ID,
        prompt_de=(
            f"Netzbereich „{area.get('label') or area_id}“ ({area_id}): Die Netzentgelte in `grid_fees.json` "
            f"(Arbeitspreis {area.get('base_cent_kwh')}) weichen von der Verordnung für 2027 ab. Earnie kann die "
            f"verordneten Preise mit ihrem Datum eintragen: bis 31.12.2026 {old.unmetered} Cent/kWh, ab 01.01.2027 "
            f"{fees_2027.AREAS[area_id].unmetered} Cent/kWh (nicht gemessene Leistung).{change}{own_charge} "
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


def _without_foreign_charges(version: dict[str, Any]) -> dict[str, Any]:
    if "capacity_charges" not in version:
        return version
    first, last = version.get("valid_from") or "", version.get("valid_to") or "9999-12-31"
    charges = [
        charge
        for charge in version.pop("capacity_charges") or ()
        if (charge.get("valid_from") or "") <= last and (charge.get("valid_to") or "9999-12-31") >= first
    ]
    return {**version, "capacity_charges": charges} if charges else version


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
    area = {key: value for key, value in area.items() if key != "capacity_charges"}
    old = _dated(area, None, LAST_DAY_2026)
    levies_2026.write_regulation(old)
    old["levy_set"] = levy_set_2026
    new = _dated(area, FIRST_DAY_2027, start.previous_valid_to if start else None)
    fees_2027.write_regulation(new)
    return [old, new, _capacity_version(new, start)] if start else [old, new]


def _own_versions(area: dict[str, Any], levy_set_2026: str) -> list[dict[str, Any]]:
    old = _dated(area, None, LAST_DAY_2026)
    old["levy_set"] = levy_set_2026
    return [_without_foreign_charges(version) for version in (old, _dated(area, FIRST_DAY_2027, None))]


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
    levy_sets = doc.get("levy_sets") or {}
    if fees_2027.LEVY_SET_ID not in levy_sets:
        return _blocked(
            docs,
            f"grid_fees.json: Der Abgabensatz {fees_2027.LEVY_SET_ID} fehlt, wird aber von Netzbereichen verwendet. "
            "Bitte den Eintrag prüfen, dann erneut migrieren.",
        )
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


def _main_todo(after: Docs, kept: list[str]) -> str:
    areas = _areas(after)
    changing = [i for i in CAPACITY_STARTS if any(a["id"] == i and "capacity_charges" in a for a in areas) and i not in kept]
    labels = {str(area.get("id")): str(area.get("label") or area.get("id")) for area in areas}
    starts = ", ".join(f"{labels[i]} ab {_german_date(CAPACITY_STARTS[i].valid_from)}" for i in changing)
    text = "Der Netzkatalog enthält jetzt Preise mit Datum: bis 31.12.2026 und ab 01.01.2027."
    if starts:
        text += f" Dazu kommt ein weiterer Preiswechsel mit dem leistungsabhängigen Netzentgelt: {starts}."
    if (_doc(after).get("levy_sets") or {}).get(levies_2026.LEVY_SET_ID) is None:
        text += " Deine eigenen Abgaben gelten in allen Zeiträumen, auch vor 2027."
    else:
        scope = " in den Netzbereichen ohne eigene Werte" if kept else ""
        text += f" Zeiträume vor 2027 rechnen{scope} nicht mehr mit den Werten für 2027, sondern mit denen von 2026."
    return f"{text} Ältere Ergebnisse im Szenario-Explorer sind dadurch nicht direkt vergleichbar."


def _undated_ids(docs: Docs) -> list[str]:
    return [
        str(area["id"])
        for area in _areas(docs)
        if str(area.get("id")) in levies_2026.AREAS and not fees_2027.is_dated(area)
    ]


def _own_dated_ids(docs: Docs) -> list[str]:
    return [
        str(area["id"])
        for area in _areas(docs)
        if area.get("valid_from") == FIRST_DAY_2027 and fees_2027.has_own_prices_2027(area)
    ]


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    if before.get(GRID_FEES) == after.get(GRID_FEES):
        return []
    kept = _own_dated_ids(after)
    texts = [_main_todo(after, kept)]
    if kept:
        texts.append(f"Diese Netzbereiche behalten eigene Werte ohne Preiswechsel: {', '.join(kept)}.")
    dated_with_capacity = sorted(set(kept) & set(CAPACITY_STARTS))
    if dated_with_capacity:
        starts = ", ".join(f"{i} ab {_german_date(CAPACITY_STARTS[i].valid_from)}" for i in dated_with_capacity)
        texts.append(
            f"Dort trägt Earnie das leistungsabhängige Netzentgelt nicht ein ({starts}). "
            "Bitte selbst eintragen oder prüfen, wenn dein Haus einen dieser Netzbereiche nutzt."
        )
    undated = _undated_ids(after)
    if undated:
        texts.append(
            f"Diese Netzbereiche hat Earnie nicht geändert, weil sie eigene oder keine Abgaben nennen: "
            f"{', '.join(undated)}. Bitte mit dem Preisblatt 2027 vergleichen, wenn dein Haus einen davon nutzt."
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
