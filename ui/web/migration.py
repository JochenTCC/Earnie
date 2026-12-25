"""Configuration migration without Streamlit.

While a migration is pending, neither the configuration nor the daemon may load. ``scripts/run_web.py``
therefore serves this page instead of ``main.py``. After the migration the process restarts itself
and comes up as usual.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from typing import Any

from runtime_store.migration.gate import abort_message_de, plan_for_active_config
from runtime_store.migration.runner import run_migration
from runtime_store.migration.types import MigrationPlan, Question
from ui.pages import page_config_migration as shared
from ui.web import setup_mode
from ui.web.restart import restart_soon
from ui.web.server import WebServer

logger = logging.getLogger(__name__)

PAGE = "migration"


def _plan_id(plan: MigrationPlan) -> str:
    """Changes with everything the page shows: only a plan someone has seen is carried out."""
    return hashlib.sha256(repr(plan).encode("utf-8")).hexdigest()[:16]


def _question(question: Question) -> dict[str, Any]:
    return {
        "id": question.id,
        "kind": question.kind,
        "label": shared.question_label(question),
        "required": question.required,
        "choices": list(question.choices),
        "suggestion": question.default,
        "placeholder": shared.number_placeholder(question),
    }


def page() -> dict[str, Any]:
    plan = plan_for_active_config()
    log_text, log_note = shared.read_log_tail()
    return {
        "title": shared.PAGE_TITLE,
        "restored": setup_mode.restore_notice(),
        "plan": _plan_id(plan),
        "hint": shared.hint_text(plan),
        "captions": [line for line in (shared.previous_version_text(), shared.release_notes_link()) if line],
        "blockers": [blocker.message_de for blocker in plan.blockers],
        "steps": shared.step_lines(plan),
        "diffs": [{"name": diff.filename, "text": diff.unified_diff or shared.NO_DIFF} for diff in plan.file_diffs],
        "questions": [_question(question) for question in plan.questions],
        "todos": [todo.text_de for todo in plan.manual_todos],
        "can_run": plan.can_run,
        "blocked": None if plan.can_run else shared.BLOCKED_CAPTION,
        "command": shared.cli_command(plan),
        "summary": abort_message_de(plan),
        "log": {"text": log_text or None, "note": log_note or (None if log_text else shared.LOG_EMPTY)},
    }


def _checked(question: Question, value: Any) -> Any:
    """One answer in the type its Streamlit widget would return; ``None`` = not answered."""
    if question.kind == "bool" and isinstance(value, bool):
        return value
    if value is None and question.kind != "bool":
        return None
    if question.kind == "choice" and value in question.choices:
        return value
    if question.kind == "str" and isinstance(value, str):
        return value
    if question.kind == "number" and type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return float(value)
    raise ValueError(f"Ungültige Antwort auf „{question.prompt_de}“.")


def run(raw: bytes) -> dict[str, Any]:
    body = json.loads(raw)
    if not isinstance(body, dict) or not isinstance(body.get("answers"), dict):
        raise ValueError("Eingabe ist kein JSON-Objekt mit Antworten.")
    plan = plan_for_active_config()
    if body.get("plan") != _plan_id(plan):
        raise ValueError(
            "Die Konfiguration hat sich geändert, seit diese Seite geladen wurde (zum Beispiel in einem "
            "anderen Fenster migriert). Bitte die Seite neu laden."
        )
    known = {question.id: question for question in plan.questions}
    unknown = sorted(set(body["answers"]) - set(known))
    if unknown:
        raise ValueError(f"Unbekannte Fragen: {', '.join(unknown)}")
    answers = {key: _checked(known[key], value) for key, value in body["answers"].items()}
    report = run_migration(plan.config_dir, answers)
    logger.info("Konfiguration migriert: %s, Backup: %s", ", ".join(report.applied_step_ids), report.backup_dir)
    return {
        "done": shared.DONE,
        "backup": report.backup_dir,
        "steps": shared.applied_lines(report.applied_step_ids),
        "written": shared.written_text(report.written_files),
        "todos": [todo.text_de for todo in report.manual_todos],
        "restart_error": _restart(),
    }


def _restart() -> str | None:
    """The migration is done and its report has to be shown, also when the restart is refused."""
    try:
        restart_soon()
    except ValueError as exc:
        return str(exc)
    return None


def create_server(port: int, **options: Any) -> WebServer:
    return setup_mode.create_server(port, PAGE, page, {"/api/migration/run": run}, **options)
