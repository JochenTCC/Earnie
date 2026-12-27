"""Append one line to a JSONL log, also after a cut-off write."""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def append_jsonl_line(path: str | os.PathLike[str], line: str) -> None:
    """Append ``line`` with LF; an unterminated last line is closed first."""
    data = line.encode("utf-8") + b"\n"
    with open(path, "a+b") as handle:
        if handle.seek(0, os.SEEK_END) > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                logger.warning("%s: letzte Zeile unvollständig (Stromausfall?), neue Zeile begonnen.", path)
                data = b"\n" + data
        handle.write(data)
