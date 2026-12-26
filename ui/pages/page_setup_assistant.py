"""Einrichtung: the setup assistant (epic SetupAssistant, design docs/dev/setup-assistant.md).

A rule-based interview in steps; the last step shows the proposal with the origin of every
value, and „Übernehmen“ writes house profile, components and the Ist-Szenario in one go
(``setup_assistant.apply``). The answers are kept in ``setup_assistant.json`` next to
``house_profiles.json``, so the assistant can be opened again and continued.
"""
from __future__ import annotations

from typing import Any

import streamlit as st

from setup_assistant.answers import (
    load_answers_document,
    missing_answers,
    save_answers_document,
)
from setup_assistant.comparisons import TariffComparisonSet
from setup_assistant.proposal import (
    ORIGIN_LABELS,
    Card,
    IncompleteAnswersError,
    Proposal,
    build_proposal,
)
from setup_assistant.questions import STEP_IDS, STEP_VORSCHLAG, STEPS, step_index
from ui.help_hint import render_page_title_with_help
from ui.setup_assistant_steps import ANSWERS_KEY, STEP_RENDERERS

CREATED_KEY = "setup_assistant_created"
STEP_KEY = "setup_assistant_step"
PATH_KEY = "setup_assistant_path"
APPLIED_KEY = "setup_assistant_applied"

_HELP = (
    "Der Einrichtungsassistent fragt nach dem, was Sie über Ihr Haus wissen: Ort, Personen, "
    "Haushaltsgeräte, E-Auto, Heizung, PV-Anlage, Batterie und Stromtarif. Daraus leitet er ein "
    "Hausprofil, die Komponenten, das Ist-Szenario und Vergleichsszenarien ab und zeigt bei jedem Wert, woher er kommt (Ihre Angabe, Typ-Vorgabe "
    "oder berechnet). Gespeichert wird erst mit **Übernehmen**; danach lässt sich alles im "
    "Hauskonfigurator und im Szenarienkonfigurator ändern. Ihre Antworten bleiben erhalten, "
    "so dass Sie die Einrichtung später fortsetzen oder ändern können."
)


def _answers_path() -> str:
    from runtime_store.persist_paths import resolve_setup_assistant_json_path

    return resolve_setup_assistant_json_path()


def _first_open_step(answers: dict[str, dict[str, Any]]) -> str:
    gaps = missing_answers(answers)
    return next((step for step in STEP_IDS if step in gaps), STEP_VORSCHLAG)


def _clear_widget_state() -> None:
    for key in [k for k in st.session_state if str(k).startswith("sa_")]:
        del st.session_state[key]


def _ensure_state() -> bool:
    """Load the answers once per answers file (cloud sessions have their own); False on error."""
    path = _answers_path()
    if st.session_state.get(PATH_KEY) == path and ANSWERS_KEY in st.session_state:
        return True
    try:
        doc = load_answers_document(path)
    except (ValueError, OSError) as exc:
        st.error(
            f"Die gespeicherten Antworten ({path}) lassen sich nicht lesen: {exc}. Datei "
            "korrigieren oder löschen, dann die Seite neu laden."
        )
        return False
    _clear_widget_state()
    st.session_state[ANSWERS_KEY] = doc["answers"]
    st.session_state[CREATED_KEY] = doc["created"]
    # Already applied once: open on the proposal; otherwise on the first step with gaps.
    st.session_state[STEP_KEY] = (
        STEP_VORSCHLAG if doc["created"] else _first_open_step(doc["answers"])
    )
    st.session_state[PATH_KEY] = path
    st.session_state.pop(APPLIED_KEY, None)
    return True


def _save_answers() -> None:
    save_answers_document(
        _answers_path(), st.session_state[ANSWERS_KEY], st.session_state[CREATED_KEY]
    )


def _go_to(step_id: str) -> None:
    """Button callback: keep the answers on disk, then show ``step_id``."""
    _save_answers()
    st.session_state[STEP_KEY] = step_id
    st.session_state.pop(APPLIED_KEY, None)


def _render_progress(current: str) -> None:
    gaps = missing_answers(st.session_state[ANSWERS_KEY])
    parts: list[str] = []
    for number, step in enumerate(STEPS, start=1):
        done = step.id != STEP_VORSCHLAG and step.id not in gaps
        text = f"{number} {step.title}{' ✓' if done else ''}"
        parts.append(f"**[{text}]**" if step.id == current else text)
    st.markdown(" · ".join(parts))


def _render_navigation(current: str) -> None:
    index = step_index(current)
    with st.container(horizontal=True, horizontal_alignment="distribute"):
        if index > 0:
            st.button(
                "Zurück", key="sa_nav_back", on_click=_go_to, args=(STEP_IDS[index - 1],)
            )
        if index < len(STEP_IDS) - 1:
            label = "Zum Vorschlag" if STEP_IDS[index + 1] == STEP_VORSCHLAG else "Weiter"
            st.button(
                label,
                key="sa_nav_next",
                type="primary",
                on_click=_go_to,
                args=(STEP_IDS[index + 1],),
            )


# --- proposal --------------------------------------------------------------------------------


def _tariff_labels() -> dict[tuple[str, str], str]:
    from ui.setup_assistant_steps import tariff_choices

    labels: dict[tuple[str, str], str] = {}
    for direction in ("import", "export"):
        for tariff_id, label in tariff_choices(direction, None).items():
            labels[(direction, tariff_id)] = label
    return labels


def _dynamic_import_ids() -> frozenset[str]:
    """Import tariffs with an hourly exchange price (type ``spot_hourly``)."""
    from ui.house_config_io import list_import_tariffs

    return frozenset(str(t["id"]) for t in list_import_tariffs() if t.get("type") == "spot_hourly")


def _comparison() -> TariffComparisonSet | None:
    """The user test environment compares with the dynamic vkw tariffs; else the usual rule."""
    from runtime_store.user_test import is_user_test
    from setup_assistant.comparisons import VKW_COMPARISON

    return VKW_COMPARISON if is_user_test() else None


def _grid_area_labels() -> dict[str, str]:
    from ui.setup_assistant_steps import grid_areas

    return {area_id: area["label"] for area_id, area in grid_areas().items()}


def _card_table(card: Card) -> str:
    rows = ["| | Wert | Herkunft |", "| --- | --- | --- |"]
    for item in card.items:
        origin = ORIGIN_LABELS[item.origin]
        if item.explanation:
            origin = f"{origin}: {item.explanation}"
        rows.append(f"| {item.label} | {item.value} | {origin} |")
    return "\n".join(rows)


def _render_card(card: Card) -> None:
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader(card.title)
            if card.step != STEP_VORSCHLAG:
                st.button(
                    "Antworten ändern",
                    key=f"sa_edit_{card.step}",
                    on_click=_go_to,
                    args=(card.step,),
                )
        if card.items:
            st.markdown(_card_table(card))
        for note in card.notes:
            st.caption(note)


def _apply(proposal: Proposal) -> None:
    from setup_assistant.apply import ApplyError, apply_proposal, default_paths
    from ui.house_config_io import reinit_after_write

    try:
        created = apply_proposal(
            proposal,
            answers=st.session_state[ANSWERS_KEY],
            created=st.session_state[CREATED_KEY],
            paths=default_paths(),
        )
    except ApplyError as exc:
        st.session_state[APPLIED_KEY] = {"error": str(exc)}
        return
    st.session_state[CREATED_KEY] = created
    st.session_state[APPLIED_KEY] = {"ok": True}
    reinit_after_write()


# „So wird das Ergebnis genauer“ (design § 6): what the forms add beyond the interview.
MORE_PRECISE: tuple[str, ...] = (
    "**Gemessenen Verbrauch hochladen:** Mit einer Verbrauchs-CSV (z. B. vom Smart Meter) rechnet "
    "Earnie mit Ihrem echten Tagesgang statt mit dem Richtwert (Hauskonfigurator → Hausprofil).",
    "**Heizung anlegen:** Heizsystem mit Wärmepumpe, Wärmespeicher oder Heizstab; ohne Heizung "
    "steckt Heizstrom in der Grundlast (Hauskonfigurator → Hausprofil, Gruppe Heizung).",
    "**Batterie und Wechselrichter genauer:** Leistung, Ladebereich und Wirkungsgrad aus dem "
    "Datenblatt (Hauskonfigurator → Komponenten).",
    "**PV genauer:** Verschattung und Horizont, mehrere Dachflächen (Hauskonfigurator → "
    "Komponenten).",
    "**Geräte und E-Auto prüfen:** Läufe pro Woche, Startzeiten, Ladezeiten (Hauskonfigurator → "
    "Hausprofil).",
)


def _start_first_result() -> None:
    from ui.setup_assistant_run import request_first_result

    request_first_result()


def _render_applied_result() -> None:
    result = st.session_state.get(APPLIED_KEY)
    if not result:
        return
    if "error" in result:
        st.error(result["error"])
        return
    from runtime_store.user_test import is_user_test

    if is_user_test():
        from ui.user_test_ui import render_applied

        render_applied()
        return
    from ui.navigation import _NAV_PAGES_SESSION_KEY, switch_to_page

    saved = "Übernommen: Hausprofil, Komponenten, Ist-Szenario und Vergleichsszenarien sind gespeichert."
    if "scenario-explorer" in st.session_state.get(_NAV_PAGES_SESSION_KEY, {}):
        st.success(
            f"{saved} **Jetzt rechnen** erzeugt die Verbrauchsdaten und rechnet alle Szenarien "
            "im Szenario-Explorer; das dauert je nach Rechner einige Minuten."
        )
        if st.button("Jetzt rechnen", key="sa_compute", type="primary", on_click=_start_first_result):
            switch_to_page("scenario-explorer")
    else:
        st.success(saved)
        st.info(
            "Der Szenario-Explorer ist in dieser Installation nicht freigeschaltet; das Ergebnis "
            "rechnen Sie dort, sobald er verfügbar ist."
        )
    st.markdown("**So wird das Ergebnis genauer**")
    st.markdown("\n".join(f"- {line}" for line in MORE_PRECISE))


def _render_changes(proposal: Proposal) -> bool:
    """On a re-apply: what would change per own object. False when the plan is refused.

    While the result of an apply is shown, the list appears only once the files changed
    since; until then there is nothing to apply again (False).
    """
    from setup_assistant.apply import ApplyError, default_paths, plan_apply
    from setup_assistant.changes import preview_changes

    created = st.session_state[CREATED_KEY]
    try:
        plan = plan_apply(proposal, created=created, paths=default_paths())
    except ApplyError as exc:
        st.error(str(exc))
        return False
    changes = preview_changes(plan, created)
    applied = st.session_state.get(APPLIED_KEY) or {}
    # The loader adds defaults to the written files, so the list is not empty right after it.
    if "ok" in applied and applied.setdefault("changes", changes) == changes:
        return False
    st.markdown("**Was sich beim erneuten Übernehmen ändert**")
    if not changes:
        st.caption("Nichts: Die Objekte des Assistenten entsprechen schon dem Vorschlag.")
        return True
    st.caption(
        "Nur Objekte, die der Assistent angelegt hat. Was Sie seitdem in den Formularen an "
        "ihnen geändert haben, wird überschrieben."
    )
    for change in changes:
        line = f"- **{change.kind} „{change.label}“:** {change.action}"
        if change.details:
            line += "\n" + "\n".join(f"  - `{detail}`" for detail in change.details)
        st.markdown(line)
    return True


def _render_gaps(error: IncompleteAnswersError) -> None:
    st.warning("Für den Vorschlag fehlen noch Antworten:")
    titles = {step.id: step.title for step in STEPS}
    for step_id, items in error.gaps.items():
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{titles[step_id]}:** " + "; ".join(items))
            st.button(
                "Ergänzen", key=f"sa_gap_{step_id}", on_click=_go_to, args=(step_id,)
            )


def _render_proposal() -> None:
    from setup_assistant.type_defaults import type_defaults

    try:
        proposal = build_proposal(
            st.session_state[ANSWERS_KEY],
            type_defaults(),
            tariff_labels=_tariff_labels(),
            grid_area_labels=_grid_area_labels(),
            dynamic_import_ids=_dynamic_import_ids(),
            comparison=_comparison(),
        )
    except IncompleteAnswersError as exc:
        _render_gaps(exc)
        return
    except ValueError as exc:
        st.error(f"Vorschlag nicht möglich: {exc}")
        return
    for card in proposal.cards:
        _render_card(card)
    for note in proposal.notes:
        st.info(note)
    for conflict in proposal.conflicts:
        st.error(conflict)
    applicable = not proposal.conflicts
    if applicable and st.session_state[CREATED_KEY]:
        applicable = _render_changes(proposal)
    st.button(
        "Übernehmen",
        key="sa_apply",
        type="primary",
        on_click=_apply,
        args=(proposal,),
        disabled=not applicable,
    )
    _render_applied_result()


def render() -> None:
    render_page_title_with_help("Einrichtung", _HELP, key="setup_assistant", page_docs_key="setup")
    if not _ensure_state():
        return
    current = st.session_state[STEP_KEY]
    _render_progress(current)
    step = STEPS[step_index(current)]
    st.subheader(step.title)
    st.caption(step.intro)
    if current == STEP_VORSCHLAG:
        _render_proposal()
    else:
        STEP_RENDERERS[current]()
    _render_navigation(current)

