"""The daemon process (``main.py``) never imports Streamlit or Plotly.

They cost it about 35 MB for nothing. Until 2026-12-21 the first planning cycle loaded both:
``data/cons_data_house_profile.py`` imported ``ui.house_config_io``, whose sibling
``ui/house_config_csv_io.py`` imports Streamlit.

Two guards: a real cycle in a fresh process, and a walk over the import statements of every
module the daemon can reach, which also covers branches the cycle does not take (Home
Assistant, Loxone, the startup checks).
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from collections import deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI_PACKAGES = frozenset({"streamlit", "plotly"})

# Functions with a Streamlit import behind ``is_cloud_demo()`` (online demo: only the UI process).
_CLOUD_DEMO_ONLY = "runtime_store.cloud_demo"
# Web UI (POC, off by default): shares modules with the Streamlit pages, whose rendering functions
# import Streamlit but never run in the daemon. ``ui/web/request.py`` raises if one does, and
# ``tests/test_web_ui_poc.py`` checks ``sys.modules`` after every answer.
_WEB_UI = "ui.web.server"
_NOT_FOLLOWED = frozenset({_CLOUD_DEMO_ONLY, _WEB_UI})

_CYCLE_SCRIPT = """
import json, sys
from datetime import datetime
from pathlib import Path
from tests import early_start_runner

runtime, frozen, out = Path(sys.argv[1]), datetime.fromisoformat(sys.argv[2]), Path(sys.argv[3])
capture = early_start_runner.run(runtime, frozen, None)
out.write_text(json.dumps({
    "ui_modules": sorted(m for m in sys.modules if m.split(".")[0] in ("streamlit", "plotly")),
    "milp_calls": len(capture["milp_calls"]),
    "writes": len(capture["writes"]),
    "main_loaded": "main" in sys.modules,
}), encoding="utf-8")
"""


def test_planning_cycle_in_a_fresh_process_loads_no_streamlit_or_plotly(tmp_path):
    # ImportError: Windows Smart App Control may block time-machine's native extension.
    pytest.importorskip("time_machine", exc_type=ImportError)
    runtime, out = tmp_path / "runtime", tmp_path / "modules.json"
    runtime.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _CYCLE_SCRIPT, str(runtime), "2026-10-15T12:00:00+02:00", str(out)],
        cwd=ROOT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["main_loaded"]
    assert result["milp_calls"], "the cycle did not plan"
    assert result["writes"], "the cycle wrote no setpoints"
    assert result["ui_modules"] == []


def _module_file(name: str) -> Path | None:
    path = ROOT.joinpath(*name.split("."))
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _is_type_checking(node: ast.AST) -> bool:
    return isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test)


def _imported_names(name: str, path: Path) -> set[str]:
    """Absolute names of all import statements of a module, also those inside functions."""
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    names: set[str] = set()
    pending: list[ast.AST] = [ast.parse(path.read_text(encoding="utf-8-sig"))]
    while pending:
        node = pending.pop()
        if _is_type_checking(node):
            pending += node.orelse
            continue
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parents = package.split(".")[: len(package.split(".")) - node.level + 1]
                base = ".".join([*parents, *([base] if base else [])])
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
        pending += ast.iter_child_nodes(node)
    return names


def _with_parents(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[: i + 1]) for i in range(len(parts))]


def _daemon_import_graph() -> dict[str, str | None]:
    """Every project module reachable from ``main`` -> the module that imports it."""
    importer: dict[str, str | None] = {"main": None}
    queue = deque(["main"])
    while queue:
        name = queue.popleft()
        if name in _NOT_FOLLOWED:
            continue
        for imported in _imported_names(name, _module_file(name)):
            for target in _with_parents(imported):
                if target not in importer and _module_file(target) is not None:
                    importer[target] = name
                    queue.append(target)
    return importer


def test_no_import_statement_reachable_from_main_names_streamlit_or_plotly():
    importer = _daemon_import_graph()
    # Sanity: the walk follows imports inside functions into the cycle and the startup checks.
    assert {"live_cycle.prepare", "scripts.startup_checks", "integrations.ha_adapter"} <= set(importer)
    offenders = []
    for name in sorted(set(importer) - _NOT_FOLLOWED):
        packages = {i.split(".")[0] for i in _imported_names(name, _module_file(name))}
        if packages & UI_PACKAGES:
            chain, step = [name], importer[name]
            while step is not None:
                chain.append(step)
                step = importer[step]
            offenders.append(" <- ".join(chain))
    assert offenders == []
