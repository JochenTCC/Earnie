"""Exit codes of ``scripts/run_backtesting.py``: 0 done, 1 crash, 2 aborted, 130 cancelled."""
from __future__ import annotations

import sys

EXIT_ABORTED = 2


def aborted_exit(exc: SystemExit) -> SystemExit:
    """Map a ``SystemExit`` with non-zero code or message to ``EXIT_ABORTED``; 0 / None stays."""
    code = exc.code
    if code is None or code == 0:
        return exc
    if not isinstance(code, int):
        print(code, file=sys.stderr, flush=True)
    return SystemExit(EXIT_ABORTED)
