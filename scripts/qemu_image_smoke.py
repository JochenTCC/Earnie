#!/usr/bin/env python3
"""Import and tiny HiGHS smoke test, run inside a container image.

python -m scripts.qemu_image_smoke
"""
from __future__ import annotations

import sys


def _check_imports() -> None:
    import numpy  # noqa: F401
    import pandas  # noqa: F401
    import pyarrow  # noqa: F401
    import highspy  # noqa: F401
    import streamlit  # noqa: F401
    import optimizer  # noqa: F401
    import runtime_store  # noqa: F401
    print("imports: ok (numpy, pandas, pyarrow, highspy, streamlit, optimizer, runtime_store)")


def _small_highs_solve() -> None:
    import highspy

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.addVar(0.0, 1.0)
    h.changeColCost(0, 1.0)
    h.run()
    status = h.getModelStatus()
    optimal = getattr(highspy.HighsModelStatus, "kOptimal", 7)
    if status != optimal:
        raise RuntimeError(f"HiGHS smoke failed: model status={status!r}")
    print("highs: ok (trivial LP)")


def main() -> int:
    _check_imports()
    _small_highs_solve()
    print("qemu_image_smoke: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
