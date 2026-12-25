"""Give memory that the cycle freed back to the system (Raspberry Pi with little RAM)."""
from __future__ import annotations

import ctypes
import gc
import logging
import sys

logger = logging.getLogger(__name__)


def release_free_memory() -> bool:
    """``malloc_trim(0)`` after a garbage collection; ``False`` where the C library has none.

    glibc keeps freed memory of the cycle until the next one; the UI in the same container can
    use it meanwhile (about 25 MB measured, 50 MB for a large house).
    """
    if not sys.platform.startswith("linux"):
        return False
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None)
    if trim is None:  # musl
        return False
    gc.collect()
    trim(0)
    return True
