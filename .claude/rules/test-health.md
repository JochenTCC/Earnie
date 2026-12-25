---
description: Test effectiveness workflow — JUnit history, health report, mutation testing
paths:
  - "tests/**/*.py"
  - "scripts/test_health_report.py"
  - "mutmut.ini"
  - ".githooks/pre-commit"
  - "pyproject.toml"
---

# Test Health Workflow

Identify **potentially ineffective tests** (never fail but weak coverage / heavy mocks / legacy symbols). **Never auto-delete** from the report — manual review only.

## Automatic (every code commit)

Pre-commit (`.githooks/pre-commit`) runs `python -m scripts.run_pytest tests -q` (native pytest; defaults to `-n auto` when pytest-xdist is installed; waits in the machine-wide test queue, see `docs/workflow/parallel-sessions.md`). JUnit → `.pytest_cache/test-metrics/junit-last.xml`, then:

```powershell
.venv\Scripts\python.exe -m scripts.test_health_report ingest
```

History lives in `.pytest_cache/test-metrics/` (gitignored): `stats.json`, `junit-history/`.

## Review queue (after ≥5 recorded runs)

```powershell
.venv\Scripts\python.exe -m scripts.test_health_report report
```

Output: `.pytest_cache/test-metrics/health-report.md`

Triage flags: never failed, not **protected**, plus heuristics (mock-heavy, low related coverage, legacy symbols, always skipped).

**Protected** (never auto-flagged): `test_prod_dump_regression.py`, `test_historical_24h_consistency.py`, `test_deviation_scenario_catalog.py`, `test_deviation_eval.py`, `test_loxone_integration.py` (live Miniserver; skipped without credentials).

## Weekly / before release

```powershell
.venv\Scripts\python.exe -m scripts.test_health_report run --coverage
.venv\Scripts\python.exe -m scripts.test_health_report report
```

Coverage scope: `optimizer`, `data`, `house_config`, `simulation`, `settings`, `runtime_store`, `ehal` (see `pyproject.toml`).

## Dead code / orphaned fixtures (supplement)

Requires `pip install -e ".[dev]"` (`vulture`, `pytest-deadfixtures`). Manual review only — never auto-delete.

```powershell
.venv\Scripts\python.exe -m vulture optimizer data house_config simulation settings runtime_store ehal scripts --min-confidence 80
.venv\Scripts\python.exe -m scripts.run_pytest --dead-fixtures
```

`LEGACY_TEST_SYMBOLS` in `scripts/test_health_report.py` targets migration / pre-1.26 leftovers and 2.4-removed dual-key / soft-compat patterns (`legacy_id`, `pv_follow_name`, `BRIDGE_DEFAULTS`, `sunrise_full_horizon_trial`). Fail-fast reject tests that mention those symbols are expected — triage manually. Do not treat `subtract_consumer_ids` as legacy.

## Mutation testing (optional, weekly)

Requires Linux/WSL or Docker (mutmut has no native Windows support). Pin is mutmut 2.x (`pyproject.toml` `[mutation]`) so [`mutmut.ini`](mutmut.ini) is honored. Runner is `python -m scripts.mutmut_pytest_runner` (maps pytest collection errors to exit 1 so behavioral mutants are not false-survived).

```powershell
pip install -e ".[mutation]"
mutmut run
mutmut results
mutmut html
```

Scoped modules: `mutmut.ini` (`data/cons_data_house_profile.py`, `house_config/planning_flex_bridge.py`, `settings/flexible_consumers.py`, `settings/legacy_config_gates.py`).

Pytest on Windows: always `.venv\Scripts\python.exe -m scripts.run_pytest`, never plain `-m pytest` (test queue, `docs/workflow/parallel-sessions.md`).

## Agent guidance

- **“Never failed” ≠ ineffective** — stable regression tests are expected to stay green.
- Strengthen or reclassify flagged tests; do not bulk-delete without user review.
- When adding tests for core logic touched in migration cleanup (Backlog **2.+1**), prefer paths covered by `mutmut.ini` or extend that scope deliberately.
- Extend `PROTECTED_TEST_FILES` / `LEGACY_TEST_SYMBOLS` in `scripts/test_health_report.py` when new high-value or legacy-audit patterns emerge.
