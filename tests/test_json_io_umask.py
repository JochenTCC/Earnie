"""``_read_umask`` returns the process umask and leaves it unchanged."""
from __future__ import annotations

import os
import sys

import pytest

from settings.json_io import _read_umask


@pytest.mark.skipif(sys.platform == "win32", reason="umask semantics are POSIX")
def test_read_umask_returns_current_and_restores() -> None:
    previous = os.umask(0o022)
    try:
        assert _read_umask() == 0o022
        assert os.umask(0o022) == 0o022
    finally:
        os.umask(previous)


def test_read_umask_leaves_umask_unchanged() -> None:
    before = os.umask(0o027)
    os.umask(before)
    try:
        _read_umask()
        current = os.umask(before)
        assert current == before
    finally:
        os.umask(before)
