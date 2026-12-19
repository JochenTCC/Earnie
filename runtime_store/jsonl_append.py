"""Append one line to a JSONL log, also after a write that a power loss cut off."""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def append_jsonl_line(path: str | os.PathLike[str], line: str) -> None:
    """Append ``line`` with its LF; a last line without line end is closed first.

    A power loss can leave half an entry or a run of NUL bytes at the end of the file.
    Appended directly behind that, the next valid entry would be unreadable as well.
    """
    data = line.encode("utf-8") + b"\n"
    with open(path, "a+b") as handle:
        if handle.seek(0, os.SEEK_END) > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                logger.warning("%s: letzte Zeile unvollständig (Stromausfall?), neue Zeile begonnen.", path)
                data = b"\n" + data
        handle.write(data)
