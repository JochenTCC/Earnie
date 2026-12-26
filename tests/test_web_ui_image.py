"""The image without Streamlit, Altair, Plotly and pyarrow (``docker/Dockerfile``, ``EARNIE_IMAGE_UI=web``)
and the web UI behind Home Assistant's Ingress."""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from scripts import build_container, ha_addon_smoke, run_streamlit
from ui.web import server

ROOT = Path(__file__).resolve().parents[1]
ADDONS = [ROOT / "packaging" / "homeassistant-addon" / name for name in ("earnie", "earnie_prerelease")]
DEPENDENCIES = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
# Not in the web image: named in docker/image_deps.py, or only brought along by those packages.
LEFT_OUT = (
    "streamlit", "starlette", "plotly", "altair", "pyarrow", "pydeck", "PIL", "narwhals", "jinja2",
    "click", "tornado", "watchdog", "uvicorn", "anyio", "google.protobuf", "packaging",
)


def _image_deps():
    spec = importlib.util.spec_from_file_location("image_deps", ROOT / "docker" / "image_deps.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- dependencies ---


def test_streamlit_image_keeps_all_dependencies() -> None:
    assert _image_deps().image_dependencies(DEPENDENCIES, "streamlit") == DEPENDENCIES


def test_web_image_leaves_out_only_the_streamlit_packages() -> None:
    kept = _image_deps().image_dependencies(DEPENDENCIES, "web")
    assert len(kept) == len(DEPENDENCIES) - 3
    assert not [item for item in kept if re.match(r"streamlit|starlette|plotly|altair", item)]
    tared = next(item for item in kept if item.startswith("earnie-tared"))
    assert tared.startswith("earnie-tared @ https://"), "without the extra that brings Streamlit"


def test_unknown_ui_and_changed_dependencies_are_errors() -> None:
    deps = _image_deps()
    with pytest.raises(ValueError, match="EARNIE_IMAGE_UI"):
        deps.image_dependencies(DEPENDENCIES, "webui")
    with pytest.raises(ValueError, match="image_deps.py"):
        deps.image_dependencies([item for item in DEPENDENCIES if "tared" not in item], "web")


_IMPORT_ALL = """
import importlib, pkgutil, sys
LEFT_OUT = {left_out!r}
class Blocked:
    def find_spec(self, name, path=None, target=None):
        if any(name == item or name.startswith(item + ".") for item in LEFT_OUT):
            raise ModuleNotFoundError(f"not in the web image: {{name}}", name=name)
sys.meta_path.insert(0, Blocked())
{body}
"""
_DAEMON = """
import main, ui.web, scripts.run_web, scripts.container_healthcheck, scripts.bootstrap_runtime
from ui import frontend
frontend.select_web()
for info in pkgutil.iter_modules(ui.web.__path__):
    importlib.import_module("ui.web." + info.name)
"""
_WORKER = """
from ui.web.editor import worker
worker._prepare()
for page in worker.PAGES.values():
    importlib.import_module(page)
"""


@pytest.mark.parametrize("body", [_DAEMON, _WORKER], ids=["daemon", "worker"])
def test_web_ui_runs_without_the_left_out_packages(body) -> None:
    code = _IMPORT_ALL.format(left_out=LEFT_OUT, body=body)
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"},
    )
    assert done.returncode == 0, done.stderr[-2000:]


# --- the browser's Plotly file ---


def test_plotly_file_of_the_image_comes_first(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(server, "STATIC_DIR", tmp_path)
    assert server.plotly_js_path().parts[-2:] == ("package_data", "plotly.min.js")
    (tmp_path / "plotly.min.js").write_text("x", encoding="utf-8")
    assert server.plotly_js_path() == tmp_path / "plotly.min.js"


def test_no_plotly_at_all_is_an_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(server, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(server.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(RuntimeError, match="plotly"):
        server.plotly_js_path()


def test_streamlit_ui_in_the_web_image_is_an_error(monkeypatch, capsys) -> None:
    monkeypatch.setenv("EARNIE_UI", "streamlit")
    monkeypatch.setattr(run_streamlit.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr("runtime_store.dotenv_loader.load_app_dotenv", lambda **_: None)
    assert run_streamlit.main([]) == 1
    assert "enthält kein Streamlit" in capsys.readouterr().out


# --- Home Assistant Ingress ---


@pytest.mark.parametrize(
    ("context", "client", "allowed"),
    [
        ("homeassistant_addon", "172.30.32.2", True),
        ("homeassistant_addon", "172.30.32.1", False),
        ("homeassistant_addon", "192.168.1.20", False),
        ("", "172.30.32.2", False),
    ],
)
def test_public_host_names_only_through_the_supervisor(monkeypatch, context, client, allowed) -> None:
    monkeypatch.setenv("EARNIE_INSTALL_CONTEXT", context)
    handler = server.Handler.__new__(server.Handler)
    handler.headers = {"Host": "abc.ui.nabu.casa"}
    handler.client_address = (client, 40000)
    refused = []
    monkeypatch.setattr(handler, "_error", lambda status, text: refused.append(status))
    assert handler._host_ok() is allowed
    assert refused == ([] if allowed else [403])


def test_web_ui_uses_only_relative_addresses() -> None:
    """Home Assistant serves the page under ``/api/hassio_ingress/<token>/``."""
    for name in ("index.html", "app.js", "editor.js", "style.css"):
        text = (ROOT / "ui" / "web" / "static" / name).read_text(encoding="utf-8")
        assert not re.findall(r"""(?:href=|src=|fetch\(|api\(|url\()["'`]?/(?!/)[^\s]*""", text), name


@pytest.mark.skipif(os.name != "posix", reason="runs the shell script")
@pytest.mark.parametrize("addon", ADDONS, ids=lambda path: path.name)
@pytest.mark.parametrize(("ui", "auto_start"), [("web", "true"), ("web", "false"), ("streamlit", "false")])
def test_add_on_start_of_the_web_ui(addon, ui, auto_start) -> None:
    text = (addon / "run.sh").read_text(encoding="utf-8")
    start = text.index('if [ "${EARNIE_UI:-}" = "web" ]')
    block = text[start : text.index("\nfi\n", start) + 4].replace("exec /bin/sh", "echo START $EARNIE_UI_STREAMLIT_PORT")
    done = subprocess.run(
        ["sh", "-ec", f"AUTO_START_MAIN={auto_start}\n{block}\necho WEITER"],
        env={"PATH": os.environ["PATH"], "EARNIE_UI": ui}, capture_output=True, text=True, check=False,
    )
    if ui == "streamlit":
        assert done.stdout == "WEITER\n", "the Streamlit image starts as before"
    elif auto_start == "false":
        assert done.returncode == 1 and "START" not in done.stdout and "auto_start_main=false" in done.stderr
    else:
        assert "START 8501 docker/entrypoint.sh python -m scripts.run_streamlit" in done.stdout


# --- build and smoke scripts ---


def test_build_script_passes_the_ui_and_never_takes_the_release_tags(monkeypatch, capsys) -> None:
    built = []
    monkeypatch.setattr(build_container, "run_build", built.append)
    assert build_container.main(["--ui", "web"]) == 1
    assert "--tag" in capsys.readouterr().err and not built
    assert build_container.main(["--ui", "web", "--tag", "earnie-web:test"]) == 0
    assert "EARNIE_IMAGE_UI=web" in built[0]
    assert build_container.main(["--tag", "earnie:test"]) == 0
    assert not [item for item in built[1] if "EARNIE_IMAGE_UI" in item]


def test_smoke_test_knows_the_health_address_of_the_web_ui() -> None:
    url = ha_addon_smoke.health_check_url(18501, ha_addon_smoke.WEB_HEALTH_PATH)
    assert ha_addon_smoke._safe_local_health_url(url) == "http://127.0.0.1:18501/app.js"
