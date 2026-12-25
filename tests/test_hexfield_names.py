"""Names on the tiles of „Energie gerade“: shortened only when too long, full names in the legend."""
from __future__ import annotations

from dataclasses import replace
from xml.etree import ElementTree

import pytest

from ui import cockpit_energy_now as energy
from ui import cockpit_hexfield as field
from ui.hexfield_names import short_names

_NOW = field.EnergyNow(
    pv_kw=(2.0, 1.0), grid_kw=0.0, battery_kw=0.0, battery_socs=(50.0,), consumers=(), dark=False,
    pv_names=("Dach Süd", "Dach Nord"),
)


def _svg(now: field.EnergyNow) -> ElementTree.Element:
    html = field.field_svg(now)
    return ElementTree.fromstring(html[html.index("<svg"):html.index("</svg>") + 6])


def _labels(now: field.EnergyNow) -> list[str]:
    return [t.text for t in _svg(now).iter("text")]


@pytest.mark.parametrize("names, expected", [
    (("Dach Süd", "Dach Nord"), ("Dach Süd", "Dach Nord")),  # they fit: nothing changes
    (("PV-Anlage Dach Süd", "PV-Anlage Dach Nord"), ("Süd", "Nord")),
    (("Pool / SwimSpa", "Pool-Filter"), ("SwimSpa", "Pool-Filter")),  # only the long one
    (("Südseite Dachfläche", "Nordseite Dachfläche"), ("Südseite", "Nordseite")),
    (("Waschmaschine 1", "Waschmaschine 2"), ("Waschmasch…1", "Waschmasch…2")),
    (("Geschirrspüler", "TV"), ("Geschirrspü…", "TV")),
    (("Wärmepumpe Heizen+WW",), ("Wärmepumpe…",)),
    (("Photovoltaik Garage", "Photovoltaik Garage"), ("Photovoltai…", "Photovoltai…")),
    (("---------------",), ("…",)),
    # a short word at the start is not repeated at the end
    (("TV Wohnzimmer", "PC Wohnzimmer"), ("TV Wohnzimm…", "PC Wohnzimm…")),
    (("WP Heizstab Keller", "Boiler Heizstab Keller"), ("WP Heizstab", "Boiler")),
    # different names stay different
    (("Klimaanlage Büro oben", "Klimaanlage Büro unten", "Klimaanlage Bad oben", "Klimaanlage Bad unten"),
     ("Büro oben", "Büro unten", "Bad oben", "Bad unten")),
    (("Waschmaschine1", "Waschmaschine2"), ("Waschmasch…1", "Waschmasch…2")),
    (("Geräte Garage", "Garage"), ("Geräte", "Garage")),
    (("PV-Anlage Garage", "PV-Anlage Dach", "Garage"), ("Anlage Gara…", "Dach", "Garage")),
    ((), ()),
])
def test_short_names(names, expected):
    short = short_names(names, [12] * len(names))
    assert short == expected
    assert all(len(name) <= 12 for name in short)


def test_pv_fields_carry_their_names():
    assert {"Dach Süd", "Dach Nord"} <= set(_labels(_NOW))
    assert field.name_legend(_NOW) is None


def test_the_legend_and_the_tooltip_give_the_full_name():
    now = replace(_NOW, pv_names=("PV-Anlage Dach Süd", "PV-Anlage Dach Nord"))
    assert {"Süd", "Nord"} <= set(_labels(now))
    assert field.name_legend(now) == "Süd = PV-Anlage Dach Süd · Nord = PV-Anlage Dach Nord"
    assert "PV-Anlage Dach Süd" in [t.text for t in _svg(now).iter("title")]


def test_the_total_alone_stays_pv():
    assert "PV" in _labels(replace(_NOW, pv_kw=(3.0,), pv_names=()))


def test_a_car_keeps_its_charge_level():
    car = field.Consumer(field.KIND_EV, "Volkswagen Golf", 7.4, soc=100.0)
    now = replace(_NOW, consumers=(car,))
    assert "Volksw… 100%" in _labels(now)
    assert field.name_legend(now) == "Volksw… = Volkswagen Golf"


def test_batteries_have_their_name_as_tooltip_and_several_stand_in_the_legend():
    one = replace(_NOW, battery_names=("15 kWh Speicher",))
    assert "15 kWh Speicher" in [t.text for t in _svg(one).iter("title")]
    assert field.name_legend(one) is None
    two = replace(_NOW, battery_socs=(50.0, 60.0), battery_names=("Keller", "Garage"))
    assert field.name_legend(two) == "Batterien von links: Keller, Garage"


@pytest.mark.parametrize("total, names", [(3.0, ("Dach Süd", "Dach Nord")), (9.0, ())])
def test_live_names_come_with_the_split_only(monkeypatch, total, names):
    """Fields that do not add up to the total are one tile, without a field's name."""
    monkeypatch.setattr(energy, "_pv_fields", lambda: [("Dach Süd", 2.0), ("Dach Nord", 1.0)])
    monkeypatch.setattr(energy, "_dynamic_ev_ids", set)
    monkeypatch.setattr(energy, "_battery_socs", lambda: (50.0,))
    monkeypatch.setattr(energy, "_battery_names", lambda: ("Speicher",))
    monkeypatch.setattr(energy, "_measured_kw", dict)
    monkeypatch.setattr(energy, "_sun_is_down", lambda: False)
    monkeypatch.setattr("ui.sankey._sankey_breakdown_consumers", list)
    now = energy.energy_now({"pv": total, "grid": 0.0, "battery": 0.0, "house": total}, {})
    assert now.pv_names == names and len(now.pv_kw) == max(1, len(names))
    assert field.field_svg(now)


def test_pv_names_are_read_with_their_values(monkeypatch):
    components = {
        "inverters": [{"id": "wr", "label": "WR", "type": "hybrid", "ac_connection": "grid"}],
        "pv_systems": [
            {"id": "sued", "label": "Dach Süd", "inverter_id": "wr"},
            {"id": "nord", "label": "Dach Nord", "inverter_id": "wr"},
            {"id": "balkon", "label": "Balkon", "inverter_id": "insel"},
        ],
    }
    from ehal.pv_fields import pv_field

    live = {pv_field(i, "sens_pv_production_active"): w for i, w in (("sued", 2000.0), ("nord", -5.0))}
    monkeypatch.setattr("integrations.pv_attribution.load_components_for_attribution", lambda: components)
    monkeypatch.setattr(
        "integrations.pv_attribution.grid_tied_inverters_with_pv", lambda inverters, _pv: inverters,
    )
    monkeypatch.setattr("integrations.ehal_live.collect_scoped_pv_live_w", lambda: live)
    assert energy._pv_fields() == [("Dach Süd", 2.0), ("Dach Nord", 0.0)]
    live.popitem()
    assert energy._pv_fields() is None
