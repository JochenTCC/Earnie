#!/usr/bin/env python3
"""Consumption data and profiles from the house profile, for ``ui/web/consumption.py``.

Output: one line of JSON, ``{"done": true}`` or ``{"error": <German text>}``.
"""
from __future__ import annotations

import json


def main() -> int:
    from runtime_store.dotenv_loader import load_app_dotenv
    from ui import frontend

    load_app_dotenv(override=True)
    frontend.select_web()
    from ui.cons_data_refresh import regenerate_consumption_baseline

    try:
        regenerate_consumption_baseline()
        answer = {"done": True}
    except (ValueError, OSError, RuntimeError) as exc:
        answer = {"error": f"Generierung fehlgeschlagen: {exc}"}
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
