"""Return freed memory of the process to the system (glibc)."""
from __future__ import annotations

import ctypes
import gc
import logging
import sys

logger = logging.getLogger(__name__)


def release_free_memory() -> bool:
    """Garbage-collect and ``malloc_trim(0)``; ``False`` outside Linux or without ``malloc_trim``."""
    if not sys.platform.startswith("linux"):
        return False
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None)
    if trim is None:
        return False
    gc.collect()
    trim(0)
    return True
