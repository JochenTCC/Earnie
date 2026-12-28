"""Subprocess of ``tests/test_web_ui_poc.py``: one planning cycle, then the answers of the web UI.

    python -m tests.web_ui_payload_runner <web|package> <runtime dir> <out file>

``web``: with the recorder of ``ui/web/figure.py``, as in the daemon. ``package``: the same
code with the real Streamlit and Plotly packages, as in the Streamlit process.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from tests import early_start_runner

FROZEN = datetime.fromisoformat("2026-10-15T12:00:00+02:00")
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile"


def _write_history(runtime: Path, entry: dict) -> None:
    """Three days of log entries with changing PV, SoC and gaps (every 17th slot missing)."""
    with (runtime / "optimization_history.jsonl").open("w", encoding="utf-8") as file:
        for index in range(3 * 96, -1, -1):
            if index % 17 == 5:
                continue
            slot = FROZEN - timedelta(minutes=15 * index)
            pv = max(0.0, 3.0 - abs(slot.hour - 12) * 0.7)
            snapshot = {**(entry.get("consumption_snapshot") or {}), "pv_kw": pv}
            row = {
                **entry,
                "written_at": slot.isoformat(),
                "written_at_utc": (slot - slot.utcoffset()).replace(tzinfo=None).isoformat() + "+00:00",
                "soc_percent": 20.0 + index % 60,
                "consumption_snapshot": snapshot,
            }
            file.write(json.dumps(row) + "\n")


def main() -> None:
    mode, runtime, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    if mode == "web":
        from ui import frontend

        frontend.select_web()
    capture = early_start_runner.run(runtime, FROZEN, None)
    rules = early_start_runner.ROOT / "share/config/deviation_rules.example.json"
    shutil.copyfile(rules, runtime / "_config" / "deviation_rules.json")
    _write_history(runtime, capture["history"])

    import time_machine

    from ui import s2_viewport
    from ui.chart_account_view import ANCHOR_NOW
    from ui.web import backend, backup, devices, ehal_com, payload, service, shell
    from ui.web.figure import plain
    from ui.web.request import WebRequest, web_request

    answers = {}
    with time_machine.travel(FROZEN + timedelta(minutes=1), tick=False), web_request(WebRequest()):
        for device, agent in (("desktop", ""), ("phone", PHONE)):
            s2_viewport._request_user_agent = lambda agent=agent: agent
            calls = {
                "meta": lambda: {**shell.meta(), "boot": None},  # differs per process
                "notices": shell.notices,
                "cockpit_page": payload.cockpit_page,
                "cockpit_live": payload.cockpit_live,
                "cockpit_savings": lambda: payload.cockpit_savings({}),
                "devices": devices.page,
                "service": service.page,
                "backup": backup.page,
                "backend": backend.page,
                "ehal": ehal_com.page,
                "ehal_live": ehal_com.live,
                "monitor_live": payload.monitor_live,
                "now": lambda: payload.monitor_charts({}),
                "anchor_now": lambda: payload.monitor_charts({"anchor": ANCHOR_NOW}),
                "back": lambda: payload.monitor_charts({"go": "back"}),
                "forward": lambda: payload.monitor_charts({"go": "forward"}),
            }
            answers |= {f"{device}/{name}": plain(call()) for name, call in calls.items()}
    out.write_text(json.dumps({
        "answers": answers,
        "packages": sorted({m.split(".")[0] for m in sys.modules} & {"streamlit", "plotly"}),
    }).replace(json.dumps(str(runtime))[1:-1], "<runtime>"), encoding="utf-8")


if __name__ == "__main__":
    main()
