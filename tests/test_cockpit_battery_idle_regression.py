"""Regression: „Energie gerade“ said „gibt 15%“ while the status said the battery is held.

Seen in the Cockpit 2026-12-26: a held battery covers only its own consumption (0,1 kW). The
status sentence takes that as idle, the picture drew it as a discharge with a moving line.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest

from ui import cockpit_hexfield as field
from ui.cockpit_status import PlanSlot, StatusFacts, cockpit_status, with_live_power

_AT = datetime(2026, 12, 26, 13, 0, tzinfo=timezone.utc)
_HELD = PlanSlot(
    start=_AT, price_ct=17.6, feed_in_ct=7.5, pv_kw=2.0, load_kw=3.4, battery_kw=0.0, grid_kw=1.4,
    battery_command="Entladesperre", ev_kw=0.0, heat_kw=0.0,
)
_FACTS = StatusFacts(now=_AT, connected=True, absent=False, no_plan=None, slots=(_HELD,))


def _picture(battery_kw: float, socs: tuple[float, ...] = (15.0,)) -> field.EnergyNow:
    return field.EnergyNow(
        pv_kw=(2.0,), grid_kw=1.3, battery_kw=battery_kw, battery_socs=socs, consumers=(), dark=False,
    )


def _svg(now: field.EnergyNow) -> ElementTree.Element:
    html = field.field_svg(now)
    return ElementTree.fromstring(html[html.index("<svg"):html.index("</svg>") + 6])


def _labels(now: field.EnergyNow) -> list[str]:
    return [t.text for t in _svg(now).iter("text")]


def _moving_lines(now: field.EnergyNow) -> int:
    return sum(1 for p in _svg(now).iter("polyline") if p.get("class"))


@pytest.mark.parametrize("battery_kw", [0.06, 0.08, 0.1, 0.12, 0.5])
def test_picture_and_status_agree_on_a_held_battery(battery_kw):
    power = {"pv": 2.0, "house": 3.3 + battery_kw, "battery": battery_kw, "grid": 1.3}
    rule = cockpit_status(with_live_power(_FACTS, power, ev_kw=None, heat_kw=None)).rule
    gives = "gibt 15%" in _labels(_picture(battery_kw))
    assert (rule, gives) in {("battery_hold", False), ("battery_supplies", True)}


@pytest.mark.parametrize("battery_kw", [0.08, -0.08])
def test_a_battery_with_only_its_own_consumption_waits(battery_kw):
    now, still = _picture(battery_kw), _picture(0.0)
    assert "wartet 15%" in _labels(now)
    assert "Batterie wartet 0,0 kW" in field.alt_text(now)
    assert _moving_lines(now) == _moving_lines(still)
    assert "chx-in" not in field.field_svg(now).split("</style>")[1]
    assert "chx-out" not in field.field_svg(now).split("</style>")[1]
    assert now.rest_kw == pytest.approx(3.3)  # the figures shown still add up


def test_several_idle_batteries_wait_together():
    assert "wartet 0,0 kW" in _labels(replace(_picture(0.08), battery_socs=(15.0, 40.0)))
