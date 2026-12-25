---
name: release-publish
description: >-
  Guides an Earnie release: publish choices (A skip / B community pre-release / C official /
  D bump version.py first), tag with release targets, candidate test and approval by the user,
  reset of branch streamlitcloud, local Docker push as fallback. Use when the user wants to
  publish, tag or release a version, and at the end of session-abschluss for the publish choice.
---

# Publish a release

Tag only after the user picked **B**, **C** or **D → B/C**, and after any approved bump is on `origin`. Session end (backlog, commit, push) is skill `session-abschluss`; release notes are skill `release-notes`.

A tag builds a **candidate** only. The user tests it on the target platform and approves job `promote` (environment `release-approval`) themselves; never approve or reject for them.

## Decision guide (present to the user)

Show this decision block with **live values** substituted:

```text
### Publish? (choose one)

Current version.py: <ACTUAL>
Channel if tagged as-is: Official | Pre-release
(main is the publish branch — no separate alpha branch)

A) Skip publish — stop here (default if unsure)
B) Community pre-release — GitHub Pre-release + GHCR :<version> and :next (no :latest)
C) Official release — GitHub Latest + GHCR :<version>, :next and :latest
D) Bump version.py first, then publish (you approve the new string)

If B or C with current version: I will tag v<ACTUAL> on main after your OK.
The tag builds a candidate only — you test it on HA / LoxBerry, then approve
"promote" in the Actions run; only then do users see it.
If D: propose the exact new version string and wait for approval before editing version.py.

Before B or C: run `python -m scripts.run_regression --workers N` (public + private)
and attach the report (release checklist §1). Private regression repo: <clean+pushed @ SHA | WARNING …>
```

### How to choose (tell the user briefly)

| Choice | Use when | Effect |
|--------|----------|--------|
| **A** | Dev-only session; not ready for community/prod | No tag, no GHCR update |
| **B** | Community / forum testers should try a build; prod `:latest` must stay | Pre-release Release; pin `ghcr.io/jochentcc/earnie-energy:<version>`; alpha compose files must match |
| **C** | Feature set is ready for everyone on `:latest` | Latest Release; `*_productive.yml` can pull `:latest` |
| **D** | Need a new number first (e.g. start `X.Y.Z-alpha.1`, bump `alpha.N`→`alpha.N+1`, or go to final `X.Y.Z`) | Edit `version.py` only after explicit approval → sync alpha compose if pre-release → commit → push → then B or C |

### Agent rules for the guide

1. Read `version.py`. Detect pre-release with `-` in the string (`2.2.0-alpha.1` → B path; `2.2.0` → C path).
2. Suggest **one** recommended letter (**A** / **B** / **C** / **D**) with a one-line rationale from this session (e.g. “infra for alphas landed → recommend **B** once `version.py` is the intended alpha string”).
3. If `version.py` is already a pre-release and the user wants community test: recommend **B** (tag as-is), not a silent bump.
4. If mid MINOR backlog cycle and community test is desired: recommend **D** then **B** with target `X.Y.Z-alpha.N` of the *upcoming* release — not a PATCH on the last official.
5. Never bump `version.py` or push a tag until the user picks a letter (or equivalent clear wording: “publish alpha”, “official release”, “skip”).
6. After **D**: propose exact string → wait → edit `version.py` → commit → push → re-show the guide with the new `version.py` → user picks **B** or **C** (or **A**).
7. **Release notes (B / C):** if `.github/release-notes/v<version>.md` does not exist, the next step is skill `release-notes` (draft → maintainer review), **before** any tag. Never write the final file from an unreviewed draft. For `-dev` versions and choice **A**: no release notes.
8. **Regression warning (soft, never blocks):** scan `## Bugfix Verifications Pending` in `backlog/Backlog-Bugfixes.md` for case IDs matching `REG-\d+-`. If any is cited and `Earnie-regression-private` is **missing**, **dirty** (`git status --porcelain` non-empty) or **unpushed** (ahead of / no upstream), add a visible warning to the guide, e.g. “⚠ REG-142-eauto-deadline cited, private repo has uncommitted changes — the regression report only records the private `HEAD` SHA, so the release gate would not see this golden.” Fill in the live state; otherwise show “clean+pushed @ <short SHA>”. The user may still pick any letter (hard gate only with Regression P3).

## Checklist before tagging (confirm with the user)

- [ ] `version.py` on `origin/main` equals the intended tag without `v`
- [ ] Channel correct: `-` in version → pre-release (**B**); clean `X.Y.Z` → official (**C**)
- [ ] **Reviewed** release notes exist: `.github/release-notes/v<version>.md`, produced via skill `release-notes` (draft → maintainer review → `release_notes_finalize`). No generic default notes; **no notes and no tag for `-dev` versions**
- [ ] If `runtime_store/migration/` gained steps since the previous tag: notes include `## Migration` (draft via `python -m scripts.migration_release_notes --since <tag>`) — see `docs/workflow/release-checklist.md` §1
- [ ] HA Änderungsprotokoll: first prose line of those notes is user-facing (German, no pin/`latest` jargon) — see `docs/workflow/release-checklist.md` §1
- [ ] Regression suite run (public + private) and report attached; `Earnie-regression-private` clean and pushed, or the user consciously accepted the guide's warning (soft gate — `docs/workflow/release-checklist.md` §1)
- [ ] User confirmed tag name (e.g. `v2.1.0-alpha.1` or `v2.1.0`)
- [ ] **Ask the user for `targets`** — never assume `both`: `both` (HA add-on + LoxBerry/Synology `:next`/`:latest`), `docker` (LoxBerry/Synology only) or `ha` (HA add-on only; `:next`/`:latest` stay put). The answer goes into the tag message (§2); a tag without it fails the release run
- [ ] GitHub environment `release-approval` exists with the user as *Required reviewer* (otherwise job `release` fails early by design)
- [ ] **Private earnie-env:** user asked whether to commit/push/tag `Earnie-env-home` (or sibling env packs) with the same tag; done or explicitly skipped

## 1. Check version

Read `version.py`. **Never change without explicit user approval** (see `versioning.md`).

Prefer publishing from the ship line: `release/x.y` (or `release/<product>/x.y` on multi-product side repos) once the planned MINOR was moved there (official near + development continues on `main`; see `branching-hotfix-playbook.md`), otherwise `main`. After an alpha/beta/rc tag, leave that pre-release string on the ship line until the next approved bump — do **not** bump back to the previous official version. Port release-line fixes to `main` via PR when appropriate.

## 2. Primary: push version tag (CI)

```powershell
# <TARGETS> = the user's answer: both | docker | ha

# B — community pre-release
git tag -a vX.Y.Z-alpha.N -m "Pre-release vX.Y.Z-alpha.N" -m "targets: <TARGETS>"
git push origin vX.Y.Z-alpha.N

# C — official
git tag -a vX.Y.Z -m "Release vX.Y.Z" -m "targets: <TARGETS>"
git push origin vX.Y.Z
```

- Tag must match `version.py` exactly.
- The tag message must contain exactly one `targets: both|docker|ha` line (`scripts/release_targets.py`, read in the version gate). Missing line or lightweight tag → the run fails in the version gate before building; do **not** re-create the tag (no tag rewrites, `branching-hotfix-playbook.md`) — start **Release** via *Run workflow* with `tag` + `targets` instead. Check: `git for-each-ref --format='%(contents)' refs/tags/<TAG>`.
- Tell the user the chosen `targets` with the Actions run URL; the run summary repeats it — check it before approving `promote`.
- The tag builds a **candidate only** (`.github/workflows/release-publish.yml`, job `release`): GHCR `:<version>` (app + `earnie-addon-{arch}`), GitHub Release as **draft**. `:next` / `:latest`, the published release and the HA add-on pin are **not** touched yet — no user sees the candidate.
- Pre-gate checks run automatically: `addon_smoke` (amd64 blocking), `addon_lint`, `qemu_smoke` (soft). If `addon_smoke` / `addon_lint` fail, `promote` is skipped → treat as a failed candidate (§2b).

## 2a. User tests the candidate, then approves

Job `promote` (environment `release-approval`) **waits for the user's approval**. Point the user to the maintainer checklist [docs/workflow/release-checklist.md](../../../docs/workflow/release-checklist.md) (steps 3–6) and tell them:

- Actions run URL; wait until the pre-gate checks are green.
- **HA:** local add-on `earnie_dev` on the candidate image — bump `version:` in `/addons/local/earnie_dev/config.yaml` to `<version>` → *Check for updates* → update/start (stop the regular Earnie add-on first). Setup: `packaging/homeassistant-addon/README.md` → *Test a release candidate*.
- **LoxBerry / Docker:** channel `pinned` + `EARNIE_PINNED_VERSION=<version>` (or image tag `:<version>`), then switch back.
- Local start test without HA: `python -m scripts.ha_addon_smoke --image ghcr.io/jochentcc/earnie-addon-amd64:<version>`.
- OK → user clicks **Review deployments → Approve**: `:next` (C also `:latest`), release published (B `--prerelease`, C `--latest`), then `publish_ha_addon` pins the HA add-on.

**Never approve or reject the deployment for the user** (no `gh api …/pending_deployments`, no clicking Approve in a browser) — the approval is the user's platform test sign-off.

## 2b. Failed candidate

- User **rejects** `promote` (or pre-gate checks failed) → nothing user-visible happened; the draft release and `:<version>` images stay unpublished.
- Fix on the ship line (`release/…` or `main`) → **D** (next version, e.g. `alpha.N+1`; approval required) → tag again. **Never** re-tag or force-push the rejected tag (`branching-hotfix-playbook.md`).
- Optionally delete the draft release of the rejected candidate — only after the user confirms.

## 3. Reset `streamlitcloud` to the release tag

**Only after `promote` was approved** (§2a) — a rejected candidate must not reach Streamlit Cloud. Point **`streamlitcloud`** at that tag so the cloud branch matches the just-published release (no extra commits ahead/behind the tag).

```powershell
# <TAG> = e.g. v2.3.0 or v2.3.0-alpha.5 (must match the tag just pushed)
git fetch origin --tags
git fetch origin streamlitcloud
git log --oneline origin/streamlitcloud --not --tags   # must print nothing
git push --no-verify --force-with-lease origin "<TAG>^{commit}:refs/heads/streamlitcloud"
```

- **`git log` prints commits:** `streamlitcloud` holds work that is in no release tag, and the push would drop it. Stop, show the commits and ask the user. The lease alone does not catch this, because the fetch has just updated the ref it compares with.
- No branch switch: the checkout is shared with other sessions (`docs/workflow/parallel-sessions.md`).
- `--no-verify` only here: the pre-push hook tests the working tree and refuses a commit that is not `HEAD`; the tagged commit was tested when its branch was pushed.

- Run for **both B and C** (any approved release).
- Prefer `--force-with-lease` over bare `--force`. This is the **approved** force-update for `streamlitcloud` in this workflow only — do not use it on `main`.
- If the lease rejects (remote moved since the fetch): stop, show divergence, ask the user before retrying.
- Mention the reset in the Publish report.

## 4. Fallback: local build & push

Only if the user asks to skip CI or Actions is unavailable:

```powershell
# candidate: :<version> only
python -m scripts.build_container --target all --push --versioned-only
# after the user tested and approved: :next (official also :latest)
python -m scripts.build_container --promote
```

Plain `--target all --push` (no flag) sets `:next` / `:latest` immediately — **no approval gate**; use only if the user explicitly wants that. The HA add-on pin then goes via Actions → **HA Add-on publish** (manual; starting it is the approval). Details: `docs/einrichtung/container.md` · `DEVELOPER.md`.

## 5. Publish report (guide the user after publish)

Report twice: after the tag push (candidate built, §2a instructions, approval pending) and after approval.

- Tag pushed / Actions run URL / state of `promote` (waiting · approved · rejected)
- Channel + `version.py` value
- `streamlitcloud` reset to the release tag (or note if skipped/failed)
- **If B (pre-release):**
  - Testers: after `promote`, set `image:` in their `*_productive.yml` to `:next`, or pin `ghcr.io/jochentcc/earnie-energy:<version>`; LoxBerry plugin channel `prerelease`, HA add-on „Earnie (Vorabversion)“
  - Prod `*_productive.yml` with `:latest` is unchanged — last official
- **If C (official):** deploy with usual compose pull of `:latest` or `:<version>`
  - Synology / LoxBerry / Proxmox: `docker compose --project-directory . -f docker/compose/<host>_productive.yml pull` then `up -d`
- Remind: next session end will ask **A/B/C/D** again; alpha stays on the ship line until the next approved bump

## Hard limits

- No force push without explicit user instruction. Only exception: the `streamlitcloud` reset in §3 (`--force-with-lease`).
- On a prompt for `docker push` or a tag push: wait for the user's decision.
