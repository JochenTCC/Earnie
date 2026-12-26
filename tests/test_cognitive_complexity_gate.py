"""Quality gate: no function in scope over cognitive complexity 15 (SonarCloud python:S3776).

internal doc complexity-gate-15: since wave 3 (2026-12-11) every function is <= 15, so the
former baseline ratchet is reduced to this check. Fix a failure by splitting the function;
there are no exceptions and no suppression comments. Only files known to git are measured.
"""

from __future__ import annotations

import pytest

from scripts import check_cognitive_complexity as cc


def test_no_function_over_15():
    # ImportError: Windows Smart App Control may block complexipy's native extension
    # (same as test_check_cognitive_complexity); CI runs it in the SonarCloud workflow.
    pytest.importorskip("complexipy", exc_type=ImportError)
    files = cc.scope_files([])
    # A broken scope (wrong cwd, exclusions matching everything) must not pass vacuously.
    assert len(files) > 500, f"only {len(files)} files in scope"
    over = [f for f in cc.measure(files) if f.complexity > cc.DEFAULT_MAX]
    assert not over, "\n".join(f"{f.complexity}  {f.path}:{f.line}  {f.name}" for f in over)
