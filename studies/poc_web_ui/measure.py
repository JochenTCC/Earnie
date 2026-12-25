"""Memory of the variants with open windows, Cockpit (savings open) and Monitor.

    python -m studies.poc_web_ui.measure <lab dir> <work dir> [variant ...]

The variants run one after the other, each on its own copy of the lab. Side by side they would
share library pages and every one would look too small. Per variant: start the daemon (and
Streamlit), let the first cycle end, measure, open both windows, request ``CYCLES`` further
planning cycles, measure while the windows are open. Prints one JSON line per variant.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from studies.poc_web_ui.lab import PUSH_TOKEN, environment, push_values
from studies.poc_web_ui.memory import memory_mb

ROOT = Path(__file__).resolve().parents[2]
CYCLES = 3
CYCLE_GAP_S = 10
BOTH = ("cockpit", "monitor")
# variant: (web UI in the daemon, Streamlit process, open pages, extra environment)
VARIANTS = {
    "daemon": (False, False, (), {}),
    "streamlit": (False, True, BOTH, {}),
    "streamlit-cockpit": (False, True, ("cockpit",), {}),
    "web": (True, False, BOTH, {}),
    "web-cockpit": (True, False, ("cockpit",), {}),
    # Cockpit and Monitor in the browser, Streamlit still running for the other pages, unused.
    "web+idle-streamlit": (True, True, BOTH, {}),
    "web-no-trim": (True, False, BOTH, {"EARNIE_LAB_NO_TRIM": "1"}),
    "web-cockpit-no-pyarrow": (True, False, ("cockpit",), {"EARNIE_LAB_NO_PYARROW": "1"}),
}
# The pusher runs without the project's libraries, so that it shares nothing with the daemon.
_PUSHER = """
import sys, time, urllib.request
base, token, values = sys.argv[1], sys.argv[2], [a.split("=") for a in sys.argv[3:]]
while True:
    for name, value in values:
        try:
            request = urllib.request.Request(f"{base}/ehal/telemetry/{name}/{value}", headers={"X-Earnie-Token": token})
            urllib.request.urlopen(request, timeout=5).close()
        except OSError:
            pass
    time.sleep(10)
"""


def _wait(url: str, *, seconds: float = 60) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            urllib.request.urlopen(url, timeout=5).read()
            return
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)


def _cycles(lab: Path) -> int:
    path = lab / "runtime" / "cycle_stats.jsonl"
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _wait_cycles(lab: Path, count: int) -> None:
    end = time.monotonic() + 90
    while _cycles(lab) < count:
        if time.monotonic() > end:
            raise TimeoutError(f"{lab.name}: cycle {count} did not end.")
        time.sleep(0.3)


def measure(variant: str, source: Path, work: Path, number: int) -> dict:
    web, streamlit, pages, extra = VARIANTS[variant]
    lab = work / variant
    shutil.copytree(source, lab, ignore=shutil.ignore_patterns("main.lock", "main.pid"))
    ui_port, ehal_port, web_port = (base + 10 * number for base in (19001, 19002, 19003))
    config = lab / "config" / "config.json"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        re.sub(r"\b18541\b", str(ehal_port), re.sub(r"\b18501\b", str(ui_port), text)), encoding="utf-8"
    )
    env = {**os.environ, **environment(lab), **extra}
    if web:
        env["EARNIE_WEB_UI_PORT"] = str(web_port)
    processes: dict[str, subprocess.Popen] = {}

    def start(name: str, *command: str, **changes: str) -> None:
        log = (lab / f"{name}.out").open("w", encoding="utf-8")
        processes[name] = subprocess.Popen(
            command, cwd=ROOT, env={**env, **changes}, stdout=log, stderr=subprocess.STDOUT
        )

    def sizes() -> dict:
        return {name: memory_mb(processes[name].pid) for name in ("daemon", "ui") if name in processes}

    done = _cycles(lab)
    try:
        start("push", sys.executable, "-S", "-c", _PUSHER, f"http://127.0.0.1:{ehal_port}", PUSH_TOKEN, *push_values(lab))
        start("daemon", sys.executable, "main.py")
        if streamlit:
            start(
                "ui", sys.executable, "-m", "scripts.run_streamlit", "--", "--server.headless", "true",
                "--server.fileWatcherType", "none", "--browser.gatherUsageStats", "false",
            )
            _wait(f"http://localhost:{ui_port}/_stcore/health")
        _wait_cycles(lab, done + 1)
        time.sleep(5)
        result = {"variant": variant, "before": sizes()}
        windows = None
        if pages:
            urls = (
                [f"http://localhost:{web_port}/#{page}" for page in pages] if web
                else [f"http://localhost:{ui_port}/{page}" for page in pages]
            )
            seconds = CYCLES * CYCLE_GAP_S + 15
            windows = subprocess.Popen(
                ["node", str(ROOT / "studies/poc_web_ui/windows.js"), str(seconds), *urls],
                stdout=subprocess.PIPE, text=True,
            )
            if windows.stdout.readline().strip() != "ready":
                raise RuntimeError(f"{variant}: the windows did not open.")
        for index in range(CYCLES):
            urllib.request.urlopen(
                urllib.request.Request(f"http://localhost:{ehal_port}/ehal/loxone/request_optimize", method="POST")
            )
            time.sleep(CYCLE_GAP_S)
            _wait_cycles(lab, done + 2 + index)
        result["after"] = sizes()
        lines = (lab / "runtime" / "cycle_stats.jsonl").read_text(encoding="utf-8").splitlines()
        result["cycle_s"] = [json.loads(line).get("duration_sec") for line in lines[done:]]
        if windows is not None and windows.wait():
            raise RuntimeError(f"{variant}: errors in the browser.")
        return result
    finally:
        for process in processes.values():
            process.terminate()
        for process in processes.values():
            process.wait()


def main() -> None:
    source, work = Path(sys.argv[1]), Path(sys.argv[2])
    names = sys.argv[3:] or list(VARIANTS)
    for number, name in enumerate(names):
        print(json.dumps(measure(name, source, work, number)), flush=True)


if __name__ == "__main__":
    main()
