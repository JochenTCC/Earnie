"""Quality gate: cognitive complexity at most 15 (SonarCloud python:S3776); internal doc complexity-gate-15."""

from __future__ import annotations

import pytest

from scripts import check_cognitive_complexity as cc


def test_no_function_over_15():
    pytest.importorskip("complexipy", exc_type=ImportError)
    files = cc.scope_files([])
    assert len(files) > 500, f"only {len(files)} files in scope"
    over = [f for f in cc.measure(files) if f.complexity > cc.DEFAULT_MAX]
    assert not over, "\n".join(f"{f.complexity}  {f.path}:{f.line}  {f.name}" for f in over)
