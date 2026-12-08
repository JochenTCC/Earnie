# Earnie — Developer Documentation

Technical reference for developers and contributors. Product overview and user onboarding: **[README.md](README.md)** · **[docs/README.md](docs/README.md)** · Contributing: **[CONTRIBUTING.md](CONTRIBUTING.md)**

## Project Structure

```
Earnie/
├── main.py, app.py          # Entry points (stay in the root)
├── config.py                # Configuration loader
├── docker/                  # Dockerfile, Compose, build scripts (see docker/README.md)
├── backlog/                 # Backlog of the version in progress (Backlog.md, Backlog-Bugfixes.md, Backlog-Erledigt.md)
├── share/config/            # Templates (config.example.json, schema, snippets)
├── earnie_env/              # Local persistence (gitignored): config/ + runtime/
├── ehal/                    # EHAL field catalog, qualified IDs, roles
├── house_config/            # House profiles, planning bridges
├── settings/                # System / silent_mode loaders
├── optimizer/               # MILP, simulation, charging context, facade
├── integrations/            # Loxone, HA, OpenEMS, Awattar, log import
├── data/                    # Profiles, consumption, PV forecast
├── simulation/              # Backtesting engine
├── runtime_store/           # JSON persistence, bootstrap, config drift
├── packaging/               # HA add-on, LoxBerry
├── house_sim/               # Lab house simulator
├── ui/                      # Streamlit components
├── scripts/                 # CLI (bootstrap, migrate, generate_cons_data, …)
├── docs/                    # User docs (German), workflow docs, dev notes
├── tests/
└── tools/                   # Standalone helpers (e.g. HA–Loxone bridge)
```

## Local Development

Use a real Windows CPython (e.g. from [python.org](https://www.python.org/downloads/) via the `py` launcher). Do **not** use `python` from Inkscape or the Microsoft Store stub — those can create a Unix-style `.venv` (`bin\`) without `Scripts\Activate.ps1`.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
# optional: python -m scripts.run_pytest
python -m scripts.run_streamlit
```

`requirements-dev.txt` installs the project from `pyproject.toml` (incl. `python-dotenv`, Streamlit, …) plus pytest. Use `python -m pip` so install always targets the active venv. If you see `No module named 'dotenv'`, the venv is missing deps or you are not using `.\.venv\Scripts\python.exe`.

The tariff library `tared` is pinned to a git tag of [`JochenTCC/Earnie-TarEd`](https://github.com/JochenTCC/Earnie-TarEd) in `pyproject.toml` (decision: `docs/dev/tared-integration.md`). To develop both side by side, install the sibling checkout editable over the pin: `python -m pip install -e ..\tared`. A wheel-only install (`--only-binary=:all:`) needs `--no-binary=earnie-tared`, because the tag archive is a source distribution.

Every slot price (live and SE) comes from Earnie-TarEd through `data/tared_slot_prices.py` (pricing reference `_tared_pricing` from the scenario resolution). The fixture `tests/fixtures/tared_parity/expected_prices.json` is the Earnie-TarEd golden (`tests/test_tared_slot_prices.py`).

House-profile timezone is derived from `land` (`AT`/`DE`/`CH` → IANA) in `house_config/geo_timezone.py` — no `timezonefinder`/`h3`. Run tests with `python -m scripts.run_pytest`, not plain `pytest` (the wrapper is also what the pre-commit hook uses). With `pytest-xdist` (dev extra), `run_pytest` defaults to `-n auto` (multi-CPU) for queued runs and `-n 2` in the fast lane (up to three explicit files or node ids); use `-n 0` for sequential debugging. Directory targets and the full suite wait in a machine-wide test queue (`scripts/suite_queue.py`) so parallel runs do not compete for the CPUs; up to three explicit test files run at once without queueing.

### Dev Container (optional)

For a Linux-aligned editor/runtime (Docker Desktop required):

1. Command Palette → **Dev Containers: Reopen in Container**
2. Wait for `post-create` (`pip install --only-binary=:all: --no-binary=earnie-tared -e ".[dev]"`, bootstrap `earnie_env/`; remote user `vscode`)
3. Start the UI with `python -m scripts.run_streamlit` (port 8531). The VS Code launch configs live in `earnie-workspace/.vscode/launch.json` and are only available when the multi-root workspace is open, not in a container opened on `Earnie/` alone

Config: `.devcontainer/` (Python 3.14-slim). The Dev Container sets `EARNIE_UI_STREAMLIT_PORT=8531` and forwards ports 8531 and 8541. Outside the container the UI port defaults to `8501` (`ui.streamlit_port` / `EARNIE_UI_STREAMLIT_PORT`), so a plain local run opens `http://localhost:8501`.

One process is enough for local UI work: Streamlit (`app.py`). Start/stop `main.py` from **Daemon Control → Optimierer-Dienst**, or set `$env:EARNIE_AUTO_START_MAIN = "1"` before `run_streamlit` (as in Docker Compose). Only run `python main.py` in a second terminal when you need exclusive daemon debugging (local auto-start is off by default).

If `Activate.ps1` is missing: remove `.venv` and recreate with `py -3 -m venv .venv`. Confirm `.\.venv\Scripts\Activate.ps1` exists before activating.

Canonical metadata and dependencies: `pyproject.toml` (`version.py` = version source).

CLI after `pip install -e .` (optional): `earnie-bootstrap`, `earnie-build-image`, `earnie-verify-loxone`, … (also installed as `ernie-*`).

Primary config path: `earnie_env/config/config.json` (via `EARNIE_ENV_PATH`). Fallbacks: repo-root `config/config.json`, then root `config.json`. Templates: `share/config/`.

## Container (Synology / LoxBerry / Proxmox / Docker)

Detailed guide for operators: [docs/einrichtung/container.md](docs/einrichtung/container.md) · Proxmox LXC: [docs/einrichtung/proxmox-lxc.md](docs/einrichtung/proxmox-lxc.md) · Compose stacks and build context: [docker/README.md](docker/README.md)

### Build the Image

```powershell
python -m scripts.build_container
```

Windows wrapper: `.\docker\build-container.ps1`

Local `build_container` default tags from `version.py`: every version → `:next` and `:<version>`; official also `:latest`; SemVer pre-release omits `:latest`. The `ernie-energy` alias and the organisation namespace `ghcr.io/earnie-hems/earnie-energy` follow the same rule. **CI** (tag → `release-publish.yml`): candidate is `:<version>` only; `:next` / `:latest` only after job `promote` (see the release bullets below).

One-time buildx setup for multi-arch builds (Docker Desktop on Windows uses QEMU for arm64 automatically):

```powershell
docker buildx create --name earnie-builder --use
docker buildx inspect --bootstrap
```

Targets and publishing:

```powershell
python -m scripts.build_container --target synology          # amd64 (default)
python -m scripts.build_container --target loxberry          # arm64, local test
python -m scripts.build_container --target all --push        # both platforms (buildx needs --push)
python -m scripts.build_container --target all --tag ghcr.io/jochentcc/earnie-energy:latest --push
docker manifest inspect ghcr.io/jochentcc/earnie-energy:latest
```

Before `--push` the build checks the bundled tariff catalog (`share/config/tariffs.json`: schema, example scenario references, DACH completeness); by hand: `python -m scripts.validate_tariffs --check-catalog` (a site file: `--tariffs <path> --check-catalog`). `EARNIE_STRICT_TARIFF_VALIDATE=1` makes `main.py` stop on catalog errors (set in the compose files).

Local test before a NAS deploy: `docker/compose/dev.yml` (local build, same mounts; see *Start Locally (Dev)*). Acceptance on empty volumes: Greenfield stack, [docs/dev/greenfield-dev-stack.md](docs/dev/greenfield-dev-stack.md).

### Cycle profiling on the NAS (one-off)

Phase timing and optional `cProfile` are switched on by environment variables (`EARNIE_CYCLE_TIMING` / `EARNIE_CYCLE_PROFILE`, see [betrieb.md](docs/einrichtung/betrieb.md) § Live-Zyklus-Profiling). Keep the repo compose files unchanged; set the variables on the NAS for the test window only.

1. Build and load the image on the NAS (*Dev build and transfer to the NAS* below), point `image:` of `earnie-productive` at that tag.
2. Add under `environment:` for the test window:

   ```yaml
   EARNIE_CYCLE_TIMING: "1"
   # optional, 1–2 cycles only:
   # EARNIE_CYCLE_PROFILE: "1"
   ```

3. `docker compose up -d`. After a few quarter hours: drop `EARNIE_CYCLE_PROFILE`, copy `timing/` (and `profile/`) from `earnie_env/runtime/`, remove the flags and restore the previous image.
4. Evaluate: `python -m scripts.summarize_cycle_timing path/to/cycles.jsonl`

### Dev build and transfer to the NAS

Dev images reach the NAS over SSH, without a registry. Only `scripts/build_container.py` adds the Shadow client to a `-dev` image. A plain `docker build`, including *Build Image* in the VS Code Docker extension, leaves it out, and that image refuses to start with `EARNIE_SHADOW=1`.

VS Code tasks (*Terminal → Run Task…*, defined in `.vscode/tasks.json`):

| Task | What it does |
|------|--------------|
| `docker: build earnie` | Builds locally for `linux/amd64` |
| `docker: build + load NAS (ssh earnie-nas)` | Builds locally, then loads the image on the NAS with `docker save` / `docker load` |
| `docker: build + push earnie` | Builds and pushes `:<version>` to GHCR with `--versioned-only`; `:next` stays where it is |

Do not push a `-dev` version without `--versioned-only`: `:next` would then point at the dev image and reach everyone who follows that tag.

The load task does not touch the running container. To switch, recreate the container in Container Manager with the tag from `version.py`. A rebuild under an unchanged tag also needs the container recreated.

**One-time setup** (Synology, Windows dev machine). Keep the real host and user name out of this repo; the task only knows the SSH alias.

1. Create a key with a passphrase and add it to the agent. Starting the service needs an elevated PowerShell:

   ```powershell
   ssh-keygen -t ed25519 -f $HOME/.ssh/earnie_nas
   Set-Service ssh-agent -StartupType Automatic; Start-Service ssh-agent
   ssh-add $HOME/.ssh/earnie_nas
   ```

2. Enable SSH and the user home service in DSM, then install the public key on the NAS:

   ```powershell
   Get-Content $HOME/.ssh/earnie_nas.pub | ssh <user>@<nas-host> "mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys; chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys; chmod go-w ~"
   ```

3. Add the alias to `~/.ssh/config` (no file extension, no BOM):

   ```text
   Host earnie-nas
       HostName <nas-host>
       User <user>
       IdentityFile ~/.ssh/earnie_nas
   ```

4. Allow `docker load` without a password. Run `id -u` on the NAS and use that number as `<uid>`; a numeric ID also avoids trouble with non-ASCII user names. DSM has no `visudo`, so the file gets its owner and mode before it moves into place. `sudo -l` must then list the `NOPASSWD` rule.

   ```powershell
   ssh -t earnie-nas "echo '#<uid> ALL=(root) NOPASSWD: /usr/local/bin/docker load' > /tmp/earnie-docker && sudo chown root:root /tmp/earnie-docker && sudo chmod 440 /tmp/earnie-docker && sudo mv /tmp/earnie-docker /etc/sudoers.d/earnie-docker; sudo rm -f /tmp/earnie-docker; sudo -l"
   ```

5. Check the setup. No prompt may appear. An error about empty input or a missing `repositories` file is the expected result, because Docker ran and had nothing to load:

   ```powershell
   ssh -o BatchMode=yes earnie-nas "sudo -n /usr/local/bin/docker load < /dev/null"
   ```

Notes:

- Docker access amounts to root on the NAS, so the rule allows `docker load` only. Keep the passphrase on the key.
- A DSM update may remove the `sudoers.d` file; `sudo: a password is required` then means repeating step 4. If a bad file breaks `sudo`, remove it with a one-time DSM Task Scheduler task running as `root`.
- Outside the task, run the pipe through `cmd /c`. PowerShell 5.1 can corrupt binary data piped between native commands.

### Release (tag → GitHub Actions)

**Primary path:** bump `version.py` (user approval only), commit + push the ship line (`release/x.y` while it is open, else `main`), then push an annotated tag. CI (`.github/workflows/release-publish.yml`) builds a release candidate (multi-arch image to GHCR, draft GitHub Release) and publishes it after your approval. Per-release checklist: [docs/workflow/release-checklist.md](docs/workflow/release-checklist.md).

```powershell
# Official — after version.py == X.Y.Z is on the ship line (origin/release/x.y or origin/main):
git tag -a vX.Y.Z -m "Release vX.Y.Z" -m "targets: both"
git push origin vX.Y.Z

# Community pre-release — after version.py == X.Y.Z-beta.N is on the ship line:
git tag -a vX.Y.Z-beta.N -m "Pre-release vX.Y.Z-beta.N" -m "targets: both"
git push origin vX.Y.Z-beta.N
```

- The tag message needs exactly one `targets: both|docker|ha` line (see *Partial release*); there is no default — a missing line or a lightweight tag fails the version gate.
- Tag must match `version.py` exactly (`v2.0.0` ↔ `__version__ = "2.0.0"`; `v2.2.0-alpha.1` ↔ `2.2.0-alpha.1`); mismatch fails the workflow.
- **Required** reviewed notes for every non-`-dev` tag: `.github/release-notes/vX.Y.Z.md` (also `-alpha.N` / `-beta.N` / `-rc.N`); CI has no generic fallback (`scripts.release_notes_finalize --check`). **Required care for HA:** the first non-heading prose line plus the compact bullet list directly below it become the add-on CHANGELOG / Änderungsprotokoll entry — write it for end users (German, no pin/`latest` jargon); checklist: [docs/workflow/release-checklist.md](docs/workflow/release-checklist.md) §1.
- Official (after `promote`): GitHub Latest Release; images `:<version>`, `:next`, and `:latest` (+ legacy aliases).
- Pre-release (after `promote`): GitHub Pre-release (not Latest); images `:<version>` and `:next` (no `:latest`).
- **Candidate → approve → publish:** a tag push builds a *candidate* only — `:<version>` images (app + prebuilt HA add-on images `ghcr.io/jochentcc/earnie-addon-{arch}:<version>`, both in job `release`), GitHub Release as **draft**. Pre-gate checks: `addon_smoke` (`scripts/ha_addon_smoke.py` starts `earnie-addon-{arch}:<version>` like the Supervisor; amd64 blocking, aarch64 under QEMU soft), `addon_lint` (pin bump + addon-linter, no commit), `qemu_smoke` (soft). Job `promote` then **waits for manual approval** (environment `release-approval`, required reviewer): Actions run → *Review deployments* → **Approve** sets `:next` (official also `:latest`), publishes the release and lets `publish_ha_addon` pin the add-on; **Reject** drops the candidate — nothing user-visible happened (next attempt = next version, no tag rewrite). Checklist: [docs/workflow/release-checklist.md](docs/workflow/release-checklist.md).
  - Before approving, test the candidate yourself: HA → local add-on on the `:<version>` image (`packaging/homeassistant-addon/README.md`, *Test a release candidate*); LoxBerry / Docker → pin `EARNIE_PINNED_VERSION` / image tag to `<version>`.
  - One-time setup: repo Settings → Environments → `release-approval` → *Required reviewers* = you. The `release` job fails early if the environment or its reviewer rule is missing (an unprotected environment would publish without waiting).
- **HA Add-on:** every approved release runs job `publish_ha_addon` — official bumps `earnie` + `earnie_prerelease`; pre-release bumps only `earnie_prerelease`. Requires repo secret `HA_ADDON_REPO_TOKEN`. Manual retry: workflow **HA Add-on publish**. Details: `packaging/homeassistant-addon/README.md`.
- **Partial release (`targets`):** on a tag push the scope comes from the `targets:` line of the annotated tag message (`scripts/release_targets.py`; skill `session-abschluss` asks for it), on *Run workflow* from input `targets`; the run summary shows it before you approve `promote`: `docker` = LoxBerry/Synology channel only (`:next`/`:latest`; no add-on images, `addon_smoke`/`addon_lint`/`publish_ha_addon` skipped); `ha` = HA add-on only (`:next`/`:latest` stay put). The base image `earnie-energy:<version>` is always built (the add-on wraps it) and the GitHub Release is always published. Builds are idempotent: `scripts/release_image_gate.py` reuses an existing `:<version>` image whose `org.opencontainers.image.revision` label matches the tag commit, fails loud on a different commit, and warns + reuses images built before the label existed. So the other half can follow later by re-running the same tag with the other target (needs another approval). Because a `targets=ha` release is published on GitHub without moving `:next`/`:latest`, the LoxBerry plugin's update check reads the `org.opencontainers.image.version` label (set by `scripts/build_container.py`) of the channel tag on GHCR instead of GitHub Releases.
- **GHCR tags:** every release gets `:<version>` on build (`build_container --versioned-only`) and `:next` on approval; official also `:latest` (`build_container --promote`, retag via `buildx imagetools`, no rebuild).
- When the official is near and development continues: move that MINOR to `release/x.y` (multi-product side repos: `release/<product>/x.y`), finalize and maintain (bugfixes / PATCH) there; leave the pre-release string on the ship line until the next approved bump. Else publish from `main`.
- Details: [docs/workflow/branching-hotfix-playbook.md](docs/workflow/branching-hotfix-playbook.md) (`main` + `release/…` + tags; fixes reach `main` as `git cherry-pick -x` in a PR, the release branch is never merged; short-lived `hotfix/…` only when needed).
- **GHCR auth for Actions:** store a classic PAT with `write:packages` (and `read:packages`) as repo secret `GHCR_TOKEN`. Without it, `GITHUB_TOKEN` only works if each package (`earnie-energy`, `ernie-energy`) grants this repository **Write** under Package settings → Manage Actions access. Also set packages **Public** if anonymous `docker pull` is required.

**Fallback** (CI down / emergency): local multi-arch push:

```powershell
python -m scripts.build_container --target all --push
```

Additional build options: `--target` (`synology` | `loxberry` | `all`), `--tag`, `--platform`, `--no-cache` — see [docker/README.md](docker/README.md).

### Start Locally (Dev)

```powershell
docker compose --project-directory . -f docker/compose/dev.yml up -d --build
```

### Production (Synology / LoxBerry / Proxmox LXC)

1. Publish a tagged release (see above) — or fallback local `--push`
2. On the target platform, deploy only the compose file (`docker/compose/synology_productive.yml`, `loxberry_productive.yml`, or `proxmox_productive.yml`) plus `earnie_env/config/` and `earnie_env/runtime/`
3. `docker compose --project-directory . -f docker/compose/<stack>.yml pull`
4. `docker compose --project-directory . -f docker/compose/<stack>.yml up -d`
5. UI on the LAN: `http://<host-ip>:8501`

Proxmox: LXC with `nesting=1`/`keyctl=1`, optional `docker/proxmox/bootstrap.sh` — see [proxmox-lxc.md](docs/einrichtung/proxmox-lxc.md).

## Notes

- `config.json` and the other config sidecars are local and gitignored.
- Persistence root: `EARNIE_ENV_PATH` (default `earnie_env`). Config directory: `EARNIE_CONFIG_PATH` (default `{ENV_PATH}/config`). Runtime data (CSV, JSON, logs): `EARNIE_RUNTIME_PATH` or `{ENV_PATH}/runtime`.
- Repo-root `config/` and `runtime/` are picked up only when the default `earnie_env` root is in use and `earnie_env/config` / `earnie_env/runtime` do not exist (`runtime_store/persist_paths_base.py`).

### Test CSVs from live `cons_data`

For local import tests, build a **PV generation profile** CSV and an **Energiemonitor** CSV (relevant columns only) from the live `cons_data.csv`:

```text
python -m scripts.export_historical_test_csvs --out-dir Historical-Data/export-test
```

Optional: `--cons-data`, `--from`, `--to`. The files are Loxone-compatible and load again in the Hauskonfigurator (separate CSVs or Energiemonitor). At least 8760 hours are needed.

## Shadow Mode (Dev client)

Run a development build in parallel to Prod on the same live inputs without touching the smarthome backend. The spec, the German operations guide and the architecture notes are internal documents and not part of this repository.

- Activate **only** with `EARNIE_SHADOW=1` (never a config key). Implies silent mode.
- Requires an explicit `EARNIE_RUNTIME_PATH` or `EARNIE_ENV_PATH`. Classic: shares Prod’s config (read-only) and feed under `{config}/shadow_feed/`. Private Dev: local `EARNIE_ENV_PATH` + `EARNIE_SHADOW_FEED_PATH` → Prod feed; local config is writable (`is_shadow_config_readonly()`).
- Shared-config exception: EHAL-Com mapping may write `{runtime}/shadow_ehal_bindings.json` (merged on house-profile load); Prod config files stay untouched.
- Prod must run with `"shadow_feed_enabled": true` in its `local_settings.json`.
- Optional seed: `python -m scripts.shadow_seed_runtime --from <prod-runtime> --to <shadow-runtime>`.
- Same-host UI port: `EARNIE_UI_STREAMLIT_PORT` (existing override). The VS Code launch entries "Streamlit app.py (Shadow :8542 …)" and "(Shadow :8543 …)" (`earnie-workspace/.vscode/launch.json`) use 8542 / 8543; 8542 is also the Greenfield daemon host port, so do not run both at once.
- Debug review of a chart-debug dump: local launch entry "Streamlit app.py (chart_debug_review :8502)" uses 8502 (collides with the Greenfield Docker stack, [`docs/dev/streamlit-ports.md`](docs/dev/streamlit-ports.md)).
- Package trees must never set `EARNIE_SHADOW` (release gate in `release-publish.yml`).

### Shadow gates (which helper to call)

Use exactly one of these — do not invent a fourth gate or mix them up:

| Concern | Gate |
|---------|------|
| Backend replay / write block / banner / cycle wait / startup refuse / feed recorder off in Shadow | `runtime_store.shadow.is_shadow_mode()` |
| Config writers, load-time migration skip, EHAL overlay use (shared feed under `config_dir()` only) | `runtime_store.shadow.is_shadow_config_readonly()` |
| Setpoint helper invocation so `shadow_writes.jsonl` fills (Shadow ≠ plain silent) | `runtime_store.shadow.hooks.should_invoke_setpoint_writes()` |

Wrong gate examples: using `is_shadow_mode()` for config saves breaks private-env dogfood; collapsing Shadow into plain silent empties would-write logs.

### Shadow transport intercept (R3)

New live HTTP clients that feed the optimizer cycle (hub GET or `ext:*`) must go through [`runtime_store/shadow/transport.py`](runtime_store/shadow/transport.py):

| Helper | Use |
|--------|-----|
| `hub_get(replay=…, live=…)` | HA / OpenEMS (and similar) — Shadow replays only; Prod `live` records via `safe_record` |
| `ext_get(replay=…, live=…, allow_live_fallback=…)` | External APIs — Soft fallback (prices/outdoor) may live-fetch in Shadow **without** recording; PV uses `allow_live_fallback=False` |
| `safe_record(...)` | Replace ad-hoc try/except wrappers around `record_transport` |

Structure / setup probes (MCP, greenfield, EHAL mapping scan, credential probe) must call `assert_not_shadow_backend` — UI disable alone is not enough. Daemon loop glue lives in `runtime_store.shadow.hooks` (not `runtime_store/main_daemon.py`).

### Shadow client is not in the release image

The release image ships only the Shadow core that Prod needs to record the feed: `mode`, `feed`, `hooks`, `transport`, `errors`, `superset`. The client modules (`cycle`, `ehal_overlay`, `reader`, `replay`, `startup`, `writes`, plus `ui/shadow_banner.py`) are left out via `.dockerignore`; the list is `CLIENT_FILES` in [`runtime_store/shadow/hooks.py`](runtime_store/shadow/hooks.py).

- Code outside `runtime_store/shadow/` reaches client functions **only** through `runtime_store.shadow.hooks` (`mode`, `errors`, `transport`, `feed` may be imported directly). `ui.shadow_banner` is imported lazily inside an `is_shadow_mode()` branch.
- `EARNIE_SHADOW=1` on an image without the client refuses to start (`refuse_shadow_startup_or_exit`, `shadow_migration_mode_refusal`); it never runs as Prod.
- **Dev builds carry the client:** for a `-dev` version in `version.py`, `scripts/build_container.py` passes the client files as `--build-context shadow-client=<dir>`, which replaces the empty `shadow-client` stage of `docker/Dockerfile`. All other versions and the CI images (`release-publish.yml`) build without it.
- [`tests/test_stripped_release_image.py`](tests/test_stripped_release_image.py) checks `.dockerignore` against the list, scans shipped code for imports of left-out modules, and imports the Prod packages in a subprocess where those modules cannot be imported.
- The offline replay and regression tools (`runtime_store/recorder_replay.py`, `scripts/run_regression.py`, `scripts/run_regression_r0_study.py`, `scripts/replay_debug_dump.py`) are left out the same way; the cycle recorder and `runtime_store/push_read_replay.py` stay.

## Roadmap

Open features of the version in progress → **[backlog/Backlog.md](backlog/Backlog.md)**; themes after it → **[ROADMAP.md](ROADMAP.md)**. Ideas and epics without a numbered version are kept in the maintainer's private planning (`.cursor/rules/backlog.mdc` §8).
