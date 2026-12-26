#!/usr/bin/env python3
"""
build_container.py – Kanonischer Docker-Build für Synology (amd64) und LoxBerry (arm64).

Aufruf:
  python -m scripts.build_container
  python -m scripts.build_container --target all --push
  python -m scripts.build_container --target all --push --versioned-only   # Release-Kandidat
  python -m scripts.build_container --promote                              # nach Freigabe
  .\\docker\\build-container.ps1 --target synology --push
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from version import __version__, normalize_for_image_build

# GitHub organisation move (Step 1): every image is also published under the
# organisation namespace. Installed systems keep pulling the personal namespace
# until a later release switches the default image names.
GHCR_NAMESPACE = "ghcr.io/jochentcc"
ORG_GHCR_NAMESPACE = "ghcr.io/earnie-hems"
DEFAULT_REGISTRY_IMAGE = f"{GHCR_NAMESPACE}/earnie-energy"
LEGACY_REGISTRY_IMAGE = f"{GHCR_NAMESPACE}/ernie-energy"
ORG_REGISTRY_IMAGE = f"{ORG_GHCR_NAMESPACE}/earnie-energy"
REGISTRY_IMAGES = (DEFAULT_REGISTRY_IMAGE, LEGACY_REGISTRY_IMAGE, ORG_REGISTRY_IMAGE)
DEFAULT_PLATFORM = "linux/amd64"
MULTIARCH_PLATFORM = "linux/amd64,linux/arm64"
TARGET_PLATFORMS = {
    "synology": "linux/amd64",
    "loxberry": "linux/arm64",
    "all": MULTIARCH_PLATFORM,
}
REPO_ROOT = Path(__file__).resolve().parents[1]
SHADOW_CLIENT_STAGE = "shadow-client"


def _run_deploy_tariff_gate() -> None:
    """Deploy-Gate: gebündelter Tarifkatalog muss plausibel und vollständig sein.

    Two checks: the catalog ``tariffs.json`` (schema + DACH source coverage),
    and the example set (``backtesting_scenarios.example.json`` must reference
    tariffs of ``tariffs.example.json``, the file it is shipped and imported
    with — the example config pack loads as a set).
    """
    from scripts.validate_tariffs import run_validation

    share_config = REPO_ROOT / "share" / "config"
    schema_path = str(share_config / "tariffs.schema.json")
    tariffs_path = str(share_config / "tariffs.json")
    example_tariffs_path = str(share_config / "tariffs.example.json")
    checks = (
        (
            tariffs_path,
            run_validation(
                tariffs_path=tariffs_path,
                scenarios_path=None,
                schema_path=schema_path,
                check_catalog=True,
                import_json=str(REPO_ROOT / "tools" / "tariff_catalog" / "stromtarife_dach_kombiniert.json"),
                export_json=str(REPO_ROOT / "tools" / "tariff_catalog" / "einspeisetarife_dach_erweitert.json"),
            ),
        ),
        (
            example_tariffs_path,
            run_validation(
                tariffs_path=example_tariffs_path,
                scenarios_path=str(share_config / "backtesting_scenarios.example.json"),
                schema_path=schema_path,
                check_catalog=False,
                import_json="",
                export_json="",
            ),
        ),
    )
    failed = [(path, errors) for path, errors in checks if errors]
    if failed:
        detail = "\n".join(
            f"  - {path}: {item}" for path, errors in failed for item in errors
        )
        raise ValueError(f"Deploy-Gate: Tarif-Plausibilität fehlgeschlagen:\n{detail}")
    print("Deploy-Gate: Tarifkatalog OK.")


def is_prerelease_version(version: str) -> bool:
    """True for SemVer pre-releases (e.g. 2.2.0-alpha.1, 2.6.1-beta.1, 2.2.0-rc.1)."""
    return "-" in version


def is_dev_version(version: str) -> bool:
    """True for dev builds (2.8.0-dev.4): they carry the Shadow client, all others do not."""
    return "-dev" in version


def stage_shadow_client(dest: Path) -> None:
    """Copy the Shadow client (left out by ``.dockerignore``) to *dest* for a dev build."""
    from runtime_store.shadow.hooks import CLIENT_FILES

    for rel in CLIENT_FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)


def default_tags(version: str | None = None) -> list[str]:
    """Default GHCR tags for *version* (defaults to ``version.__version__``).

    Every release gets ``:next`` and ``:<version>`` (plus the legacy alias and
    the organisation namespace, see ``REGISTRY_IMAGES``).
    Official releases also get ``:latest``. Pre-releases omit ``:latest`` so
    it stays on the last official build; ``:next`` always points at the newest
    build (stable or pre-release).
    """
    ver = __version__ if version is None else version
    include_latest = not is_prerelease_version(ver)
    tags: list[str] = []
    for image in REGISTRY_IMAGES:
        if include_latest:
            tags.append(f"{image}:latest")
        tags.append(f"{image}:next")
        tags.append(f"{image}:{ver}")
    return tags


def versioned_tags(version: str | None = None) -> list[str]:
    """Immutable ``:<version>`` tags only — the release candidate build pushes these."""
    ver = __version__ if version is None else version
    return [tag for tag in default_tags(ver) if tag.endswith(f":{ver}")]


def floating_tags(version: str | None = None) -> list[str]:
    """Moving ``:next`` / ``:latest`` tags — set on release approval (``--promote``).

    Kept off the candidate build so an untested release never reaches users
    who follow ``:next`` / ``:latest`` (e.g. Watchtower).
    """
    ver = __version__ if version is None else version
    return [tag for tag in default_tags(ver) if not tag.endswith(f":{ver}")]


def promote_commands(version: str | None = None) -> list[list[str]]:
    """Point each floating tag at ``:<version>`` (multi-arch manifest copy, no rebuild)."""
    ver = __version__ if version is None else version
    return [
        ["docker", "buildx", "imagetools", "create", "-t", tag, f"{tag.rsplit(':', 1)[0]}:{ver}"]
        for tag in floating_tags(ver)
    ]


def is_multiarch(platform: str) -> bool:
    return "," in platform


def utc_build_date() -> str:
    """UTC ISO-8601 stamp for Dockerfile ARG BUILD_DATE (H1 clock preflight)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_platform(target: str | None, platform: str | None) -> str:
    if target and platform:
        raise ValueError("Nur --target oder --platform angeben, nicht beides.")
    if target:
        if target not in TARGET_PLATFORMS:
            valid = ", ".join(sorted(TARGET_PLATFORMS))
            raise ValueError(f"Unbekanntes --target {target!r}; erlaubt: {valid}")
        return TARGET_PLATFORMS[target]
    return platform or DEFAULT_PLATFORM


def build_command(
    *,
    tags: list[str],
    platform: str,
    dockerfile: Path,
    context: Path,
    no_cache: bool,
    push: bool,
    build_date: str | None = None,
    revision: str | None = None,
    version: str | None = None,
    shadow_client_dir: Path | None = None,
    ui: str = "streamlit",
) -> list[str]:
    if not tags:
        raise ValueError("Mindestens ein Image-Tag ist erforderlich.")
    if not dockerfile.is_file():
        raise FileNotFoundError(f"Dockerfile nicht gefunden: {dockerfile}")
    if not context.is_dir():
        raise FileNotFoundError(f"Build-Kontext nicht gefunden: {context}")
    if is_multiarch(platform) and not push:
        raise ValueError(
            "Multi-Arch-Build (--target all) erfordert --push. "
            "Für lokalen Test: --target synology oder --target loxberry."
        )

    stamp = build_date if build_date is not None else utc_build_date()
    build_arg = ["--build-arg", f"BUILD_DATE={stamp}"]
    if revision:
        # Read back by scripts.release_image_gate (idempotent release re-runs).
        build_arg.extend(["--label", f"org.opencontainers.image.revision={revision}"])
    if version:
        # Read back by the LoxBerry plugin (update check against :latest / :next).
        build_arg.extend(["--label", f"org.opencontainers.image.version={version}"])
    if ui != "streamlit":
        build_arg.extend(["--build-arg", f"EARNIE_IMAGE_UI={ui}"])
    if shadow_client_dir is not None:
        build_arg.extend(["--build-context", f"{SHADOW_CLIENT_STAGE}={shadow_client_dir}"])

    if is_multiarch(platform):
        cmd = ["docker", "buildx", "build", "--platform", platform, "-f", str(dockerfile)]
        for tag in tags:
            cmd.extend(["-t", tag])
        cmd.extend(build_arg)
        if no_cache:
            cmd.append("--no-cache")
        cmd.append("--push")
        cmd.append(str(context))
        return cmd

    cmd = ["docker", "build", "--platform", platform, "-f", str(dockerfile)]
    for tag in tags:
        cmd.extend(["-t", tag])
    cmd.extend(build_arg)
    if no_cache:
        cmd.append("--no-cache")
    cmd.append(str(context))
    return cmd


def run_build(cmd: list[str]) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=REPO_ROOT)  # NOSONAR pythonsecurity:S8705


def run_push(tags: list[str]) -> None:
    for tag in tags:
        cmd = ["docker", "push", tag]
        print("+", " ".join(cmd))
        subprocess.run(cmd, check=True, cwd=REPO_ROOT)  # NOSONAR pythonsecurity:S8705


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Docker-Image für Earnie bauen "
            "(Standard: Synology linux/amd64; Multi-Arch: --target all --push)."
        )
    )
    parser.add_argument(
        "--tag",
        action="append",
        dest="tags",
        metavar="IMAGE:TAG",
        help=(
            "Image-Tag (mehrfach). Ohne Angabe: "
            f"{DEFAULT_REGISTRY_IMAGE}:next / :<version> und ggf. :latest "
            "(kein :latest bei SemVer-Pre-Releases in version.py)"
        ),
    )
    parser.add_argument(
        "--target",
        choices=sorted(TARGET_PLATFORMS),
        help="Deploy-Ziel: synology (amd64), loxberry (arm64), all (beide via buildx)",
    )
    parser.add_argument(
        "--platform",
        help=f"Zielplattform (Standard ohne --target: {DEFAULT_PLATFORM})",
    )
    parser.add_argument(
        "--dockerfile",
        type=Path,
        default=REPO_ROOT / "docker" / "Dockerfile",
        help="Pfad zum Dockerfile",
    )
    parser.add_argument(
        "--context",
        type=Path,
        default=REPO_ROOT,
        help="Build-Kontext (Standard: Projektroot)",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Image(s) nach Registry pushen (bei --target all implizit im buildx-Lauf)",
    )
    parser.add_argument(
        "--ui",
        choices=("streamlit", "web"),
        default="streamlit",
        help="web: Image ohne Streamlit, Altair, Plotly und pyarrow (nur mit --tag)",
    )
    parser.add_argument("--no-cache", action="store_true", help="Docker-Build ohne Cache")
    parser.add_argument(
        "--versioned-only",
        action="store_true",
        help="Nur :<version>-Tags pushen (Release-Kandidat); :next/:latest setzt --promote",
    )
    parser.add_argument(
        "--revision",
        metavar="GIT_SHA",
        help="Git-Commit als OCI-Label org.opencontainers.image.revision (Release-Builds)",
    )
    parser.add_argument(
        "--promote",
        action="store_true",
        help="Kein Build: :next (offiziell auch :latest) auf das gepushte :<version> setzen",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.promote:
        try:
            for cmd in promote_commands():
                run_build(cmd)
        except subprocess.CalledProcessError as exc:
            return exc.returncode or 1
        print(f"Promoted: {', '.join(floating_tags())}")
        return 0
    if args.ui == "web" and not args.tags:
        print("Fehler: --ui web braucht ein eigenes --tag, die Standard-Tags gehören zum Image mit Streamlit.", file=sys.stderr)
        return 1
    tags = args.tags or (versioned_tags() if args.versioned_only else default_tags())
    try:
        if args.push:
            _run_deploy_tariff_gate()
        platform = resolve_platform(args.target, args.platform)
        with tempfile.TemporaryDirectory() as tmp:
            shadow_client_dir = None
            if is_dev_version(__version__):
                shadow_client_dir = Path(tmp)
                stage_shadow_client(shadow_client_dir)
                print(f"Dev-Build {__version__}: Shadow-Client ist im Image enthalten.")
            cmd = build_command(
                tags=tags,
                platform=platform,
                dockerfile=args.dockerfile,
                context=args.context,
                no_cache=args.no_cache,
                push=args.push,
                revision=args.revision,
                version=normalize_for_image_build(__version__),
                shadow_client_dir=shadow_client_dir,
                ui=args.ui,
            )
            run_build(cmd)
        if args.push and not is_multiarch(platform):
            run_push(tags)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        return exc.returncode or 1

    print(f"Fertig: {', '.join(tags)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
