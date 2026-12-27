---
description: Backlog lifecycle — features, bugfixes (incl. Verifications Pending), Document Review Findings, and Erledigt archive format
paths:
  - "backlog/**"
---

# Backlog Management & Bugfix Lifecycle

## 1. File Structure & Responsibilities

* **`backlog/Backlog.md`:** Open features of the **numbered versions in progress** (today 2.8.1 and 2.9), sorted by version. Repeated `### Version …` headings are intentional – move blocks, do not merge them. This repo is public: see §8 for what may go here.

* **Future backlog (private, outside this repo):** research items, ideas and every epic or item not yet assigned to a numbered version (`2.+1`, `3.0`, …) live in the private file `../Earnie-Projekt/Entwicklungsplan/Backlog-Zukunft.md` (same format and IDs; drafts in `Backlog-Zukunft/` next to it). Cut made with Release 2.8 (2026-12-03).

* **`backlog/Epics.md`:** Registry of the epic and phase names that appear in public files (`roadmap-nomenclature.md` §4); the full registry is the internal doc `backlog`, file `Epics.md`.

* **`ROADMAP.md`** (repo root, German): the public outline of the future themes, no dates, no IDs, no business details. Update it when a theme starts, ends or changes.

* **`backlog/Backlog-Bugfixes.md`:** Open bugs, deviations, and regressions (`xfail`). Contains the dedicated chapters `## Bugfix Verifications Pending` and `## Document Review Findings`.

* **`backlog/Backlog-Erledigt.md`:** Archive of completed features, bugfixes, and document-review findings since the last official release, in short form (§9). After an official release the older sections are deleted here; the internal archive keeps all of them.

## 2. Archiving & Maintenance Rules

* **No Strikethrough:** Completed items are not formatted with `~~…~~`, but are completely deleted from the open files and moved to the archive.

* **Partially Completed:** For incomplete epics, only the remaining open phases/items remain in the source file.


**backlog/Backlog-Erledigt.md:** * **References:** Operational reference tables (e.g., log files under `runtime/`) belong in user docs — see `docs/einrichtung/betrieb.md` § Log- und Historiendateien, not in `backlog/Backlog.md`.

* **Archive Format (`backlog/Backlog-Erledigt.md`):**

* Structure: `### <Topic Bugfix or Document Review …> (YYYY-MM-DD)` (Date according to Europe/Vienna).

* Checkboxes: Entries must be formatted as `- [x] …`.

## 3. Bugfix 3-Step Workflow

Bugfixes go through three strict phases in `backlog/Backlog-Bugfixes.md`:

1. **Open:** The bug is known but unresolved $\rightarrow$ It is in the relevant chapter (e.g., `## Bug SwimSpa`).

2. **Verifications Pending:** The fix is ​​implemented and committed $\rightarrow$ Move the entry from the topic to the chapter `## Bugfix Verifications Pending` (**do not archive yet!**). If verification fails, return to the topic or create a new follow-up item.

3. **Done:** Only after successful live/production acceptance, remove from *Pending* and permanently move to `backlog/Backlog-Erledigt.md`.

## 3b. Document Review Findings (2-Step)

Chapter: `## Document Review Findings` in `backlog/Backlog-Bugfixes.md` (keep the heading even if empty).

Doc/review corrections only (user docs, renames, merges, TOC, abbreviations) — **not** prod code bugs.

1. **Open:** Finding listed under that chapter $\rightarrow$ the agent corrects the docs (see skill `doc-review-findings`).
2. **Done:** After the correction is applied, **remove** the item from `Backlog-Bugfixes.md` and archive in `backlog/Backlog-Erledigt.md` as `### Document Review … (YYYY-MM-DD)` with `- [x]`.

**Do not** route these through `## Bugfix Verifications Pending`.

## 4. Anonymize User Names (before commit)

Before committing `backlog/Backlog-Bugfixes.md` or `backlog/Backlog-Erledigt.md`, scrub personal/customer names using stable aliases (`UserA`, …). See `.claude/rules/backlog-anonymize-users.md` and local map `.claude/user-aliases.local.md` (gitignored).

## 5. Hints / Remarks (not todos)

* Orientation notes, scope reminders, and cross-epic pointers are **hints**, not work items.
* Format: `- **Note:** …` (or `- **Hint:** …`) — **never** `- [ ]` / `- [x]`.
* Checkboxes (`- [ ]` / `- [x]`) are only for actionable tasks that can be completed and archived.

## 6. Versioning & Release

* **Rule:** Changes to `version.py` must **never be made without explicit user approval**.

* During an ongoing MINOR cycle (letter steps/release chapters), **no automatic bump** occurs – instead, generate a proposal and request approval.

## 7. Audience marker (release notes)

Spec: `docs/workflow/release-notes-workflow.md` §8. Every top-level checkbox entry in `backlog/Backlog.md` and `backlog/Backlog-Erledigt.md` carries exactly one marker behind its bold title:

* `` `[feat]` `` real, productively usable feature -> release notes + user docs
* `` `[fix]` `` user-visible bug fix whose title does not start with "Bugfix —" (review findings, bug groups) -> release notes "Verbesserungen & Korrekturen"
* `` `[qual]` `` no user feature, but improves quality/stability (regression suite, cycle recorder, ...) -> one short line in release notes
* `` `[dev]` `` internal test / analysis / development (Shadow Mode, HouseSim, spikes, ...) -> **never** in release notes or user docs

Example: ``- [x] **Shadow R4 — Feed gaps** `[dev]`: …``. Sub-bullets inherit.

* **Missing marker:** when creating or archiving an entry without a marker, **ask the user** which one applies (propose one) and write the entry only after the answer.
* **Bugfixes** (`Backlog-Bugfixes.md`, "Bugfix —" entries) need no marker — they count as fixes. Other fix entries take `[fix]`. Add `[dev]` only to hide an internal-only bug.
* Hints (`- **Note:**`) are not entries and need no marker.

## 8. Public and private backlog

* **New idea, research item or epic without a numbered version** → the private future backlog (`../Earnie-Projekt/Entwicklungsplan/Backlog-Zukunft.md`), never `backlog/Backlog.md`. Design drafts for such items are written there too (`Backlog-Zukunft/`); they stay private when the epic is planned into a version (`docs-separation.md`); the public entry names them as `internal doc <name>`.
* **Planning a version:** its items move from the private file into `backlog/Backlog.md` under `### Version X.Y`, IDs unchanged. Before they go public, remove references to private content: paths or links into private repos, customer data, business decisions (pricing, tiers, partners, funding, trademarks). Tracker rows of moved items switch `backlog` from `Earnie-Projekt:<id>` to `Earnie:<id>` (skill `tracker-sync`).
* **Moving items out** (a version is cut down, an item is postponed past the numbered versions): back to the private file, same rule the other way round.
* **No pointers into the private file** from public files: name a moved item at most by its title (e.g. "moved to Version 2.+1"), never by path or link.
* Bugfixes (`Backlog-Bugfixes.md`) and the archive (`Backlog-Erledigt.md`) stay public; a bug that reveals a future plan is written without that plan.

## 9. Short public entry, full text internal

Decided 2026-12-26 (maintainer, `docs-separation.md`). Every item exists twice under **the same title and marker**:

| | Public `backlog/*.md` | Internal doc `backlog` (same file names; place: skill `docs-separation`) |
|---|---|---|
| **Open item** | title, marker, one or two sentences on the effect for users, observable **Done when**, **Tracker** line, sub-item titles | design, decisions with reasons, measurements, findings, module names |
| **Bug** | symptom, status, **Live check** / **Acceptance** that a user could do | cause, fix, tests, how it was found |
| **Archive** | title, date, marker, one sentence on the effect | everything else |

* **Never public:** algorithms, model or tuning values, module / function / test names, measurements of a plant, and the topics the skill `docs-separation` lists as internal.
* Write the internal entry first, then the short public one, both in the same change. Moving an item (pending, done) moves it in both.
* The test path of a bugfix goes into the internal entry and the commit, not into the public entry.
