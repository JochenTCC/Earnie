"""Release image without dev-only replay tools and the Shadow client.

``.dockerignore`` leaves out the offline replay / regression tools and the Shadow
client (``runtime_store/shadow/hooks.py`` ``CLIENT_FILES``). These tests check
that the shipped code does not import them and that Prod starts without them.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

from runtime_store.shadow.hooks import CLIENT_FILES

REPO_ROOT = Path(__file__).resolve().parents[1]

# Leaf modules only imported by scripts and tests.
DEV_TOOL_FILES = (
    "runtime_store/recorder_replay.py",
    "runtime_store/recorder_replay_env.py",
    "runtime_store/recorder_replay_inputs.py",
    "scripts/run_regression.py",
    "scripts/run_regression_r0_study.py",
    "scripts/replay_debug_dump.py",
)
EXCLUDED_FILES = DEV_TOOL_FILES + CLIENT_FILES

# Directories and files that docker/Dockerfile copies into the image.
IMAGE_DIRS = (
    "optimizer",
    "data",
    "integrations",
    "runtime_store",
    "ui",
    "simulation",
    "scripts",
    "docker",
    "house_config",
    "settings",
    "ehal",
    "opendata",
    "live_cycle",
    "setup_assistant",
)
IMAGE_TOP_FILES = ("logger_config.py", "app.py", "main.py", "config.py", "version.py")

# Dev scripts under scripts/ that import repo packages left out of the image
# (offline tools; never run by the app or the daemon). Named one by one, so a
# runtime script gaining such an import still fails the check.
DEV_SCRIPT_IMPORTS_OUTSIDE_IMAGE = {
    "scripts/ab_se_commit_hours.py": {"tests"},
    "scripts/ab_se_trivial_fast_path.py": {"tests"},
    "scripts/ha_testbed_build.py": {"house_sim"},
    "scripts/ha_testbed_check.py": {"house_sim"},
    "scripts/house_sim_archetype_gen.py": {"house_sim"},
    "scripts/validate_tariffs.py": {"tools"},
}

# Shadow-only UI module: may be imported lazily inside an ``is_shadow_mode()`` branch.
LAZY_ONLY = {"ui.shadow_banner"}


def _module_name(rel: str) -> str:
    return rel[: -len(".py")].replace("/", ".")


EXCLUDED_MODULES = {_module_name(f) for f in EXCLUDED_FILES}


def _dockerignore_lines() -> set[str]:
    text = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    return {ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")}


def _shipped_files() -> list[str]:
    out = [f for f in IMAGE_TOP_FILES if (REPO_ROOT / f).is_file()]
    for top in IMAGE_DIRS:
        for path in (REPO_ROOT / top).rglob("*.py"):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if "__pycache__" in rel or rel in EXCLUDED_FILES:
                continue
            out.append(rel)
    return sorted(out)


def _imported_modules(tree: ast.AST) -> list[tuple[str, bool]]:
    """(module, is_module_level) for every import; ``from a import b`` yields a and a.b."""
    found: list[tuple[str, bool]] = []
    top_level = {id(node) for node in getattr(tree, "body", [])}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, id(node) in top_level))
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, id(node) in top_level))
            for alias in node.names:
                found.append((f"{node.module}.{alias.name}", id(node) in top_level))
    return found


def _dockerfile_copied_dirs() -> set[str]:
    """Top-level directories that ``COPY <dir>/ <dir>/`` puts into the image."""
    text = (REPO_ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    dirs: set[str] = set()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "COPY" and parts[1].endswith("/") and parts[1] == parts[2]:
            dirs.add(parts[1].rstrip("/"))
    return dirs


def _local_top_level(module: str) -> str | None:
    """Top-level name of ``module`` when it is a package or module of this repo."""
    top = module.split(".", 1)[0]
    if (REPO_ROOT / top).is_dir() and any((REPO_ROOT / top).glob("*.py")):
        return top
    if (REPO_ROOT / f"{top}.py").is_file():
        return top
    return None


def test_image_dirs_match_dockerfile_copies():
    """IMAGE_DIRS is the list the import checks walk; it must be what the image holds."""
    assert set(IMAGE_DIRS) <= _dockerfile_copied_dirs()


def test_shipped_code_imports_only_packages_in_the_image():
    """A new top-level package must be copied by docker/Dockerfile.

    Seen 2026-12-11: ``setup_assistant/`` was missing in the COPY list, and the
    2.9.0-dev.1 image failed at app start with ``ModuleNotFoundError``.
    """
    shipped_tops = set(_dockerfile_copied_dirs()) | {f[: -len(".py")] for f in IMAGE_TOP_FILES}
    shipped = set(_shipped_files())
    missing: list[str] = []
    for rel in sorted(shipped):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        for module, _module_level in _imported_modules(tree):
            top = _local_top_level(module)
            if top is None or top in shipped_tops:
                continue
            if top in DEV_SCRIPT_IMPORTS_OUTSIDE_IMAGE.get(rel, ()):
                continue
            missing.append(f"{rel}: {module}")
    assert not missing, (
        "Shipped code imports repo packages that docker/Dockerfile does not copy:\n"
        + "\n".join(sorted(set(missing)))
    )


def test_excluded_files_exist_and_are_in_dockerignore():
    ignored = _dockerignore_lines()
    for rel in EXCLUDED_FILES:
        assert (REPO_ROOT / rel).is_file(), rel
        assert rel in ignored, f"{rel} missing in .dockerignore"


def test_push_read_replay_stays_in_image():
    """The live push inbox uses its capture."""
    assert "runtime_store/push_read_replay.py" not in _dockerignore_lines()


def test_shipped_code_does_not_import_excluded_modules():
    violations: list[str] = []
    for rel in _shipped_files():
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        for module, module_level in _imported_modules(tree):
            if module not in EXCLUDED_MODULES:
                continue
            if module in LAZY_ONLY and not module_level:
                continue
            violations.append(f"{rel}: {module}")
    assert not violations, (
        "Shipped code imports modules left out of the release image "
        "(use runtime_store.shadow.hooks):\n" + "\n".join(violations)
    )


_BLOCKER = r"""
import importlib.abc, sys

BLOCKED = set(sys.argv[1].split(","))

class _Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name in BLOCKED:
            raise ModuleNotFoundError(f"No module named {name!r} (stripped image)", name=name)
        return None

sys.meta_path.insert(0, _Blocker())
"""

_PROD_IMPORTS = r"""
import importlib, pkgutil

import config, main  # noqa: E401  (entry points first, like a real start)
import integrations.loxone_structure  # noqa: F401  (loxone_mcp_probe alone is a circular import)

for pkg in ("runtime_store", "integrations", "data", "optimizer", "house_config", "settings", "ehal"):
    mod = importlib.import_module(pkg)
    for info in pkgutil.walk_packages(mod.__path__, pkg + "."):
        if info.name in BLOCKED:
            continue
        importlib.import_module(info.name)

from runtime_store.shadow import hooks
assert hooks.client_available() is False
assert hooks.refuse_shadow_startup_or_exit() == {}
assert hooks.shadow_migration_mode_refusal(None) is None
assert hooks.block_write_if_shadow(backend="x", target="t", value=1) is False
hooks.assert_not_shadow_backend("probe")
assert hooks.lookup_record("loxone:io:x") is None
assert hooks.prepare_shadow_cycle("quarter", optimize_trigger="opt").skipped is False
assert hooks.resolve_next_trigger(None, "quarter", optimize_trigger="opt") == "quarter"
assert hooks.should_invoke_setpoint_writes(silent=False) is True
print("PROD_OK")
"""

_SHADOW_REFUSE = r"""
from runtime_store.shadow import hooks
assert hooks.shadow_migration_mode_refusal(None) == hooks.CLIENT_MISSING_MESSAGE
hooks.refuse_shadow_startup_or_exit()
"""


def _run_stripped(body: str, *, shadow: bool) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("EARNIE_SHADOW", None)
    if shadow:
        env["EARNIE_SHADOW"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-c", _BLOCKER + body, ",".join(sorted(EXCLUDED_MODULES))],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )


def test_prod_imports_and_hooks_work_without_excluded_modules():
    proc = _run_stripped(_PROD_IMPORTS, shadow=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PROD_OK" in proc.stdout


def test_shadow_without_client_refuses_to_start():
    proc = _run_stripped(_SHADOW_REFUSE, shadow=True)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "nicht enthalten" in proc.stdout
