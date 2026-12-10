"""Ratchet: no function gets over cognitive complexity 15 that is not already in the baseline.

docs/dev/complexity-gate-15.md § 3.1. Fix a failure by splitting the function to <= 15;
after a split, drop the stale entry with
``python -m scripts.check_cognitive_complexity --update-baseline`` (``--allow-moves`` for
a function moved to another file). Never raise a baseline value by hand.
"""

from __future__ import annotations

import pytest

from scripts import check_cognitive_complexity as cc


def test_no_new_or_grown_function_over_15():
    # ImportError: Windows Smart App Control may block complexipy's native extension
    # (same as test_check_cognitive_complexity); CI runs it in the SonarCloud workflow.
    pytest.importorskip("complexipy", exc_type=ImportError)
    current = cc.over_limit_map(cc.measure(cc.scope_files([])))
    problems = cc.ratchet_violations(current, cc.read_baseline())
    assert not problems, "\n".join(problems)
