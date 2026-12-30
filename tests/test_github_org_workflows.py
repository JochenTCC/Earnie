"""Workflows after the move of the public repositories to the organisation Earnie-HEMS."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts import bump_ha_addon, report_repo_stats

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
GHCR_LOGIN = re.compile(r"registry: ghcr\.io\n(?P<body>(?: {10}.*\n)+)")
GHCR_WORKFLOWS = {"release-publish.yml": 3, "ha-addon-publish.yml": 1, "qemu-image-smoke.yml": 1}
TOKEN_WORKFLOWS = ("release-publish.yml", "ha-addon-publish.yml")


def _text(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(("name", "logins"), GHCR_WORKFLOWS.items())
def test_ghcr_login_uses_the_account_of_the_token(name, logins):
    bodies = [m.group("body") for m in GHCR_LOGIN.finditer(_text(name))]
    assert len(bodies) == logins
    for body in bodies:
        assert "username: JochenTCC\n" in body
        assert "password: ${{ secrets.GHCR_TOKEN }}\n" in body


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_workflows_name_no_repository_of_the_old_owner(path):
    assert "JochenTCC/" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", TOKEN_WORKFLOWS)
def test_addon_token_is_checked_before_anything_is_changed(name):
    text = _text(name).split("\n  publish_ha_addon:\n", 1)[1]
    check = text.index("Check HA add-on publish token can push")
    assert text.index("ref: main") < check < text.index("python -m scripts.bump_ha_addon")
    assert check < text.index("git commit")
    if name == "ha-addon-publish.yml":
        assert check < text.index("docker buildx build")
    assert "for REPO in Earnie-HEMS/Earnie Earnie-HEMS/ha-addon-earnie; do" in text
    assert "git push --dry-run" in text


def test_traffic_collection_fails_on_an_api_error():
    text = _text("raw-collect.yml")
    assert "secrets.GH_REPO_STATS_TOKEN_ORG" in text
    assert "curl" not in text
    assert text.count("gh api ") == 2


def test_script_urls_point_to_the_organisation():
    assert bump_ha_addon.EARNIE_RELEASE_URL.startswith("https://github.com/Earnie-HEMS/Earnie/")
    assert "/Earnie-HEMS/repo-stats-public/" in report_repo_stats.DEFAULT_URL
