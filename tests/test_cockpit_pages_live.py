"""Cockpit pages: EV plug state and battery source (review risks)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ui.cockpit_status import StatusFacts
from ui.pages import page_home

NOW = datetime(2026, 12, 14, 13, 0, tzinfo=timezone(timedelta(hours=1)))


def _facts() -> StatusFacts:
    return StatusFacts(now=NOW, connected=True, absent=False, no_plan=None, slots=())


def test_every_ev_unplugged_marks_the_facts():
    lives = {"a": (False, 50.0, 40.0), "b": (False, None, None)}
    assert page_home.with_plugs(_facts(), lives).ev_unplugged is True


def test_one_plugged_or_unknown_ev_does_not_mark_the_facts():
    assert page_home.with_plugs(_facts(), {"a": (False, 1, 1), "b": (True, 1, 1)}).ev_unplugged is False
    assert page_home.with_plugs(_facts(), {"a": (None, None, None)}).ev_unplugged is False
    assert page_home.with_plugs(_facts(), {}).ev_unplugged is False


def test_battery_card_follows_the_live_scenario(monkeypatch):
    """Review risk: the battery card followed the component list; a battery there that the
    live scenario does not use showed „Ladestand nicht lesbar“ and a battery row."""
    import config

    monkeypatch.delenv("EARNIE_COCKPIT_DEMO", raising=False)
    monkeypatch.setattr(config, "get_batteries", lambda: [{"id": "b1", "type": "house"}])
    monkeypatch.setattr(config, "get_resolved_runtime_settings", lambda: {"_planning_batteries": []})
    assert page_home._has_house_battery() is False
    monkeypatch.setattr(
        config, "get_resolved_runtime_settings", lambda: {"_planning_batteries": [{"id": "b1"}]}
    )
    assert page_home._has_house_battery() is True


def test_battery_soc_is_the_planning_battery(monkeypatch):
    """Fix review: with two house batteries the card read the first of the component list,
    not the one the live scenario plans with."""
    import config
    from integrations import ehal_live

    monkeypatch.delenv("EARNIE_COCKPIT_DEMO", raising=False)
    monkeypatch.setattr(ehal_live, "read_ess_soc_by_id", lambda: {"b1": 30.0, "b2": 70.0})
    monkeypatch.setattr(
        config, "get_resolved_runtime_settings", lambda: {"_planning_batteries": [{"id": "b2"}]}
    )
    assert page_home.battery_soc() == 70.0


def test_battery_soc_missing_for_the_planning_battery_is_unknown(monkeypatch):
    import config
    from integrations import ehal_live

    monkeypatch.delenv("EARNIE_COCKPIT_DEMO", raising=False)
    monkeypatch.setattr(ehal_live, "read_ess_soc_by_id", lambda: {"b1": 30.0})
    monkeypatch.setattr(
        config, "get_resolved_runtime_settings", lambda: {"_planning_batteries": [{"id": "b2"}]}
    )
    assert page_home.battery_soc() is None
