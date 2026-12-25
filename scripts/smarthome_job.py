#!/usr/bin/env python3
"""One action of the web page „Smarthome-Backend“ (``ui/web/backend_jobs.py``).

Input: one JSON object on stdin with ``job`` and its fields (never as arguments: other users of
the machine could read a password there). Output: one line of JSON.
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    from ui import frontend

    frontend.select_web()
    from runtime_store.shadow.errors import ConfigReadOnlyError
    from ui.web.request import WebRequest, web_request

    params = json.load(sys.stdin)
    try:
        from ui.web import backend_jobs

        with web_request(WebRequest()):
            answer = backend_jobs.run(params)
    except (ValueError, OSError, KeyError, ConfigReadOnlyError) as exc:
        answer = {"error": str(exc)}
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
