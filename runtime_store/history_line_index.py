"""Index of the history JSONL lines: instant and byte position, without the parsed entries.

The history (active file plus 12 monthly archives) grows to several 100 MB a year. Readers
need a few days of it, so only the position of each line stays in memory (about 17 bytes);
:mod:`runtime_store.optimization_history` parses the lines of the asked window.
"""
from __future__ import annotations

import os
from array import array
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

# Result of reading one line: (sort instant as Unix time, line has a clear instant).
LineTime = tuple[float, bool]
LineTimeReader = Callable[[bytes, str, int], "LineTime | None"]

_PROBE_BYTES = 256
_TAIL_BLOCK_BYTES = 256 * 1024


@dataclass(frozen=True)
class LineRef:
    """Position of one history line."""

    sort_time: float
    path: str
    file_id: tuple[int, int]
    offset: int


def file_identity(stat: os.stat_result) -> tuple[int, int]:
    return (stat.st_dev, stat.st_ino)


@dataclass
class _FileIndex:
    path: str
    file_id: tuple[int, int]
    size: int = 0
    mtime_ns: int = 0
    # End of the last complete line; a line without its newline is read again next time.
    complete_end: int = 0
    line_count: int = 0
    head: bytes = b""
    tail: bytes = b""
    times: array = field(default_factory=lambda: array("d"))
    offsets: array = field(default_factory=lambda: array("q"))
    clear: bytearray = field(default_factory=bytearray)

    def select(self, start: float, end: float, *, clear_only: bool) -> Iterator[LineRef]:
        for sort_time, offset, clear in zip(self.times, self.offsets, self.clear, strict=True):
            if start <= sort_time < end and (clear or not clear_only):
                yield LineRef(sort_time, self.path, self.file_id, offset)

    def extend(self, handle, read_time: LineTimeReader) -> None:
        """Index the lines from ``complete_end`` to the end of the open file."""
        while self.offsets and self.offsets[-1] >= self.complete_end:
            self.times.pop()
            self.offsets.pop()
            self.clear.pop()
        handle.seek(self.complete_end)
        offset = self.complete_end
        line_no = self.line_count
        for line in handle:
            line_no += 1
            complete = line.endswith(b"\n")
            # A half-written last line is no error: the daemon is writing it right now.
            line_time = read_time(line, self.path, line_no if complete else 0)
            if line_time is not None:
                self.times.append(line_time[0])
                self.clear.append(line_time[1])
                self.offsets.append(offset)
            offset += len(line)
            if complete:
                self.complete_end = offset
                self.line_count = line_no
        self.head = _probe(handle, 0)
        self.tail = _probe(handle, max(0, self.complete_end - _PROBE_BYTES))

    def is_continued_by(self, handle, stat: os.stat_result) -> bool:
        """True when the open file still starts with everything indexed so far.

        The same size counts as well: a backup or virus scanner changes only the mtime.
        """
        if file_identity(stat) != self.file_id or stat.st_size < self.size:
            return False
        tail_start = max(0, self.complete_end - _PROBE_BYTES)
        return (
            _probe(handle, 0)[: len(self.head)] == self.head
            and _probe(handle, tail_start)[: self.complete_end - tail_start]
            == self.tail[: self.complete_end - tail_start]
        )


def _probe(handle, offset: int) -> bytes:
    handle.seek(offset)
    return handle.read(_PROBE_BYTES)


class HistoryLineIndex:
    """Line positions of the history files; :meth:`refresh` reads only what is new."""

    def __init__(self, read_time: LineTimeReader, generation: int = 0) -> None:
        self._read_time = read_time
        self._files: dict[str, _FileIndex] = {}
        #: Rises when known lines may have changed (file rotated, removed or rewritten).
        self.generation = generation

    def refresh(self, paths: list[str]) -> None:
        for path in [known for known in self._files if known not in paths]:
            del self._files[path]
            self.generation += 1
        for path in paths:
            self._refresh_file(path)

    def _refresh_file(self, path: str) -> None:
        known = self._files.get(path)
        try:
            stat = os.stat(path)
            unchanged = (
                known is not None
                and known.file_id == file_identity(stat)
                and (known.size, known.mtime_ns) == (stat.st_size, stat.st_mtime_ns)
            )
            if unchanged:
                return
            with open(path, "rb") as handle:
                stat = os.fstat(handle.fileno())
                if known is None or not known.is_continued_by(handle, stat):
                    known = _FileIndex(path, file_identity(stat))
                    self.generation += 1
                if stat.st_size != known.size:
                    known.extend(handle, self._read_time)
        except FileNotFoundError:
            # Rotated away between listing and reading: the file is gone, not unreadable.
            if self._files.pop(path, None) is not None:
                self.generation += 1
            return
        known.size = stat.st_size
        known.mtime_ns = stat.st_mtime_ns
        self._files[path] = known

    def select(self, start: float, end: float, *, clear_only: bool) -> list[LineRef]:
        """Lines with ``start <= sort time < end``, oldest first."""
        refs = [
            ref
            for file_index in self._files.values()
            for ref in file_index.select(start, end, clear_only=clear_only)
        ]
        return sorted(refs, key=lambda ref: ref.sort_time)

    def earliest(self) -> float | None:
        """Sort time of the oldest line."""
        return min((min(f.times) for f in self._files.values() if f.times), default=None)


def iter_lines_from_end(path: str) -> Iterator[bytes]:
    """Lines of a file, last one first, read in blocks from the end."""
    with open(path, "rb") as handle:
        position = handle.seek(0, os.SEEK_END)
        rest = b""
        while position > 0:
            step = min(_TAIL_BLOCK_BYTES, position)
            position -= step
            handle.seek(position)
            lines = (handle.read(step) + rest).split(b"\n")
            rest = lines[0]
            yield from reversed(lines[1:])
        yield rest
