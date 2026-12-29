# CLAUDE.md — Earnie (Energy-Optimizer)

Project rules live in `.claude/rules/*.md` and `.claude/skills/*/SKILL.md`. Rules with `paths:` load when a matching file is read, the others with any file of this repo; before acting in an area without having read a file there, open its rule yourself. This file only lists the essentials and points there.

## Tests

- Always run pytest through the wrapper, never plain `python -m pytest`:

  ```powershell
  $env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
  .venv\Scripts\python.exe -m scripts.run_pytest tests -q --tb=short
  ```

  The wrapper adds `-n auto` (pytest-xdist) unless `-n` is given — full suite ≈ 2.5 min in parallel vs. > 10 min sequential. Use it for small subsets too (`... -m scripts.run_pytest tests/test_ha_adapter.py -q`). Sequential (`-n 0`) only for debugging, `--dead-fixtures`, mutmut.
- **Machine-wide test queue:** `run_pytest` (directory targets / full suite) and `run_regression` wait for other sessions' runs (`scripts/suite_queue.py`, status: `python -m scripts.suite_queue status`). ≤ 3 explicit files / node ids run in the fast lane without queueing. Start the full suite with Bash `run_in_background: true` (queue wait + run can exceed the 10 min foreground limit); never bypass the queue (`--no-queue`, `EARNIE_TEST_QUEUE=off`).
- UTF-8 env is required on Windows (cp1252 console crashes on `→`, umlauts), as in the command above. New CLI scripts call `_configure_console_utf8()` at the start of `main()` (pattern: `scripts/replay_debug_dump.py`); never replace Unicode in UI texts or docs to avoid a console error.
- Test health / quality gate: `.claude/rules/test-health.md`, `.claude/skills/quality-gate/`.
- Backtesting / SE runs: always `--workers N` with the largest useful N (`.claude/rules/backtesting-max-workers.md`).
- Red golden-master regression case (`scripts.run_regression`, pre-push hook): triage with `.claude/skills/regression-triage/SKILL.md` (report verdict → `--compare-at <baseline-sha>` → bisect → bug / intended / test data) before any `--update-golden`.

## Parallel sessions

One checkout per line, no worktrees: parallel sessions share it and never switch branches there. Child sessions edit only their named files, run targeted tests only and do not commit; the parent runs one joint full suite + regression at the end. Workflow `docs/workflow/parallel-sessions.md`, skill `parallel-sessions` (earnie-workspace).

## Shell

Windows PowerShell 5.x: no `&&` / `||`. In the Bash tool (Git Bash) POSIX syntax is fine.

**Always exclude `studies/` from searches** (> 100 GB of local data; a recursive `grep` over it blocks the disk for minutes): `git grep -nE "<pattern>" -- ':!studies'` (add `--untracked` for new files), or `grep -r` with `--exclude-dir=studies --exclude-dir=.venv`. The same applies to `find` and searches from the ecosystem root. Search inside `studies/` only when the task is about it, and then only in the subfolder needed.

## Versioning, backlog, branching

- **Never change `version.py` without explicit user approval** — propose and ask (`versioning.md`).
- Backlog IDs and hierarchy: `roadmap-nomenclature.md`, `backlog.md`. Backlog files are **English**; done items go to `backlog/Backlog-Erledigt.md` (newest on top, dated heading).
- Before committing `Backlog-Bugfixes.md` / `Backlog-Erledigt.md`: scrub real user/customer names with stable aliases (`backlog-anonymize-users.md`; local map `.claude/user-aliases.local.md`, never committed).
- **Release notes:** skill `release-notes` — AI writes **drafts only** (`.github/release-notes/drafts/`), the maintainer reviews before they become `v<version>.md`; none for `-dev` versions.
- Branching / hotfix / tagging: `branching-hotfix-playbook.md` — `main` + `release/x.y` (side: `release/<product>/x.y`); warn before `develop`/`alpha`, tagging from the wrong line, or tag rewrites.

## Chat language

Reply in **German** in Claude Code chat (the user switches language spontaneously when needed — follow that). Commit messages, backlog and `docs/workflow/` stay English as in the rules below.

## Docs language

- User docs (`docs/README.md`, `docs/user-manual/`, `docs/einrichtung/`, `docs/konfiguration/`, `docs/ui/`) are **German**; update them in the same change when behaviour changes (`german-user-docs.md`).
- `docs/workflow/`, `docs/referenz/` (all pages), lab guides in `docs/entwicklung/`, `docs/ui/ehal-com.md` and backlog: **English**.
- **User docs and method docs are separate** (`docs-separation.md`): this repository says what users, contributors and connected systems need. Designs, plans and the reasons behind code live in the internal docs (skill `docs-separation`); references read `internal doc <name>`.

## Code changes

- **No explanations in code:** no comments or docstrings on how or why a method works; record that in the internal doc in the same change (`docs-separation.md`).
- **No silent fallbacks/workarounds** on changed paths without asking — fail loud or propose and wait (`no-implicit-fallbacks.md`). Same bar for defaults that obscure calculation results.

## Area notes

- **Streamlit UI state:** `.claude/rules/streamlit-ui-state.md`, skill `streamlit-apptest`.
- **HouseSim** (`house_sim/`, internal doc `house-sim`): after changing `house_sim/core/` or `house_sim/fixtures/`, run `python -m scripts.sync_house_sim_integration` (UTF-8 env) — the S4 integration copy is generated and checked by `tests/test_house_sim_s4_packaging.py`.
- **HA mapping:** units via `integrations/ha_units.py` (only physically compatible bindings, factor from `unit_of_measurement` at runtime); function completeness via `ehal/functions.py` (a function is unavailable until all its fields are mapped).
- **EHAL unit conversion:** no hardcoded `*1000` / sign flips in adapters — Loxone via role `loxone` blocks + `ehal/field_registry.py`; HA via `ha_units` only (`.claude/rules/ehal-unit-conversion.md`).
- **Config migration:** structural pack JSON changes go through `runtime_store/migration/` (wizard `ui/pages/page_config_migration.py`, CLI `python -m scripts.migrate_config`); rule `.claude/rules/config-migration.md`, internal doc `config-migration`; release notes helper `python -m scripts.migration_release_notes --since <tag>`.
