"""Regression tests for the packaging findings of the December 2026 review (HA add-on, LoxBerry)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN_SH = ROOT / "packaging" / "homeassistant-addon" / "earnie" / "run.sh"
TEMPLATE = RUN_SH.parent / "nginx" / "ingress.conf.template"
CTL = ROOT / "packaging" / "loxberry" / "bin" / "earnie_ctl.sh"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="runs the shell scripts")


def _shell(script: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", "-c", script], env={**os.environ, **env}, capture_output=True, text=True, check=False
    )


# --- HAOE-11: the add-on copies the old config directory ---


def _migrate(old: Path, new: Path, path: str | None = None) -> subprocess.CompletedProcess:
    text = RUN_SH.read_text(encoding="utf-8")
    functions = re.findall(r"^_(?:copy|migrate)_config\w*\(\) \{\n.*?^\}\n", text, re.S | re.M)
    script = "set -e\n" + "".join(functions) + "_migrate_config_to_addon_config\n"
    env = {"PATH": path} if path else {}
    return _shell(script, OLD_CONFIG_DIR=str(old), NEW_CONFIG_DIR=str(new), **env)


def _stub(directory: Path, name: str, body: str) -> None:
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    (directory / name).chmod(0o755)


def test_haoe11_an_interrupted_copy_is_repeated(tmp_path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    (old / "uploads").mkdir(parents=True)
    files = {"config.json": "{}", "zz_profiles.json": "[1]", ".env": "A=1", "uploads/a.csv": "x"}
    for name, content in files.items():
        (old / name).write_text(content, encoding="utf-8")
    # The add-on is stopped after config.json (alphabetical order) was copied.
    real_cp = "/bin/cp" if Path("/bin/cp").exists() else "/usr/bin/cp"
    _stub(
        tmp_path / "bin",
        "cp",
        f'case "$2" in */.) {real_cp} -a "${{2%.}}config.json" "$3"; exit 1 ;; */zz_*) exit 1 ;; esac\n'
        f'exec {real_cp} "$@"',
    )
    assert _migrate(old, new, f"{tmp_path / 'bin'}:{os.environ['PATH']}").returncode != 0
    assert _migrate(old, new).returncode == 0
    assert {name: (new / name).read_text(encoding="utf-8") for name in files} == files
    assert not old.exists(), "renamed after the complete copy"
    assert not (new / "config.json.part").exists()


# --- HAOE-8: kernel without IPv6 ---


@pytest.mark.parametrize("ipv6", [True, False])
def test_haoe8_nginx_listens_on_ipv6_only_when_the_kernel_has_it(tmp_path, ipv6) -> None:
    text = RUN_SH.read_text(encoding="utf-8")
    code = next(part for part in re.findall(r"<<'PY'\n(.*?)^PY$", text, re.S | re.M) if "NGINX_CONF" in part)
    refuse = "import socket\ndef _refused(*_a):\n    raise OSError(97, 'not supported')\nsocket.socket = _refused\n"
    accept = "import socket\nsocket.socket = lambda *_a: type('S', (), {'close': lambda self: None})()\n"
    out = tmp_path / "nginx.conf"
    env = {"NGINX_TEMPLATE": str(TEMPLATE), "NGINX_CONF": str(out), "INGRESS_ENTRY": "/api/x"}
    code = (accept if ipv6 else refuse) + code
    subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, check=True)
    rendered = out.read_text(encoding="utf-8")
    assert "listen 8501 default_server;" in rendered
    assert ("listen [::]:8501" in rendered) is ipv6


def test_both_addon_channels_use_the_same_start_script() -> None:
    other = RUN_SH.parents[1] / "earnie_prerelease" / "run.sh"
    assert other.read_bytes() == RUN_SH.read_bytes()


# --- HAOE-10: nightly image check on LoxBerry ---


_REPO = "ghcr.io/jochentcc/earnie-energy"
# Stub of the Docker CLI. State files: "container" (reference and image id of the Earnie
# container, absent when stopped), "local" (image id of the tag on disk).
_DOCKER = r"""
echo "docker $*" >> "$S/calls"
case "$1 $2" in
  "inspect -f") [ -f "$S/container" ] && cat "$S/container" || exit 1 ;;
  "image inspect") [ -f "$S/local" ] && [ "$5" = "$REPO:latest" ] && cat "$S/local" || exit 1 ;;
  "image rm") [ ! -f "$S/rm_fails" ] ;;
  "compose pull") [ ! -f "$S/pull_fails" ] ;;
  "compose up") [ -f "$S/up_fails" ] && exit 1; echo "$REPO:latest $NEW" > "$S/container" ;;
esac
"""


def _run_script(tmp_path: Path, source: Path, *args: str, new: str = "sha256:new") -> None:
    _stub(tmp_path / "bin", "docker", _DOCKER)
    _stub(tmp_path / "bin", "systemctl", 'echo "systemctl $*" >> "$S/calls"')
    script = source.read_text(encoding="utf-8").replace("/usr/bin/docker", "docker")
    script = script.replace("/var/lib/earnie", str(tmp_path / "state"))
    script = script.replace("REPLACELBPDATADIR", str(tmp_path)).replace("REPLACELBPCONFIGDIR", str(tmp_path))
    (tmp_path / "docker").mkdir(exist_ok=True)
    copy = tmp_path / source.name
    copy.write_text(script, encoding="utf-8")
    env = {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "S": str(tmp_path), "REPO": _REPO, "NEW": new}
    subprocess.run(["bash", str(copy), *args], env={**os.environ, **env}, check=True)


def _run_ctl(tmp_path: Path, action: str, *, new: str = "sha256:new") -> list[str]:
    """Run the control script against the stub; returns the calls that change something."""
    _run_script(tmp_path, CTL, action, new=new)
    lines = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    return [line for line in lines if "inspect" not in line]


_UPDATE = ["docker compose pull", "docker compose up -d --remove-orphans"]


@pytest.mark.parametrize(("action", "restarts"), [("auto-pull", 0), ("pull", 1)])
def test_haoe10_only_the_manual_pull_restarts_earnie(tmp_path, action, restarts) -> None:
    assert _run_ctl(tmp_path, action) == _UPDATE + ["systemctl restart earnie"] * restarts


# --- LoxBerry: the replaced image is removed, nothing else ---


def test_update_removes_only_the_replaced_earnie_image(tmp_path) -> None:
    (tmp_path / "container").write_text(f"{_REPO}:latest sha256:old\n", encoding="utf-8")
    assert _run_ctl(tmp_path, "auto-pull") == [*_UPDATE, "docker image rm sha256:old"]


def test_update_of_a_stopped_earnie_removes_the_image_it_ran_last(tmp_path) -> None:
    """The local image of the new tag is not the one Earnie ran (channel changed while stopped)."""
    (tmp_path / "container").write_text(f"{_REPO}:latest sha256:old\n", encoding="utf-8")
    assert _run_ctl(tmp_path, "stop") == ["systemctl stop earnie"]
    (tmp_path / "container").unlink()  # compose down
    (tmp_path / "local").write_text("sha256:stale-next\n", encoding="utf-8")
    (tmp_path / "calls").unlink()
    assert _run_ctl(tmp_path, "auto-pull") == [*_UPDATE, "docker image rm sha256:old"]


def test_update_of_a_stopped_earnie_without_a_record_removes_nothing(tmp_path) -> None:
    (tmp_path / "local").write_text("sha256:stale-next\n", encoding="utf-8")
    assert _run_ctl(tmp_path, "auto-pull") == _UPDATE


def test_plugin_upgrade_remembers_the_image_before_it_stops_earnie(tmp_path) -> None:
    (tmp_path / "container").write_text(f"{_REPO}:latest sha256:old\n", encoding="utf-8")
    _run_script(tmp_path, CTL.parents[1] / "preroot.sh")
    (tmp_path / "container").unlink()
    (tmp_path / "calls").unlink()
    assert _run_ctl(tmp_path, "auto-pull") == [*_UPDATE, "docker image rm sha256:old"]


@pytest.mark.parametrize("case", ["unchanged", "failed_start", "foreign_image"])
def test_update_keeps_every_image_without_a_replacement(tmp_path, case) -> None:
    repo = "example.org/other" if case == "foreign_image" else _REPO
    (tmp_path / "container").write_text(f"{repo}:latest sha256:old\n", encoding="utf-8")
    if case == "failed_start":
        (tmp_path / "up_fails").touch()
    new = "sha256:old" if case == "unchanged" else "sha256:new"
    assert _run_ctl(tmp_path, "auto-pull", new=new) == _UPDATE


def test_a_failed_pull_removes_nothing(tmp_path) -> None:
    """Channel changed, download failed: Earnie starts on an older local image of the new tag."""
    (tmp_path / "container").write_text(f"{_REPO}:latest sha256:newer\n", encoding="utf-8")
    (tmp_path / "pull_fails").touch()
    assert _run_ctl(tmp_path, "auto-pull", new="sha256:stale-next") == _UPDATE


def test_a_refused_removal_does_not_stop_the_update(tmp_path) -> None:
    (tmp_path / "container").write_text(f"{_REPO}:latest sha256:old\n", encoding="utf-8")
    (tmp_path / "rm_fails").touch()
    assert _run_ctl(tmp_path, "pull")[-1] == "systemctl restart earnie"


def test_plugin_install_updates_through_the_control_script(tmp_path) -> None:
    """A plugin upgrade pulls a new image too; it must not leave the old one behind."""
    text = (CTL.parents[1] / "postroot.sh").read_text(encoding="utf-8")
    assert 'bash "$PBIN/earnie_ctl.sh" pull' in text
    assert "docker compose pull" not in text
