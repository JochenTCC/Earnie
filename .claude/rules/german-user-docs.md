---
description: User-facing documentation stays in German — scope, language, sync with code
paths:
  - "docs/**"
  - "ui/**"
---

# User Documentation — German

End-user documentation is **German**. Do not translate it to English unless the user explicitly requests that.

## Scope (user docs)

| Path | Purpose |
|------|---------|
| `docs/README.md` | Anwender-Einstieg, Inhaltsverzeichnis |
| `docs/user-manual/` | Benutzer-Handbuch (narrative operator journey) |
| `docs/einrichtung/` | Einrichtung, Betrieb, Container, Dev-Stacks |
| `docs/konfiguration/` | `config.json`, Sidecars, Szenarien |
| `docs/ui/` | Streamlit-Oberfläche, Charts, Betrieb |
| `docs/referenz/` | Reference tables (Loxone signals, abbreviations, tariff sources, OeMAG) — **English**, see exceptions |

**Not user docs:** `docs/workflow/` (Entwickler-Abläufe, English), `docs/entwicklung/` (Entwickler-Betrieb, z. B. Shadow-Modus), `docs/dev/` (working notes, drafts; `docs/dev/done/` = finished/historical — excluded from doc reviews and the quality gate), `Backlog*.md`. Root `README.md` is the public landing (German prose OK; keep in sync with user docs when facts change).

**New developer and design documents** (specs, plans, research, lab setups) go to `docs/dev/` and are written in **English**. Finished ones move to `docs/dev/done/`.

## When editing or adding user docs

- Write and maintain content **in German** (headings, prose, tables).
- Keep code identifiers, env vars, JSON keys, file paths, and CLI commands **verbatim** (often English).
- When a feature or config changes, **update the matching user doc** in the same change set when possible.
- Cross-link related pages; keep `docs/README.md` TOC in sync with new pages under the scope above.

## Language exceptions

- Brief English fragments (UI labels, proper nouns, API names) inside German docs are fine.
- Do **not** silently anglicize whole sections or migrate user docs to English.
- **`docs/referenz/`** — all reference pages are **English** (decided 2026-11-25, maintainer). `docs/referenz/ehal.md` is the English developer contract (EHAL), not a user doc. Links from German user docs into `docs/referenz/` are marked "(auf Englisch)".
- **`docs/ui/ehal-com.md`** — intentionally **English** (operator deep-dive / field tables). Do not translate to German unless the user asks.
- **HouseSim** (`docs/dev/house-sim.md`, `house_sim/`) — internal lab/dev only. Do not add to the German Anwender-TOC under Einrichtung; keep under Entwickler-Specs.

## Internal (`[dev]`) features

Features marked `[dev]` in the backlog (Shadow Mode, HouseSim, test/analysis tooling) must **not** be described in user docs. Put such content under `docs/dev/` (English: lab setups, HouseSim, Shadow Mode, design docs, drafts), `docs/workflow/` (English, maintained process docs) or, for developer operations, `docs/entwicklung/` (German). `[qual]` items may get at most a short note. `tests/test_user_docs_audience.py` checks `dev_terms` from `.github/release-notes/audience.toml`; its `docs_allowlist` is a shrinking baseline — never add to it.

## No internal backlog version IDs

Do not write internal backlog chapter IDs (`2.7.n`, `2.6.a`, `2.+1`, epic phases like `P5` / `Q8`) in user docs — they confuse readers; describe the behaviour instead. `tests/test_user_docs_audience.py` blocks new occurrences; existing ones are a shrinking per-file baseline (`backlog_id_baseline` in `.github/release-notes/audience.toml`) — remove IDs when you touch a doc and lower the baseline.

## Current state only (decided 2026-11-25, maintainer)

User docs describe how Earnie works **now**. No history and no diff to an old state: no "früher …", "nicht mehr", "entfällt", "wie bisher", "weiterhin", "ab Version 2.x" / "seit Datenmodell n", "nach dem Fix", "Warum X kleiner ist als früher". That belongs in the release notes. Likewise no announcements of future versions ("folgt in einer späteren Version", "bis dahin …", "zukünftig …"); plans belong in the backlog. A plain "noch nicht" for a missing feature is fine.

Exceptions: the migration chapter in `docs/einrichtung/betrieb.md` (it describes old → new by nature), and hints a user with an old configuration still needs, phrased as a current condition ("Hat eine ältere `grid_fees.json` noch kein Feld `regions`, …").

Links from user docs into `docs/dev/` or `docs/dev/done/` stay but are marked, e.g. "(Entwickler-Doku)", "(Entwickler-Doku auf Englisch)" or "(Lab-Anleitung)".
