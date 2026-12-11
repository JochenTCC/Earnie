"""The scenario Earnie runs live is called „Ist-Szenario“, in the Explorer „Referenz-Szenario“.

No user-visible text and no German user doc says „Live-Szenario“ any more (decided
2026-11-03, design docs/dev/heating-system-variants.md § Decision). Code identifiers
(``live_scenario_id``) keep their names.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_OLD = "Live-" + "Szenario"
# History and plans keep the old name: backlog, design docs, studies, release notes, run logs.
_EXEMPT_PREFIXES = ("backlog/", "docs/dev/", "studies/", ".github/", "backtesting_logs/")


def _tracked_files_with_old_name() -> list[str]:
    result = subprocess.run(
        ["git", "grep", "-l", _OLD],
        cwd=_REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed: {result.stderr}")
    return [
        path
        for path in result.stdout.split()
        if not path.startswith(_EXEMPT_PREFIXES)
        and "release-notes" not in path
        and "release_notes" not in path
    ]


def test_old_name_is_gone_from_code_and_user_docs():
    assert _tracked_files_with_old_name() == []


def test_scenario_editor_names_both_roles():
    from ui.pages import scenario_editor_sections

    source = Path(scenario_editor_sections.__file__).read_text(encoding="utf-8")
    assert "Dies ist das Ist-Szenario (im Szenario-Explorer das Referenz-Szenario)." in source


def test_explorer_calls_it_referenz_szenario():
    import ui.backtesting  # noqa: F401  (ui.backtesting_run imports only through it)
    from ui import backtesting_run

    text = backtesting_run._REFERENCE_BOX_HELP[backtesting_run.REF_HISTORICAL]
    assert text.startswith("Referenz-Szenario ohne PV und ohne Speicher")
