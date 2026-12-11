---
name: quality-gate
description: >-
  Runs the Earnie MINOR release quality / hardening gate (same shape as 2.4.r /
  2.5.r): coverage baseline, dead-code and obsolete-test audit, identify
  redundant / unnecessarily complex / unneeded code without changing
  functionality, KPI refactor including mega-file splits, official-docs
  review, then a SonarCloud snapshot. Use when the user asks for a quality gate,
  quality/release hardening, 2.X.r, coverage/KPI audit before official release,
  or to repeat the 2.4.r / 2.5.r checklist.
---

# Quality / release hardening gate

Canonical shape: **coverage → dead-code / obsolete tests → simplify redundant/complex/unneeded code (no behavior change) → KPI refactor (incl. mega-file splits) → official docs → SonarCloud snapshot**. Do **not** tag, bump `version.py`, or publish; that is [session-abschluss](../session-abschluss/SKILL.md).

Never auto-delete tests, fixtures, or vulture hits — triage with the user.

## When this skill applies

- User asks for a quality gate, “quality / release hardening”, or `MAJOR.MINOR.r`
- Preparing an official MINOR (`X.Y.0`) after community soak
- Repeating the 2.4.r / 2.5.r checklist

Copy and track:

```
Quality gate:
- [ ] 1. Coverage baseline (`test_health_report run --coverage`)
- [ ] 2. Dead-code / obsolete-test audit (vulture, --dead-fixtures, health-report)
- [ ] 3. Identify redundant, unnecessarily complex, or unneeded code without changing functionality
- [ ] 4. KPI refactor — functions + files over hard limits; do not defer mega-file splits
- [ ] 5. Official docs (landing/handbook/charts/specs vs this MINOR; `docs/dev/` excluded)
- [ ] 6. SonarCloud snapshot (new issues vs last .r; record gate status)
- [ ] 7. Record results in the open `X.Y.r` backlog chapter (do not bump version.py)
```

Windows: prefix host Python with `$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1';` ([windows-unicode-console](../windows-unicode-console/SKILL.md)). Run the suite with `-m pytest` or `-m scripts.run_pytest` / `test_health_report run`. PowerShell 5.x: no `&&`. Commands: [`.cursor/rules/test-health.mdc`](../../rules/test-health.mdc).

## 1. Coverage baseline

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m scripts.test_health_report run --coverage
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m scripts.test_health_report report
```

Packages: `optimizer`, `data`, `house_config`, `simulation`, `settings`, `runtime_store`, `ehal` (`pyproject.toml` / `COV_SOURCE_PACKAGES`). Flag any package **< 40%** as a test gap (report only — not a CI fail). Record overall line-rate and per-package rates vs the previous `.r` if present.

## 2. Dead-code / obsolete-test audit

Requires `pip install -e ".[dev]"`.

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m vulture optimizer data house_config simulation settings runtime_store ehal scripts --min-confidence 80
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m scripts.run_pytest --dead-fixtures
```

Triage `health-report.md` flags. **Protected** files in `scripts/test_health_report.py` stay unflagged. Fail-fast tests that mention `LEGACY_TEST_SYMBOLS` (`legacy_id`, `pv_follow_name`, …) are expected — keep unless the user agrees to rewrite. Remove unused imports / dead helpers only after confirming no callers. Do not treat `subtract_consumer_ids` as legacy.

## 3. Identify redundant, unnecessarily complex, or unneeded code without changing functionality

Separate from vulture (unused symbols) and from KPI splits (size). Walk recently touched and high-churn packages (`optimizer/`, `simulation/`, `house_config/`, `integrations/`, `ui/`, `data/`) and list candidates **before** deleting or rewriting.

Look for:

| Kind | Examples |
|------|----------|
| Redundant | Duplicate helpers, parallel wrappers that only forward, copy-paste branches that already share a helper, unused re-exports, dual code paths that always take one branch |
| Unnecessarily complex | Extra abstraction layers with one caller, nested conditionals that flatten, flags that no longer change outcomes, compatibility shims for removed APIs |
| Unneeded | Commented-out blocks, `_backup.py` / `_tmp_*` leftovers, dead feature flags, unused config keys that still branch, tests that only re-assert another test |

Rules:

- **No functional change.** Same public APIs, same MILP/simulation/pricing results, same Streamlit widget keys and persisted JSON shapes.
- Propose a short triage list (file, what, why safe). Apply only items the user accepts, or clearly mechanical ones (unused import, identical duplicate).
- Prefer delete/inline over a new helper if the helper exists only to wrap one call.
- Do not “simplify” by changing defaults, rounding, or fallbacks that alter numbers.
- Re-run the smallest pytest set that covers the touched module after each accepted change (`-m scripts.run_pytest`).

Record what was removed vs deferred in the `X.Y.r` chapter.

## 4. KPI refactor — do not defer mega-file splits

Limits (from project Python structure rules):

| KPI | Target | Hard limit |
|-----|--------|------------|
| Function body LOC (no blanks/comments; docstrings excluded) | ≤ 60 | **80** |
| Core packages (`optimizer/`, `data/`, `runtime_store/`, plus `house_config/`, `settings/`, `simulation/`, `ehal/`, `integrations/`) | ≤ 300 file LOC | **600** |
| UI (`ui/`) | ≤ 400 file LOC | **600** |
| Function cognitive complexity (SonarSource metric, = SonarCloud `python:S3776`) | ≤ 15 | **25** in the gate (transition, below) |

**Function limits (decided 2026-11-23, maintainer):** 60 is the target, 80 the hard limit (was 40 / 60). Linear Streamlit form renders, normalizers and payload builders between 61 and 80 read better in one piece; the real signal for a split is complexity (cognitive complexity, below). Exempt: the MILP constraint blocks `_create_grid_battery_vars` and `_add_slot_power_balance_and_soc` in `optimizer/milp_horizon.py`.

**Complexity = SonarCloud's metric (decided 2026-11-26, maintainer):** one complexity KPI, cognitive complexity ≤ 15, the same rule and threshold SonarCloud reports as `python:S3776` (built-in profile, threshold not configurable). It replaces the former "cyclomatic ≤ 10, nesting ≤ 3": nesting is part of the metric (each nesting level adds to the score). Measure locally with `complexipy` (dev extra; matched SonarCloud on 250 of 252 functions, the rest +1):

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m scripts.check_cognitive_complexity            # all over 15
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; .venv\Scripts\python.exe -m scripts.check_cognitive_complexity --max 20   # gate
```

- **Scope** comes from `sonar-project.properties`, so the check and Sonar cannot drift: `scripts/`, `studies/`, `tools/` are exempt (`cc*` multicriteria entries), tests and the other `sonar.exclusions` are skipped. `data/` and `runtime_store/` are measured locally although Sonar does not analyse them. Change the scope only in `sonar-project.properties`.
- **New or changed functions:** ≤ 15, no exceptions (SonarCloud flags them on the PR as new code).
- **Existing functions (transition):** functions **over the gate value (20)** are in-gate work like the LOC limits; 16–20 are split when the function is touched for other work (backlog item **SonarCloud code smells — the daemon cycle and the gate value**). Gate value 30 until 2026-12-10, 25 since (maintainer decision 2026-12-10: 31 functions at 26–30 then); next steps 20, then 15. Since 2026-12-11 (maintainer) the steps follow the waves in [`docs/dev/complexity-gate-15.md`](../../../docs/dev/complexity-gate-15.md), run as chores between the gates: each function is split once straight to ≤ 15, and the gate value drops at the end of a wave, not only in a quality gate. Waves 1 and 2 done 2026-12-11: gate value 20, nothing over 20; wave 3 (everything over 15) is next, then the gate value is 15.
- **Ratchet** (since 2026-12-11): `scripts/cognitive_complexity_baseline.json` lists the functions still over 15; `tests/test_cognitive_complexity_ratchet.py` (normal suite) fails on a new or grown function over 15 and on a stale entry. After a split run `python -m scripts.check_cognitive_complexity --update-baseline` (only shrinks; `--allow-moves` for a function moved to another file); `--ratchet` runs the check by hand. Never raise an entry.
- No suppression comments: a false positive is marked in SonarCloud.

**Do not defer mega-file splits.** Files over the hard limit, and functions **> 80** LOC in those packages, are in-gate work. Do not copy 2.4.r’s “deferred mega-file splits” (`optimizer/simulation.py`, `simulation/engine.py`, `integrations/loxone_*.py`, `house_config/planning_flex_bridge.py`, or later equivalents).

How to split:

1. Measure (count code LOC, not blank/comment-only lines). List every file over 600 and every function > 80 in core/UI, and every function over the gate value (`scripts.check_cognitive_complexity --max 20`).
2. Split in bounded steps: **≤ 3 files per step**, public import facades unchanged where callers rely on them (same pattern as `config.py` → `settings/config_loaders.py`).
3. Ask only about **order / API surface** if a split would change call sites across many packages — not whether to skip the split.
4. Re-run pytest (`-m scripts.run_pytest`) for the touched packages after each step.

Keep cognitive complexity ≤ 15; extract named helpers instead of growing existing bodies.

## 5. Official docs

**Temporary checklist.** At the start of this step create `docs/dev/doc-review-checklist.md` (copy of the scope below, one row per document with `Check` / `Style` columns) and walk it for this MINOR. When the release is created, move it to `docs/dev/done/doc-review-checklist-<version>.md`; the next gate starts a fresh one. Do not keep a standing checklist.

**In scope** (derive the checklist rows from these folders; a document leaves the scope only by moving to `docs/dev/`):
- User docs, **German** (`german-user-docs.mdc`, editor `docs-editor-de`): `README.md`, `docs/README.md`, `docs/user-manual/`, `docs/einrichtung/`, `docs/konfiguration/`, `docs/ui/`, `docs/referenz/`; fix the landing pages, handbook, charts, issue templates and anything that still describes the **previous** planning granularity or removed features.
- English technical docs (editor `docs-editor-en`): `DEVELOPER.md`, `docs/referenz/ehal.md`, `docs/ui/ehal-com.md`.
- German developer operations (editor `docs-editor-de`): `docs/entwicklung/`.

**Excluded:** `docs/dev/` (development and design docs, working notes, drafts, research; English), `docs/workflow/` (process docs: release, branching, regression, migration, …; English) including all subfolders, and `docs/dev/done/` (finished epics, historical plans, old checklists) are **not** reviewed or updated in this gate. Only move a document out of `docs/dev/` into a user-doc folder when it becomes a maintained reference — from then on it is in scope.

New findings that are not fixed in this pass go under `## Document Review Findings` in `backlog/Backlog-Bugfixes.md` (skill [doc-review-findings](../doc-review-findings/SKILL.md)). If headings/nav change, [streamlit-doc-links](../streamlit-doc-links/SKILL.md).

## 6. SonarCloud snapshot

CI already scans `main`/PRs ([`.github/workflows/sonarcloud.yml`](../../../.github/workflows/sonarcloud.yml)). **Do not** re-run Sonar or `pytest --cov` locally for this step. Open the SonarCloud project (`JochenTCC_Earnie`) on the `main` commit this `.r` is based on.

Record in the `X.Y.r` chapter:

| Record | Rule |
|--------|------|
| Sonar Quality Gate | Passed / Failed — **informational** (not a required GitHub check; not a merge blocker) |
| New issues since last `.r` | Bugs, vulnerabilities, and security hotspots only — **new**, not the whole historical backlog |
| Code smells | Triage like vulture: list candidates; fix only what the user accepts |
| Coverage | Note dashboard % vs health-report; **do not** chase alignment as in-gate work |

**Fail the `.r` chapter** only if there are **new bugs or vulnerabilities** on `main` that are not deferred with an explicit item in `backlog/Backlog-Bugfixes.md`. Smells and old debt stay triage.

Do not enable SonarCloud’s Quality Gate as a required GitHub status check in this skill.

## 7. Backlog — no version bump

Tick the open `X.Y.r` items in `backlog/Backlog.md` with measured numbers (pytest count, coverage, vulture/dead-fixtures, simplification removals vs deferred, which files were split, Sonar gate status + new-issue counts). Leave live-verification bugs in `Backlog-Bugfixes.md`. **Never** change `version.py` in this skill.

## Do not

- Defer mega-file splits to a later letter or `2.+1`
- Auto-delete tests/fixtures from the health report
- Change behavior while simplifying (defaults, numerics, APIs, persisted keys)
- Tag / GHCR / `:latest` (session-abschluss)
- Treat “never failed” tests as ineffective
- Re-run Sonar locally or treat Sonar coverage as a second coverage baseline
- Make the Sonar Quality Gate a required GitHub check from this skill
