"""Group „Heizung“: hint that the building data are entered once and that the heating system
is the „Haus Wärme“ consumer; the button creates it when missing and opens its form.

Fixture house ``test_home``: „Heizung betrachten“ on, „Haus Wärme“ consumer ``wp`` at index 0.
"""
from __future__ import annotations

from tests.apptest.test_house_thermal_apptest import (  # noqa: F401 — autouse fixture
    _KEY_PREFIX,
    _TIMEOUT_S,
    _new_session,
    _room_for_baseload,
    _set_switch,
)
from tests.apptest.helpers import assert_clean
from ui.house_config_heating_hint import CREATE_LABEL, GOTO_LABEL, HINT_TEXT, MISSING_TEXT

_BUTTON = f"{_KEY_PREFIX}house_heating_goto_consumer"


def _heating_group(at):
    return next(e for e in at.expander if e.key == "house_profile_group_heating")


def _heating_expanders(at) -> list:
    return [
        e
        for e in at.expander
        if "_consumer_expander_" in str(e.key or "") and str(e.key).endswith("_thermal_annual")
    ]


def _click(at, key: str):
    at.button(key=key).click().run(timeout=_TIMEOUT_S)
    assert_clean(at)
    assert not at.error, [e.value for e in at.error]
    return at


def test_hint_in_heating_group_and_button_opens_the_existing_heating_consumer() -> None:
    at = _new_session()
    group = _heating_group(at)
    assert HINT_TEXT in [i.value for i in group.info]
    assert MISSING_TEXT not in [w.value for w in group.warning]
    assert at.button(key=_BUTTON).label == GOTO_LABEL
    (wp,) = _heating_expanders(at)
    assert not wp.proto.expanded
    _click(at, _BUTTON)
    (wp,) = _heating_expanders(at)
    assert wp.proto.expanded


def test_button_creates_the_heating_consumer_when_missing() -> None:
    at = _new_session()
    _click(at, f"{_KEY_PREFIX}hc_g0_remove_0")
    assert not _heating_expanders(at)
    group = _heating_group(at)
    assert MISSING_TEXT in [w.value for w in group.warning]
    button_key = next(b.key for b in at.button if b.key.endswith("house_heating_goto_consumer"))
    assert at.button(key=button_key).label == CREATE_LABEL
    _click(at, button_key)
    (created,) = _heating_expanders(at)
    assert created.proto.expanded
    assert "Haus Wärme" in created.label
    assert at.button(key=button_key).label == GOTO_LABEL
    assert MISSING_TEXT not in [w.value for w in _heating_group(at).warning]


def test_no_hint_with_heating_off() -> None:
    at = _set_switch(_new_session(), False)
    assert HINT_TEXT not in [i.value for i in _heating_group(at).info]
    assert not [b for b in at.button if b.key.endswith("house_heating_goto_consumer")]
