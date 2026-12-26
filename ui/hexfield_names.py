"""Short names for the tiles of the picture „Energie gerade“; pure."""
from __future__ import annotations

import re
from itertools import takewhile
from typing import Sequence

_WORD = re.compile(r"[^\s\-–/+,]+[\s\-–/+,]*")
_SEPARATORS = " -–/+,"
_MIN_CHARS = 3


def cut(name: str, limit: int) -> str:
    return name if len(name) <= limit else name[: limit - 1].rstrip(_SEPARATORS) + "…"


def _key(word: str) -> str:
    return word.strip(_SEPARATORS).casefold()


def _shared(words: list[str], others: list[list[str]]) -> int:
    runs = [
        sum(1 for _ in takewhile(lambda pair: _key(pair[0]) == _key(pair[1]), zip(words, other)))
        for other in others
    ]
    return max(runs, default=0)


def _candidates(name: str, others: Sequence[str], limit: int) -> list[str]:
    if len(name) <= limit:
        return [name]
    words = _WORD.findall(name)
    rest = [_WORD.findall(other) for other in others if other != name]
    start = min(_shared(words, rest), len(words) - 1)
    end = 0 if start > 0 else min(_shared(words[::-1], [other[::-1] for other in rest]), len(words) - 1)
    parts = [words[n:] for n in range(start, 0, -1)] + [words[:-n] for n in range(end, 0, -1)]
    own = ["".join(part).strip(_SEPARATORS) for part in parts]
    with_end = [f"{name[: limit - 1 - n]}…{name[-n:]}" for n in range(1, limit - 1)]
    return [*(cut(text, limit) for text in own if len(text) >= _MIN_CHARS), cut(name, limit), *with_end]


def short_names(names: Sequence[str], limits: Sequence[int]) -> tuple[str, ...]:
    """The names shortened to ``limits`` characters, kept distinct where possible."""
    ways = [_candidates(name, names, limit) for name, limit in zip(names, limits, strict=True)]
    while True:
        meaning: dict[str, set[str]] = {}
        for name, way in zip(names, ways):
            meaning.setdefault(way[0], set()).add(name)
        unclear = [way for way in ways if len(meaning[way[0]]) > 1 and len(way) > 1]
        if not unclear:
            return tuple(way[0] for way in ways)
        for way in unclear:
            way.pop(0)
