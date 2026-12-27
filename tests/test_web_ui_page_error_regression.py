"""Regression: the web UI lost the error of a page as soon as any other request succeeded (EHAL-Com, 2026-12-26)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "ui" / "web" / "static" / "app.js"

_BROWSER = """
const elements = {};
const $ = (id) => (elements[id] ??= { hidden: true, innerHTML: '' });
const markdown = (text) => text;
const state = { busy: new Set(), failed: new Map(), page: 'ehal' };
let broken = true;
const fetch = async (path) => (path === 'page' && broken
  ? { ok: false, json: async () => ({ error: 'Interner Fehler' }) }
  : { ok: true, json: async () => ({}) });
const seen = () => Object.values(elements).filter((e) => !e.hidden).map((e) => e.innerHTML);
"""
_STEPS = """
(async () => {
  const page = () => api('page'), live = () => api('live'), out = [];
  await run(page); out.push(seen());
  await run(live); out.push(seen());
  broken = false; await run(page); out.push(seen());
  console.log(JSON.stringify(out));
})();
"""


def _function(name: str) -> str:
    match = re.search(rf"^(?:async )?function {name}\(.*?^\}}$", APP_JS.read_text(encoding="utf-8"), re.S | re.M)
    assert match, name
    return match.group()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_error_of_a_page_stays_until_the_page_loads() -> None:
    script = "\n".join([_BROWSER, *map(_function, ("show", "api", "run")), _STEPS])
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [["Interner Fehler"], ["Interner Fehler"], []]
