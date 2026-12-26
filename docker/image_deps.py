"""Dependency list of the image: ``python image_deps.py <pyproject.toml> streamlit|web``.

``web`` is the image without Streamlit: what only the Streamlit UI needs stays out, and with it
everything these packages bring along (Altair, pyarrow, pydeck, Pillow, …). Charts are drawn in the
browser; the image then carries ``plotly.min.js`` as a file (``docker/Dockerfile``, stage ``ui-files``).
Stdlib only: it runs in a build stage before anything is installed.
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

UIS = ("streamlit", "web")
# starlette is only pinned because of Streamlit.
STREAMLIT_ONLY = ("streamlit", "starlette", "plotly")
TARED_WITH_UI = "earnie-tared[ui]"


def _name(requirement: str) -> str:
    match = re.match(r"[A-Za-z0-9._-]+", requirement)
    if match is None:
        raise ValueError(f"no package name in dependency {requirement!r}")
    return match.group(0).lower()


def image_dependencies(dependencies: list[str], ui: str) -> list[str]:
    if ui not in UIS:
        raise ValueError(f"EARNIE_IMAGE_UI: {' or '.join(UIS)} expected (got {ui!r}).")
    if ui == "streamlit":
        return list(dependencies)
    missing = set(STREAMLIT_ONLY) - {_name(item) for item in dependencies}
    if missing or not any(item.startswith(TARED_WITH_UI) for item in dependencies):
        raise ValueError(f"pyproject.toml changed, check docker/image_deps.py (missing: {sorted(missing) or TARED_WITH_UI})")
    return [
        item.replace(TARED_WITH_UI, "earnie-tared", 1)
        for item in dependencies
        if _name(item) not in STREAMLIT_ONLY
    ]


def requirement(dependencies: list[str], name: str) -> str:
    return next(item for item in dependencies if _name(item) == name)


def main(argv: list[str]) -> int:
    pyproject, what = argv
    dependencies = tomllib.loads(Path(pyproject).read_text(encoding="utf-8"))["project"]["dependencies"]
    if what == "--plotly":
        print(requirement(dependencies, "plotly"))
    else:
        print("\n".join(image_dependencies(dependencies, what)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
