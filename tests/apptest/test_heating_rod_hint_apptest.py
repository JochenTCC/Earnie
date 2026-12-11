"""Hauskonfigurator: hint under the heating rod fields (the rod has no fixed consumption)."""
from __future__ import annotations

from streamlit.testing.v1 import AppTest


def _rod_app(with_rod: bool) -> None:
    from ui.house_config_profile_thermal_annual import _render_heating_rod_fields

    parts = [{"id": "heating_rod", "type": "heating_rod", "nominal_power_kw": 3.0}] if with_rod else []
    consumer = {"id": "waermepumpe", "type": "thermal_annual", "parts": parts}
    _render_heating_rod_fields(consumer, 0, session_scope="t")


def _captions(at: AppTest) -> list[str]:
    return [caption.value for caption in at.caption]


def test_hint_is_shown_with_the_rod_checked():
    at = AppTest.from_function(_rod_app, args=(True,), default_timeout=30).run()
    assert not at.exception
    hints = [text for text in _captions(at) if "keinen festen Jahresverbrauch" in text]
    assert len(hints) == 1
    assert "_heating_rod" in hints[0]
    assert "Szenarien-Explorer" in hints[0] and "EHAL-Signale" in hints[0]


def test_no_hint_without_a_rod():
    at = AppTest.from_function(_rod_app, args=(False,), default_timeout=30).run()
    assert not at.exception
    assert not [text for text in _captions(at) if "keinen festen Jahresverbrauch" in text]


def test_checking_the_rod_shows_the_hint():
    at = AppTest.from_function(_rod_app, args=(False,), default_timeout=30).run()
    at.checkbox[0].check().run()
    assert not at.exception
    assert [text for text in _captions(at) if "keinen festen Jahresverbrauch" in text]
