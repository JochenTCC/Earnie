"""UI help texts describe quarter-hour planning, not hourly zones (doc review 2.8)."""
from __future__ import annotations

import pytest

from ui import history_navigation


@pytest.mark.parametrize("span", ["full", "segment"])
def test_s2_zone_help_neutral_zone_is_plan_from_now(monkeypatch, span):
    monkeypatch.setattr(history_navigation, "get_s2_span", lambda: span)
    text = history_navigation.s2_zone_help_text()
    assert "aktuelle Stunde" not in text
    assert "neutral = Plan ab Jetzt" in text
