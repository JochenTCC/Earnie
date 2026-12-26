---
name: session-abschluss
description: >-
  Ends a development session: maintain the backlog files, commit and push the approved changes,
  ask about private Earnie-env-home files and, after a code bugfix, about a private regression
  golden, then offer the publish choice (skill release-publish). Use for "end session",
  "backlog sync", "commit and push", or an explicit request to conclude the session.
---

# Session Conclusion

Publishing (tag, release, Docker) is not part of this skill: it follows in skill `release-publish`, only after the user picks it.

## 1. Gather context

Run in parallel:

- `git status`
- `git diff` (unstaged + staged)
- `git diff --cached`
- `git log -5 --oneline` (commit style)
- Chat history for this session: what was completed, what remains open?
- **Private earnie-env (if present):** `git status` / `git diff` in the sibling private site-pack repo (default `..\Earnie-env-home`, see internal doc `private-env` / `scripts/link_private_env.ps1`). Do not invent a second path; if the junction exists, follow its target.
- **Shared checkout (`docs/workflow/parallel-sessions.md`):** other sessions may have uncommitted changes in the same checkout; commit only this session's files — the rest belongs to the user or another session.
- **Private regression repo (if present):** `git status -sb` in `Earnie-regression-private` (parent of `$EARNIE_REGRESSION_PRIVATE_DIR`, default sibling `..\Earnie-regression-private`, see internal doc `regression-suite` §4). Needed for §2b and the publish-guide warning.

## 2. Classify changes

**Default:** Commit all tracked and meaningful untracked changes.

**Ask before staging** for files/groups that are local-only or possibly temporary:

| Category | Examples | Approach |
|----------|----------|----------|
| IDE/dev local | `.vscode/launch.json`, `.vscode/settings.json` with personal paths | Present individually, commit yes/no |
| Local paths | UNC paths (`\\NAS\...`), absolute user paths, debug ports | Ask |
| Experimental | Scratch scripts, `tmp/`, `*.bak`, leftover comments | Ask |
| Runtime/secrets | `.env`, `runtime/*`, `config/config.json` | **Do not** commit (gitignored); warn if visible |
| Unclear | Large diff without clear session context | Briefly describe and ask |

If multiple questionable files: **one compact list** with recommendation (commit / skip / later).

Stage only after the user responds. Do not commit excluded files.

## 2a. Private earnie-env — always ask

**Always ask** (even if the private repo looks clean — the user may have other env packs or pending sync):

> Should any **earnie-env** / `Earnie-env-home` changes be committed, pushed, and tagged?

Rules:

- House site files live in the **private** sibling repo (junctioned as `earnie_env/config/`), **not** in the public Earnie tree — never commit `.env`, `tariffs.json` from the junction into the private repo as the public catalog (public catalog = `share/config/tariffs.json` in Earnie).
- If dirty: summarize changed paths, then wait for yes/no on **commit**, **push**, and (if publishing) **tag**.
- If tagging Earnie (**B** / **C**): ask whether to create/push the **same annotated tag** on the private env repo (e.g. `vX.Y.Z-alpha.N`) so site packs stay aligned with the Earnie release.
- Only commit/push/tag the private repo after explicit user OK — never silently.
- If the private repo is missing or not a git checkout: say so once and skip (do not create it).

## 2b. Private regression golden — ask after a code bugfix

Only if this session included a **code** bugfix (same trigger as the regression rule in §3). Ask:

> Was a private golden case intaken for this fix (skill `bugfix-regression-test`, golden **B**), and should it be committed / pushed on `Earnie-regression-private`?

Rules:

- If the private repo is dirty or ahead of its upstream: summarize changed case dirs (`cases/REG-…/case.yaml`, `recorder/`, `expected.json`), then wait for yes/no on **commit** and **push**.
- An `expected.json` recorded as **pre-fix baseline** (skill step B4) is never committed — only the golden locked after the red→green proof. Commit message: behaviour locked, metric delta, `Earnie <sha>` (commit the Earnie fix first so the SHA exists).
- If no golden **B** was done: accept the skip (pytest **A** or exception per skill triage); no further action.
- Only commit/push after explicit user OK. If the repo is missing: say so once and skip.

## 3. Update backlog

Format, bugfix steps, document findings, audience markers and public / private split: `.claude/rules/backlog.md`; IDs: `roadmap-nomenclature.md`. At session end:

- Move finished items to `backlog/Backlog-Erledigt.md` under `### <Topic> (YYYY-MM-DD)` with **today's** date (Europe/Vienna); leave open phases and next steps in the source file.
- Every entry has two texts (`backlog.md` §9): the full one in the internal doc `backlog`, the short one (effect, status, live check) here.
- Fixes that still need a live check go to `## Bugfix Verifications Pending`, not to the archive; the internal entry names the pytest path and / or the `REG-…` case.
- Document only what the session / diff really completed.
- **Bugfix regression (hard):** a **code** bugfix is committed only with a new pytest regression (**A**; cite GitHub `#N` when available) and / or a private golden case (**B**, §2b), see skill `bugfix-regression-test`. Without one, only an exception from that skill or the user's explicit decision in chat; the reason goes into the internal backlog entry.
- Missing audience marker: ask the user with a proposal before writing the entry.
- `version.py` stays unchanged; a bump (e.g. PATCH after a bugfix) is only proposed.
- **Anonymize before commit:** scrub personal / customer names in `Backlog-Bugfixes.md` and `Backlog-Erledigt.md` per `backlog-anonymize-users.md` (ask once per new name) before staging them.

Include the changed backlog files in the commit; the internal ones are a separate commit in their own repo, asked for like the private files in §2.

## 4. Commit

- Stage all **approved** changes (`git add` selectively or `-A` minus excluded paths)
- Commit message in repo style: **English**, short, focus on **why/what** (`roadmap-nomenclature.md` §5, see `git log`)
- Multiple thematically separate blocks → one commit with bullet lines in the body is ok; prefer **one session commit** over many mini-commits
- **Commit only when the user asked to end the session or to commit**
- **Ask for the commit target** unless the user already named it: current branch (e.g. `main`) or a new branch, with a name proposal. Never pick silently
- Pre-commit (`.githooks/pre-commit`) **skips pytest** when every staged path is docs/Markdown, **PNG**, Cursor, GitHub, or `.githooks/` (including Git C-quoted non-ASCII names such as `"docs/assets/…png"`). Mixed code+docs still runs the full suite via `python -m scripts.run_pytest` (native). `--no-verify` on a code commit is allowed only when the full suite just ran green on exactly the state being committed; say so in the report. Otherwise let the hook run.

## 5. Review, then push

Before the push: one bundled code review over all unpushed commits that no earlier review covered (`git log @{u}..HEAD`, `git diff @{u}..HEAD`). Exceptions and details: "Code review before push" in `earnie-workspace/ai/ECOSYSTEM.md`. Name in the report which review covered which commits, or which exception applied.

```powershell
git push
```

On failure (upstream, auth): state the cause, do not blindly retry.

## 6. Report + publish choice

Briefly summarize:

- Backlog changes
- Commit hash and message
- Push status
- Excluded files (if any)
- Private earnie-env decision (skipped / committed+pushed / tagged or not)
- Private regression golden decision (none / committed+pushed / skipped), if §2b applied

Then **always** present the decision guide of skill `release-publish` with live values, even if publishing seems unlikely; the user may still choose **D**. Never tag or publish without that choice.

## Error handling

- No empty commits, no force push
- No commit of secrets or gitignored runtime files
