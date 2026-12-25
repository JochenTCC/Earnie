"""Run a script in a process of its own: bytes in, one line of JSON out."""
from __future__ import annotations

import json
import logging
import subprocess
import sys
from typing import Any

from runtime_store.main_daemon import project_root

logger = logging.getLogger(__name__)


def run_script(module: str, payload: bytes, *, timeout_sec: int, name: str) -> dict[str, Any]:
    """Raises ``ValueError`` with the text for the user when the script reports an error."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", module],
            input=payload, capture_output=True, cwd=project_root(), timeout=timeout_sec, check=False,
        )
    except subprocess.TimeoutExpired:
        # Without the cause: it holds the input, and that can be a password.
        raise ValueError(f"{name} hat nach {timeout_sec} s nicht geantwortet.") from None
    lines = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if done.returncode != 0 or not lines:
        logger.error("%s failed: %s", module, done.stderr.decode("utf-8", errors="replace")[-4000:])
        raise ValueError(f"{name} ist abgebrochen, Details stehen im Log.")
    answer = json.loads(lines[-1])
    if "error" in answer:
        raise ValueError(answer["error"])
    return answer
