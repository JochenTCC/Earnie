"""Public docs stay free of method docs (rule ``.claude/rules/docs-separation.md``)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FORWARDING_PAGES = {
    "docs/dev/done/price-forecast-renewables.md",
    "docs/dev/done/quarter-hour-slots.md",
}
OLD_FOLDER = "docs/" + "dev/"
HISTORY = (
    ".github/release-notes/",
    ".claude/rules/docs-separation.md",
    "tests/test_docs_separation.py",
)
PUBLIC_ROOT_PAGES = ("README.md", "DEVELOPER.md", "CONTRIBUTING.md")
USER_FOLDERS = ("docs/user-manual", "docs/einrichtung", "docs/konfiguration", "docs/ui")
MODULE_PATH = re.compile(
    r"(?<![\w/])(?:data|ehal|house_config|house_sim|integrations|optimizer|runtime_store|settings|simulation|ui)"
    r"/[\w/]+\.py\b"
)
TEST_PATH = re.compile(r"\btests/[\w/]+\.py\b")
LINK = re.compile(r"\]\(([^)\s]+)\)")


def _public_pages() -> list[Path]:
    pages = [ROOT / name for name in PUBLIC_ROOT_PAGES]
    return pages + sorted((ROOT / "docs").rglob("*.md"))


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _repo_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if result.returncode != 0:
        pytest.skip("no git checkout")
    return result.stdout.splitlines()


def test_old_method_folder_holds_only_forwarding_pages():
    found = {_rel(path) for path in (ROOT / "docs" / "dev").rglob("*") if path.is_file()}
    assert found == FORWARDING_PAGES


def test_no_repo_file_refers_to_the_old_method_folder():
    hits = []
    for name in _repo_files():
        path = ROOT / name
        if name.startswith(HISTORY) or not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if any(OLD_FOLDER in line for line in text.splitlines()):
            hits.append(name)
    assert hits == []


def test_public_pages_do_not_link_outside_the_repository_folder():
    hits = []
    for page in _public_pages():
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if re.match(r"[a-z]+:|#", target):
                continue
            resolved = (page.parent / target.split("#")[0]).resolve()
            if not resolved.is_relative_to(ROOT):
                hits.append(f"{_rel(page)}: {target}")
    assert hits == []


def test_relative_links_of_public_pages_resolve():
    missing = []
    for page in _public_pages():
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if re.match(r"[a-z]+:|#", target):
                continue
            if not (page.parent / target.split("#")[0]).exists():
                missing.append(f"{_rel(page)}: {target}")
    assert missing == []


def test_user_pages_name_no_source_modules():
    hits = []
    for folder in USER_FOLDERS:
        for page in sorted((ROOT / folder).rglob("*.md")):
            for match in MODULE_PATH.finditer(page.read_text(encoding="utf-8")):
                hits.append(f"{_rel(page)}: {match.group(0)}")
    assert hits == []


def test_backlog_entries_name_no_modules_or_tests():
    hits = []
    for page in sorted((ROOT / "backlog").glob("*.md")):
        text = page.read_text(encoding="utf-8")
        for pattern in (MODULE_PATH, TEST_PATH):
            hits += [f"{_rel(page)}: {match.group(0)}" for match in pattern.finditer(text)]
    assert hits == []


def test_relative_links_of_the_backlog_resolve():
    missing = []
    for page in [*sorted((ROOT / "backlog").glob("*.md")), ROOT / "ROADMAP.md"]:
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if not re.match(r"[a-z]+:|#", target) and not (page.parent / target.split("#")[0]).exists():
                missing.append(f"{_rel(page)}: {target}")
    assert missing == []
