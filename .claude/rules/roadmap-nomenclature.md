---
description: Backlog version letters, epic / phase / step names, commit syntax
---

# Roadmap & Versioning Nomenclature

## 1. Backlog Versioning (`backlog/Backlog.md`)

* **Cycle Logic:** Development steps proceed alphabetically up to Release `.0` (e.g., `1.24.a` → `1.24.b` → Release `1.24.0` → Next Minor `1.25.0`).

* **Placeholders:** Future minors that are not yet numbered are designated as `N.+1` (e.g., `2.+1`). `N.+1` chapters and later majors live only in the private future backlog (`../Earnie-Projekt/Entwicklungsplan/Backlog-Zukunft.md`, `backlog.md` §8); the public `backlog/Backlog.md` holds numbered versions only.

* **`version.py` vs. Backlog:** `version.py` holds SemVer (`X.Y.Z` or pre-release `X.Y.Z-alpha.N` / `-rc.N`) — not backlog letters (`.a`, `.b`). Changes to `version.py` **always** require explicit user approval (no automatic increment).

* **Granularity:** Backlog letter (`1.24.a`) = Entire chapter/feature block. Incremental steps within this process utilize the Step level (`P3a`).

## 2. The 3 Hierarchy Levels

1. **Epic:** Short name or full text (e.g., `UI S-2`).

2. **Phase:** `<Epic> P<Number>` (e.g., `S-2 P3`, `Cockpit P1`).

3. **Step:** `<Epic> P<Number><Letter>` (e.g., `S-2 P3a`) $\rightarrow$ Only permitted within open phases.

## 3. Strict Communication Rules

* **Precision:** Always use exact identifiers in dialogue/chat (e.g., *"Continue with 1.24.b"* or *"S-2 P3a"*).

* **Forbidden:** No isolated phase specifications (*"Phase 3"* without an epic), no fabricated clusters (*"Package A"*), and no vague placeholders (*"1.+1"*).

**Backlog Logic:** Subsequent tasks (follow-ups) are separate items, not new phases.

## 4. Validated Epics & Phases

Registry: internal doc `backlog`, file `Epics.md` (all names); `backlog/Epics.md` lists the ones used in public files, with neutral phase names. Look a name up before using it; a new epic or phase is added in the same change.

## 5. Commit & Chat Syntax

Format: `<Scope>: <Version> <Phase/Step> <Description>` or directly via Epic-Scope:

```text
houseconfig: 1.24.a P5 UI House Configurator and Scenario Editor
refactor: 1.24.b Epic 1 milp.py LOC Split
houseconfig: 1.24.0 P2 UI New/Remove Electric Car Profile
runtime: 1.25.0 P1 Data Model Live Entities
ui(s2): P3a Chart 2 Actual/Forecast Separated

```
