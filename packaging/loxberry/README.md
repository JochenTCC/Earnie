# LoxBerry plugin (Earnie) — packaging notes

Thin Docker wrapper for LoxBerry **4.x** (aarch64). Source tree: this folder (`packaging/loxberry/`).

Plugin SemVer (`plugin.cfg` `VERSION`) is **independent** of Earnie `version.py`. Image tag comes from the `plugin.env` version variant (`EARNIE_CHANNEL`) via `data/docker/sync_compose_env.sh` → compose `.env` `EARNIE_IMAGE_TAG`:

| Version variant (`EARNIE_CHANNEL`) | Tag | Auto image pull (`EARNIE_AUTO_UPDATE`) |
|------------------------------------|-----|------------------------------------------|
| `stable` (default) | `latest` | yes when `1` (systemd timer ~03:30) |
| `prerelease` | `next` | yes when `1` |
| `pinned` | SemVer (e.g. `2.5.3`) | never |

`:latest` / `:next` only move when an Earnie release is **approved** (job `promote` in `release-publish.yml`) with `targets` `both` or `docker` — an HA-only run (`targets=ha`) leaves them unchanged (the plugin's *update available* check therefore reads the `org.opencontainers.image.version` label of `:latest` / `:next` from GHCR — `webfrontend/htmlauth/earnie_ghcr.php` — not GitHub Releases, which only feed the pinned-version list); a tag push alone publishes just `:<version>`. To test a candidate on your own LoxBerry before approving: variant `pinned` + `EARNIE_PINNED_VERSION=<candidate>`, then switch back.

Refresh manually: Plugin Admin → **Image aktualisieren** / save settings, or `bin/earnie_ctl.sh pull`. Daily timer runs `earnie_ctl.sh auto-pull` (skips `pinned` and `AUTO_UPDATE=0`; the container is replaced only when the image changed). After a successful start `earnie_ctl.sh` removes the image Earnie ran before, never another one. LoxBerry `plugin.cfg` `AUTOMATIC_UPDATES` is **only** the plugin ZIP — separate from the Earnie image version variant.

## Manual ZIP for Plugin Admin

Package **only** this directory so `plugin.cfg` is at the ZIP root. Paths inside the archive **must use `/` (forward slashes)**. LoxBerry’s Linux `unzip` fails with `appears to use backslashes as path separators` if the ZIP was built with Windows-style `\`.

**Do not use** PowerShell `Compress-Archive` — it writes `\` separators and install aborts.

### Unix / macOS / Git Bash (recommended)

From the repo root:

```bash
cd packaging/loxberry
zip -r ../../../earnie-loxberry-plugin-0.2.1.zip . \
    -x "*.git*" -x "*~" -x "*.DS_Store"
```

### Windows — 7-Zip (repo root)

```powershell
Remove-Item .\earnie-loxberry-plugin-0.2.1.zip -ErrorAction SilentlyContinue
& "C:\Program Files\7-Zip\7z.exe" a -tzip .\earnie-loxberry-plugin-0.2.1.zip .\packaging\loxberry\* `
  "-x!*.git*" "-x!*~" "-x!*.DS_Store"
```

### Windows — Git Bash

```bash
cd packaging/loxberry
zip -r ../../../earnie-loxberry-plugin-0.2.1.zip . -x "*.git*" -x "*~" -x "*.DS_Store"
```

Install the ZIP under LoxBerry → Plugin Management → Install from ZIP.

## Version bump checklist

1. Bump `VERSION` in `plugin.cfg`, `release.cfg`, and `prerelease.cfg` to the same value.
2. Update `ARCHIVEURL` in `release.cfg` / `prerelease.cfg` to the new GitHub Release asset URL.
3. Rebuild the ZIP with the new version in the filename.
4. Publish a GitHub Release (e.g. tag `loxberry-plugin-v0.2.1`) and attach the ZIP asset named in `ARCHIVEURL`.
5. After the asset is live, AutoUpdate can pick up the new `VERSION` from `release.cfg` on `main`.

Until the first Release asset exists, use **manual ZIP** install only; `ARCHIVEURL` is a placeholder target.

## REPLACE tags

LoxBerry rewrites these in text files on install:

| Tag | Typical use |
|-----|-------------|
| `REPLACELBPDATADIR` | Compose volumes, systemd `WorkingDirectory`, ctl compose path |
| `REPLACELBPCONFIGDIR` | `plugin.env` path in `earnie_ctl.sh` / auto-pull |
| `REPLACELBPBINDIR` | `bin/earnie_ctl.sh`, `sudoers/sudoers`, update timer `ExecStart` (LoxBerry does **not** install plugin `sbin/` or replace `REPLACELBPSBINDIR`) |

PHP uses runtime `$lbpbindir` from `loxberry_system.php` (not a REPLACE tag). Do not hardcode `/opt/loxberry/...` paths in shipped files.

## Persistence / uninstall

- Runtime data: `$LBPDATA/earnie/earnie_env/{config,runtime}`
- `uninstall/uninstall.sh` stops/removes the container, `earnie` unit, and `earnie-update.timer`; it does **not** delete `earnie_env` or the GHCR image
- LoxBerry may still remove the plugin data directory on uninstall — copy `earnie_env` elsewhere first if you need a backup
