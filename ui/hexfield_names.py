"""Short names for the tiles of the picture „Energie gerade“ (``ui/cockpit_hexfield.py``). Pure.

A tile has room for about twelve characters. Only a name that is too long is changed: first the
words it shares with another name go („PV-Anlage Dach Süd“ / „PV-Anlage Dach Nord“ → „Süd“,
„Nord“), then the end is cut („…“). The full name stands in the legend below the picture.
"""
from __future__ import annotations

import re
from itertools import takewhile
from typing import Sequence

_WORD = re.compile(r"[^\s\-–/+,]+[\s\-–/+,]*")
_SEPARATORS = " -–/+,"
_MIN_CHARS = 3  # less than this does not say what a tile is


def cut(name: str, limit: int) -> str:
    return name if len(name) <= limit else name[: limit - 1].rstrip(_SEPARATORS) + "…"


def _key(word: str) -> str:
    return word.strip(_SEPARATORS).casefold()


def _shared(words: list[str], others: list[list[str]]) -> int:
    """Longest run of words at the start that another, different name begins with too."""
    runs = [
        sum(1 for _ in takewhile(lambda pair: _key(pair[0]) == _key(pair[1]), zip(words, other)))
        for other in others
    ]
    return max(runs, default=0)


def _candidates(name: str, others: Sequence[str], limit: int) -> list[str]:
    """Ways to write ``name``, best first: without shared words, cut, with its end kept."""
    if len(name) <= limit:
        return [name]
    words = _WORD.findall(name)
    rest = [_WORD.findall(other) for other in others if other != name]
    start = min(_shared(words, rest), len(words) - 1)
    end = 0 if start > 0 else min(_shared(words[::-1], [other[::-1] for other in rest]), len(words) - 1)
    parts = [words[n:] for n in range(start, 0, -1)] + [words[:-n] for n in range(end, 0, -1)]
    own = ["".join(part).strip(_SEPARATORS) for part in parts]
    # „Waschmaschine 1“: the number alone says too little, it is kept behind the cut name.
    with_end = [f"{name[: limit - 1 - n]}…{name[-n:]}" for n in range(1, limit - 1)]
    return [*(cut(text, limit) for text in own if len(text) >= _MIN_CHARS), cut(name, limit), *with_end]


def short_names(names: Sequence[str], limits: Sequence[int]) -> tuple[str, ...]:
    """The names as they fit their tiles, ``limits`` in characters; different names stay different."""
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
