"""ConfigMigration P3: German Streamlit wizard (plan → migrate → report → continue)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from runtime_store.migration.gate import (
    abort_message_de,
    model_range_label_de,
    plan_for_active_config,
)
from runtime_store.migration.registry import STEP_BY_ID
from runtime_store.migration.runner import MigrationError, run_migration
from runtime_store.migration.types import (
    Answers,
    FileDiff,
    ManualTodo,
    MigrationPlan,
    MigrationReport,
    Question,
)
from runtime_store.persist_paths import log_file
from ui.number_format import format_general
from ui.frontend import st
from ui.truth_banner import OFFICIAL_REPO_URL
from version import __version__

PAGE_TITLE = "Konfigurations-Migration"
DONE = "Migration abgeschlossen."
NO_DIFF = "(keine Diff-Ausgabe)"
BLOCKED_CAPTION = "Migration ist blockiert — siehe Blocker oben."
LOG_EMPTY = "Logdatei ist leer."

_LOG_TAIL_LINES = 100
_LOG_TAIL_BYTES = 128 * 1024
_SESSION_PHASE = "cfg_mig_phase"
_SESSION_REPORT = "cfg_mig_report"
_ANS_KEY_PREFIX = "cfg_mig_ans_"


def _last_run_version() -> str | None:
    from runtime_store.version_track import last_run_version_path

    path = last_run_version_path()
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read().strip()
    except OSError:
        return None
    return text or None


def read_log_tail() -> tuple[str | None, str | None]:
    target = Path(log_file())
    if not target.is_file():
        return None, f"Logdatei nicht gefunden: `{target}`"
    try:
        size = target.stat().st_size
        with target.open("rb") as handle:
            if size > _LOG_TAIL_BYTES:
                handle.seek(size - _LOG_TAIL_BYTES)
                chunk = handle.read(_LOG_TAIL_BYTES)
                nl = chunk.find(b"\n")
                if nl >= 0:
                    chunk = chunk[nl + 1 :]
            else:
                chunk = handle.read()
        text = chunk.decode("utf-8", errors="replace")
    except OSError as exc:
        return None, f"Logdatei nicht lesbar: {exc}"
    lines = text.splitlines()
    if len(lines) > _LOG_TAIL_LINES:
        lines = lines[-_LOG_TAIL_LINES:]
    return "\n".join(lines), None


def release_notes_url(version: str = __version__) -> str:
    """GitHub release page for the running Earnie version."""
    return f"{OFFICIAL_REPO_URL.rstrip('/')}/releases/tag/v{version}"


def resolve_export_bytes(export_kind: str) -> tuple[bytes, str]:
    """Return ``(data, filename)`` for a known ``export_kind``; fail loud otherwise."""
    raise ValueError(f"Unbekannter export_kind: {export_kind!r}")


def continue_after_migration() -> None:
    """Start ``main.py`` when ``EARNIE_AUTO_START_MAIN=1``; caller should ``st.rerun()``.

    Raises ``DaemonError`` when the start fails; the caller still leaves the report
    (the Optimierer-Dienst page, where the start can be retried, is only reachable
    from the app) and carries the error there as a flash notice.
    """
    from runtime_store.main_daemon import maybe_auto_start

    maybe_auto_start()


def _start_daemon_after_migration() -> dict[str, str]:
    """Start ``main.py`` right after a successful run (``EARNIE_AUTO_START_MAIN=1``).

    The Streamlit process stays in migration mode until "Weiter zur App", so nothing
    else would start the daemon (issue #61). Result: ``state`` is ``started``,
    ``running`` (already up), ``off`` (auto start disabled) or ``error``.
    """
    from runtime_store.env_vars import is_truthy
    from runtime_store.main_daemon import DaemonError, maybe_auto_start

    if not is_truthy("AUTO_START_MAIN"):
        return {"state": "off", "detail": ""}
    try:
        started = maybe_auto_start()
    except DaemonError as exc:
        return {"state": "error", "detail": str(exc)}
    if started is None:
        return {"state": "running", "detail": ""}
    return {"state": "started", "detail": f"PID {started.pid}"}


def report_pending() -> bool:
    """True after a finished run until "Weiter zur App" (app.py keeps showing the report)."""
    return st.session_state.get(_SESSION_PHASE) == "report"


def _store_report(report: MigrationReport, daemon: dict[str, str]) -> None:
    st.session_state[_SESSION_PHASE] = "report"
    st.session_state[_SESSION_REPORT] = {
        "daemon": daemon,
        "backup_dir": report.backup_dir,
        "applied_step_ids": list(report.applied_step_ids),
        "written_files": list(report.written_files),
        "manual_todos": [
            {
                "step_id": t.step_id,
                "text_de": t.text_de,
                "export_kind": t.export_kind,
            }
            for t in report.manual_todos
        ],
    }


def _report_from_session() -> dict[str, Any] | None:
    raw = st.session_state.get(_SESSION_REPORT)
    return raw if isinstance(raw, dict) else None


def _clear_report_session() -> None:
    st.session_state.pop(_SESSION_PHASE, None)
    st.session_state.pop(_SESSION_REPORT, None)


def hint_text(plan: MigrationPlan) -> str:
    return (
        f"Earnie {__version__} braucht eine Anpassung deiner Konfiguration "
        f"({model_range_label_de(plan)})."
    )


def previous_version_text() -> str | None:
    previous = _last_run_version()
    return f"Zuletzt gelaufene Version: `{previous}`" if previous else None


def release_notes_link() -> str:
    return f"[Release Notes]({release_notes_url()})"


def _render_hint(plan: MigrationPlan) -> None:
    st.warning(hint_text(plan))
    previous = previous_version_text()
    if previous:
        st.caption(previous)
    st.markdown(release_notes_link())


def step_lines(plan: MigrationPlan) -> list[str]:
    lines = []
    for step_id in plan.pending_step_ids:
        step = STEP_BY_ID.get(step_id)
        if step is None:
            lines.append(f"`{step_id}`")
            continue
        files = ", ".join(f"`{name}`" for name in step.files) or "—"
        lines.append(f"**{step.title_de}** (`{step_id}`) — Dateien: {files}")
    return lines


def _render_steps(plan: MigrationPlan) -> None:
    if not plan.pending_step_ids:
        return
    st.subheader("Schritte")
    for line in step_lines(plan):
        st.markdown(f"- {line}")
    if plan.file_diffs:
        st.subheader("Änderungen (Vorschau)")
        for diff in plan.file_diffs:
            _render_file_diff(diff)


def _render_file_diff(diff: FileDiff) -> None:
    with st.expander(diff.filename, expanded=False):
        st.code(diff.unified_diff or NO_DIFF, language="diff")


def _widget_key(question_id: str) -> str:
    return f"{_ANS_KEY_PREFIX}{question_id}"


def question_label(question: Question) -> str:
    label = question.prompt_de
    if not question.required:
        label = f"{label} (optional)"
    return label


def _render_choice_question(question: Question, label: str, key: str) -> Any:
    # Required choices start empty: no silent default (runner checks answers).
    return st.selectbox(
        label,
        options=list(question.choices),
        index=None if question.required else 0,
        placeholder="Bitte wählen",
        key=key,
    )


def _render_questions(questions: tuple[Question, ...]) -> Answers:
    if not questions:
        return {}
    st.subheader("Fragen")
    answers: Answers = {}
    for question in questions:
        key = _widget_key(question.id)
        label = question_label(question)
        if question.kind == "bool":
            answers[question.id] = st.checkbox(label, key=key)
        elif question.kind == "choice":
            if not question.choices:
                st.error(f"Frage `{question.id}` hat keine Auswahloptionen.")
                continue
            answers[question.id] = _render_choice_question(question, label, key)
        elif question.kind == "str":
            answers[question.id] = st.text_input(label, key=key)
        elif question.kind == "number":
            answers[question.id] = _render_number_question(question, label, key)
        else:
            st.error(
                f"Unbekannter Fragetyp `{question.kind}` für `{question.id}`."
            )
    return answers


def _take_suggestion(key: str, value: float) -> None:
    st.session_state[key] = float(value)


def number_placeholder(question: Question) -> str:
    if question.default is None:
        return "Bitte eingeben"
    return f"Vorschlag: {format_general(question.default)}"


def _render_number_question(question: Question, label: str, key: str) -> float | None:
    """Starts empty; a suggestion (``default``) is only taken on an explicit click."""
    value = st.number_input(
        label, min_value=0.0, value=None, step=0.1, placeholder=number_placeholder(question), key=key
    )
    if question.default is not None and value is None:
        st.button(
            f"Vorschlag übernehmen ({format_general(question.default)})",
            key=f"{key}__take_default",
            on_click=_take_suggestion,
            args=(key, question.default),
        )
    return value


def _render_blockers(plan: MigrationPlan) -> None:
    if not plan.blockers:
        return
    st.subheader("Blocker")
    for blocker in plan.blockers:
        st.error(blocker.message_de)


def _render_manual_todos(
    todos: tuple[ManualTodo, ...] | list[dict[str, Any]],
    *,
    as_checklist: bool,
) -> None:
    if not todos:
        return
    st.subheader("Manuelle Schritte außerhalb von Earnie")
    for index, todo in enumerate(todos):
        if isinstance(todo, ManualTodo):
            text = todo.text_de
            export_kind = todo.export_kind
            step_id = todo.step_id
        else:
            text = str(todo.get("text_de") or "")
            export_kind = todo.get("export_kind")
            step_id = str(todo.get("step_id") or "")
        if as_checklist:
            st.checkbox(text, key=f"cfg_mig_todo_chk_{step_id}_{index}")
        else:
            st.markdown(f"- {text}")
        if export_kind:
            _render_export_download(str(export_kind), index)


def _render_export_download(export_kind: str, index: int) -> None:
    try:
        data, filename = resolve_export_bytes(export_kind)
    except ValueError as exc:
        st.error(str(exc))
        return
    st.download_button(
        label=f"Download ({export_kind})",
        data=data,
        file_name=filename,
        key=f"cfg_mig_export_{index}_{export_kind}",
    )


def _render_migrate_button(plan: MigrationPlan, answers: Answers) -> None:
    disabled = not plan.can_run
    clicked = st.button(
        "Backup anlegen und migrieren",
        disabled=disabled,
        type="primary",
        key="cfg_mig_run",
    )
    if disabled:
        st.caption(BLOCKED_CAPTION)
        return
    if not clicked:
        return
    try:
        report = run_migration(plan.config_dir, answers)
    except MigrationError as exc:
        st.error(str(exc))
        return
    _store_report(report, _start_daemon_after_migration())
    st.rerun()


def _render_daemon_state(daemon: dict[str, Any]) -> None:
    state = daemon.get("state")
    if state == "started":
        st.success(f"Optimierer-Dienst (`main.py`) gestartet ({daemon.get('detail')}).")
    elif state == "running":
        st.info("Der Optimierer-Dienst (`main.py`) läuft bereits.")
    elif state == "error":
        st.error(
            f"main.py konnte nicht gestartet werden: {daemon.get('detail')} — unter "
            "**Optimierer-Dienst** erneut starten oder den Container neu starten."
        )
    else:
        st.info(
            "Auto-Start ist aus — den Optimierer-Dienst (`main.py`) danach unter "
            "**Optimierer-Dienst** starten. Bis dahin antwortet der EHAL-Port nicht."
        )


def applied_lines(applied: Iterable[str]) -> list[str]:
    lines = []
    for step_id in applied:
        step = STEP_BY_ID.get(str(step_id))
        title = step.title_de if step is not None else step_id
        lines.append(f"{title} (`{step_id}`)")
    return lines


def written_text(names: Iterable[str]) -> str | None:
    listed = ", ".join(f"`{name}`" for name in names)
    return f"Geschriebene Dateien: {listed}" if listed else None


def _render_applied_steps(applied: list) -> None:
    if not applied:
        return
    st.subheader("Durchgeführte Schritte")
    for line in applied_lines(applied):
        st.markdown(f"- {line}")


def _continue_to_app() -> None:
    """„Weiter zur App“: start main.py, leave the report and rerun into the app."""
    from runtime_store.main_daemon import DaemonError

    from ui.flash import flash

    try:
        continue_after_migration()
    except DaemonError as exc:
        # Leave the report anyway: the Optimierer-Dienst page named here is only
        # reachable from the app, so staying would trap the user on this page.
        flash(
            "error",
            f"main.py konnte nicht gestartet werden: {exc} — unter "
            "**Optimierer-Dienst** erneut starten oder den Container neu starten.",
        )
    _clear_report_session()
    st.rerun()


def _render_report_view() -> None:
    payload = _report_from_session()
    if payload is None:
        _clear_report_session()
        st.error("Migrationsbericht fehlt — bitte Seite neu laden.")
        return
    st.title(PAGE_TITLE)
    st.success(DONE)
    backup = payload.get("backup_dir") or ""
    if backup:
        st.markdown(f"**Backup:** `{backup}`")
    _render_applied_steps(payload.get("applied_step_ids") or [])
    written = written_text(payload.get("written_files") or [])
    if written:
        st.caption(written)
    todos = payload.get("manual_todos") or []
    _render_manual_todos(todos, as_checklist=True)

    _render_daemon_state(payload.get("daemon") or {})
    if st.button("Weiter zur App", type="primary", key="cfg_mig_continue"):
        _continue_to_app()


def _render_log_tail() -> None:
    st.subheader("Dienst-Log")
    text, err = read_log_tail()
    if err:
        st.info(err)
    elif not text:
        st.caption(LOG_EMPTY)
    else:
        st.code(text, language="log")


def cli_command(plan: MigrationPlan) -> str:
    return f"python -m scripts.migrate_config --config-dir {plan.config_dir}"


def render(plan: MigrationPlan | None = None) -> None:
    """Guided migration wizard (German); only active in migration mode."""
    if st.session_state.get(_SESSION_PHASE) == "report":
        _render_report_view()
        return

    resolved = plan if plan is not None else plan_for_active_config()
    st.title(PAGE_TITLE)
    _render_hint(resolved)
    _render_blockers(resolved)
    _render_steps(resolved)
    answers = _render_questions(resolved.questions)
    _render_manual_todos(resolved.manual_todos, as_checklist=False)
    _render_migrate_button(resolved, answers)

    with st.expander("CLI / technische Zusammenfassung"):
        st.code(cli_command(resolved), language="bash")
        st.caption("Dry-Run: `--dry-run`.")
        st.text(abort_message_de(resolved))

    _render_log_tail()
