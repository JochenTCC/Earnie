---
description: Structural pack JSON changes must go through the migration registry — no silent bootstrap/load migration
paths:
  - "runtime_store/migration/**/*.py"
  - "scripts/migrate_*.py"
  - "scripts/migration_release_notes.py"
  - "runtime_store/bootstrap.py"
  - "settings/json_io.py"
  - "ui/pages/page_config_migration.py"
  - "tests/test_migration*.py"
  - "tests/fixtures/migration/**"
---

# Config migration — registry only

Persisted config pack JSON must not be reshaped silently. Spec: [`docs/workflow/config-migration.md`](../../docs/workflow/config-migration.md). Design history: [`docs/dev/done/Config-Migration-Draft.md`](../../docs/dev/done/Config-Migration-Draft.md).

## Tracks

| Track | Key | Files | Owner |
|---|---|---|---|
| Earnie data model | `earnie_data_model` (int, 6) | `config`, `components`, `house_profiles`, `backtesting_scenarios`, `deviation_rules` | Earnie registry |
| Tariff format | `tariff_format` (int, 1, since 2.8) | `tariffs`, `user_tariffs`, `grid_fees`, `user_grid_fees` (`TARIFF_TRACK_FILES`) | Earnie-TarEd (`tared.api.migrate`); Earnie wraps it in `tf1.tariff_format` |

Tariff-track files never carry `earnie_data_model`. Untagged ones are migrated by `tf1.tariff_format` (registered last); loaders require `tariff_format` (`ensure_tariff_format`).

## Do

- Any structural change of a persisted pack JSON → bump **its track** version + register a `MigrationStep` in `runtime_store/migration/` + fixture under `tests/fixtures/migration/` + release-notes **Migration** section + German user docs.
- Ambiguity → `Question` or blocker with German text — never a silent default (`no-implicit-fallbacks.md`).
- Point operators at the wizard and `python -m scripts.migrate_config`.
- For release notes: `python -m scripts.migration_release_notes --since <tag>`.

## Do not

```text
❌ Silent stamp/migrate of live pack files in bootstrap or on load
❌ New standalone migrate_*_once scripts for structural changes
❌ Guess untagged files as data model 1 / stamp them to current
❌ Dual-read old + new shapes "just so it keeps working"
❌ Stamp earnie_data_model onto tariff-track files (tariffs, user_tariffs, grid_fees, user_grid_fees)
❌ Reshape tariff-track files in Earnie code — the step only calls tared.api
✅ MigrationStep.detect / apply (pure, in-memory docs)
✅ Planner blocker or Question when ambiguous
✅ Release-notes ## Migration + betrieb.md Update und Migration
```

- Tariff-track format changes: change the Earnie-TarEd spec/library first; Earnie only wraps the step.
- Exception, a correction of data in a site's catalog copy without a format change (`tf1.grid_area_levies`): an Earnie step with frozen values, `attended_only=True` when it changes what the pack computes, because recorder replay and pack import must not change it.
- A change of a file that the other side parses strictly (`netznutzung` in `house_profiles.json`, `grid_fees.json`) needs a matching release on both sides.

## Checklist (new or changed pack shape)

1. Which track owns the file (`earnie_data_model` vs `tariff_format`)?
2. Is there a registered `MigrationStep` with detect/apply, questions/blockers, and a fixture?
3. Does the release checklist / notes get a **Migration** section (helper `--since` previous tag)?
4. Are German user docs (`docs/einrichtung/betrieb.md` → Update und Migration) updated?
5. Loaders fail loud and point to the wizard/CLI — no silent bootstrap path?
