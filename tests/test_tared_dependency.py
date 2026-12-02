# tests/test_tared_dependency.py
"""Earnie-TarEd P0: the tariff library is installed and its licence travels with it."""

from __future__ import annotations

import re
import tomllib
from importlib import metadata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pinned_tag() -> str:
    deps = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    tared = [d for d in deps if re.match(r"earnie-tared(\[[^\]]*\])? @", d)]
    assert len(tared) == 1, f"expected one tared pin in pyproject.toml, got {tared}"
    match = re.search(r"/archive/refs/tags/v(?P<version>[^/]+)\.zip$", tared[0])
    assert match, f"tared must be pinned to a tag archive: {tared[0]}"
    return match["version"]


def test_import_tared():
    import tared

    assert tared.__version__


def test_installed_tared_matches_pin():
    # An editable sibling checkout (pip install -e ../Earnie-TarEd) may be ahead of the pin, never behind.
    pinned = tuple(int(p) for p in _pinned_tag().split("."))
    installed = metadata.version("earnie-tared")
    installed_parts = tuple(int(p) for p in re.findall(r"\d+", installed)[:3])
    assert installed_parts >= pinned, f"installed tared {installed} is older than the pin {_pinned_tag()}"


def test_tared_ships_license_and_notice():
    files = {Path(f.name).name for f in metadata.files("earnie-tared") or ()}
    assert {"LICENSE", "NOTICE"} <= files, f"tared distribution lacks LICENSE/NOTICE: {sorted(files)}"
