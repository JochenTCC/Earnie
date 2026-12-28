---
description: Public docs say what users need; how the code works is documented outside this repository, and code carries no explanations
paths:
  - "**/*.py"
  - "docs/**"
  - "*.md"
  - "share/**"
  - "backlog/**"
---

# User docs and code method docs are separate

Decided 2026-12-26 (maintainer). Every document belongs to exactly one class:

| Class | Content | Place |
|---|---|---|
| **User** | What a user or self-installer sees, sets, connects and can check: installation, settings with meaning / unit / default / limits, UI, signals, price formulas of a bill, troubleshooting | `README.md`, `docs/README.md`, `docs/user-manual/`, `docs/einrichtung/`, `docs/konfiguration/`, `docs/ui/`, `docs/referenz/` |
| **Contract / contributing** | What somebody outside needs to connect, build, test, release or trust: EHAL fields, sent data, points rule, dev setup, labs, release process | `docs/referenz/ehal.md`, `docs/workflow/`, `docs/entwicklung/`, `DEVELOPER.md`, `CONTRIBUTING.md`, `packaging/`, `docker/` |
| **Method** | How Earnie gets its result: design, algorithms, model equations, heuristics, thresholds and their reasons, measurements, studies, plans, code structure | internal docs, **not in this repository** (place: ecosystem index, skill `docs-separation`) |

**Test question:** does a user need the sentence to install, operate, connect or check Earnie? If not, it is method.

## Public docs

- Describe **what** happens and what the user can do about it, not **how** it is calculated. "Earnie plans the charge into cheap hours" is user; the objective, penalty terms, solver stages, order of the calculation steps or tuning values are method.
- A setting is described by effect, unit, default and limits. A default the user can change is user content; a constant only the code knows is method.
- No module, function or class names and no links into the source tree. Exceptions: the entry points `main.py` / `app.py`, commands to run (`python -m scripts.…`), files a user edits.
- Never create `docs/dev/` again and never link to internal docs. `tests/test_docs_separation.py` checks this.

## Code

- **No explanations in code.** Names and small functions carry the meaning. New and changed code gets no comment or docstring that tells how or why a method works, no derivation, no measured value, no history.
- Allowed: a one-line docstring that says **what** a public function returns; units, signs and value ranges at an interface; licence and source notices (never remove them); tool directives (`noqa`, `type: ignore`, `NOSONAR`); an issue number.
- The reason behind a non-obvious choice goes into the internal doc of the topic in the same change. The code may name that doc as `internal doc <name>` (plus §), without path and without summary.
- Existing explanations are removed only after their content is in the internal doc (skill `docs-separation`), never as a side effect of another change.
- `tests/test_code_explanations.py` fails on function and class docstrings over one line, module docstrings over 13 lines, docstrings of private functions, free strings and comment blocks over two lines; a single explaining line is for the review. Do not extend its exception list to get green: move the text to the internal doc.

## Same bar elsewhere

Public backlog entries, commit messages, PR texts, issues and release notes name the effect, not the method.
