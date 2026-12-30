---
description: Increments and sprints, epic / phase / step names, commit syntax
---

# Roadmap & Versioning Nomenclature

## 1. Increments, Sprints and Versions

* **Increment:** eight weeks, four sprints of two weeks, named by year and index: `2027/1`, `2027/2`, … **Sprint:** `2027/1 S1` … `S4`; `backlog/Sprint.md` holds the running one. An increment ends with a release: `2027/1` → Release 2.9, from `2027/2` on the version carries the name (`2027.2.0`, `versioning.md`).

* **Old version chapters:** letters (`1.24.a`) and placeholders (`2.+1`) are no longer given to new items; they stay in the archive and in older texts. Everything not in the running sprint is in the private future backlog (`backlog.md` §8).

* **`version.py` vs. Backlog:** `version.py` holds the version only (`X.Y.Z` or a pre-release), never a sprint. Changes to `version.py` **always** require explicit user approval (no automatic increment).

* **Granularity:** an item or a phase fits into one sprint; a larger one is split into phases. Incremental steps utilize the Step level (`P3a`).

## 2. The 3 Hierarchy Levels

1. **Epic:** Short name or full text (e.g., `UI S-2`).

2. **Phase:** `<Epic> P<Number>` (e.g., `S-2 P3`, `Cockpit P1`).

3. **Step:** `<Epic> P<Number><Letter>` (e.g., `S-2 P3a`) $\rightarrow$ Only permitted within open phases.

## 3. Strict Communication Rules

* **Precision:** Always use exact identifiers in dialogue/chat (e.g., *"Continue with Cockpit P5"* or *"S-2 P3a"*).

* **Forbidden:** No isolated phase specifications (*"Phase 3"* without an epic), no fabricated clusters (*"Package A"*).

**Backlog Logic:** Subsequent tasks (follow-ups) are separate items, not new phases.

## 4. Validated Epics & Phases

Registry: internal doc `backlog`, file `Epics.md` (all names); `backlog/Epics.md` lists the ones used in public files, with neutral phase names. Look a name up before using it; a new epic or phase is added in the same change.

## 5. Commit & Chat Syntax

Format: `<Scope>: <Phase/Step> <Description>` (older commits also name a version chapter):

```text
houseconfig: SUSI P5 battery ageing in the economics block
ui(cockpit): P5b cost preview before charging now
refactor: Epic 1 milp.py LOC Split
```
