"""Hexagon field „Energie gerade“: drawing (pure) and the figures behind it."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest

from ui import cockpit_energy_now as energy
from ui import cockpit_hexfield as field
from ui.chart_colors import BRAND_GOLD, BRAND_WHITE
from ui.cockpit_cards import PRICE_HIGH, PRICE_MID, GridPrices
from ui.cockpit_status import StatusFacts

_CAR = field.Consumer(field.KIND_EV, "Golf", 7.4, soc=42.0)
_NOW = field.EnergyNow(
    pv_kw=(0.0,), grid_kw=9.1, battery_kw=-1.3, battery_socs=(38.0,),
    consumers=(_CAR,), dark=True,
)


def _pv_names(count: int) -> tuple[str, ...]:
    return tuple(f"PV {i}" for i in range(1, count + 1))


def _svg(now: field.EnergyNow) -> ElementTree.Element:
    html = field.field_svg(now)
    return ElementTree.fromstring(html[html.index("<svg"):html.index("</svg>") + 6])


def _labels(now: field.EnergyNow) -> list[str]:
    return [t.text for t in _svg(now).iter("text")]


def _label_boxes(now: field.EnergyNow) -> list[tuple[float, float, float, float]]:
    svg = _svg(now)
    rects = [*svg.findall("rect"), *svg.findall("g[@class='chx-t']/rect")]
    return [tuple(float(r.get(k)) for k in ("x", "y", "width", "height")) for r in rects]


def _flows(now: field.EnergyNow) -> dict[str, tuple[str, float]]:
    lines = [p for p in _svg(now).iter("polyline") if p.get("class")]
    return {p.get("points"): (p.get("stroke"), float(p.get("stroke-width"))) for p in lines}


def test_labels_name_devices_and_figures():
    labels = _labels(_NOW)
    assert ["Golf 42%", "7,40 kW"] == labels[-2:]
    assert "Netz" in labels and "9,10 kW" in labels
    assert "lädt 38%" in labels and "1,30 kW" in labels
    assert "400 W" in labels


def test_ev_without_level_has_no_percent_line():
    labels = _labels(replace(_NOW, consumers=(replace(_CAR, soc=None),)))
    assert labels[-2:] == ["Golf", "7,40 kW"]


def test_unmeasured_consumer_stays_with_the_house():
    pump = field.Consumer(field.KIND_HEAT, "Heizung", None)
    now = replace(_NOW, consumers=(_CAR, pump))
    assert "kein Wert" in _labels(now)
    assert now.rest_kw == pytest.approx(0.4)


def _watts(text: str) -> tuple[float, float]:
    match = re.search(r"(\d+)(?:,(\d+))? (k?W)$", text)
    if match is None:
        return 0.0, 0.0
    whole, decimals, unit = match[1], match[2] or "", match[3]
    factor = 1000 if unit == "kW" else 1
    return float(f"{whole}.{decimals or 0}") * factor, 0.5 * factor / 10 ** len(decimals)


def _shown_balance(now: field.EnergyNow) -> float:
    labels = _labels(now)
    figures = [_watts(text)[0] for text in labels]
    signs = {"verkauft": -1, "Netz": 1, "Haus": -1}
    total, sign = 0.0, -1
    for text, figure in zip(labels, figures):
        if text.endswith((" W", " kW")):
            total += sign * figure
        else:
            sign = signs.get(text, sign if text in ("aus", "Pause", "frei", "kein Wert") else -1)
            if text.startswith(("PV", "gibt")):
                sign = 1
    return total


@pytest.mark.parametrize("pv, grid, battery, loads", [
    ((0.24, 0.24), 0.19, 0.0, (0.24,)),
    ((0.14, 0.14, 0.14), 0.14, 0.14, (0.14, None)),
    ((3.26,), -1.75, -0.86, (0.25, 0.04)),
    ((0.0,), 9.14, -1.26, (7.36,)),
    ((1.25,), 0.0, 0.0, (0.15,) * 7),
    ((0.04, 2.346), 0.049, 0.0, (1.114, 0.03)),
    ((0.0,), 0.084, 0.0, (0.052,)),
    ((0.0,), 12.345, -0.847, (11.046, 0.023)),
])
def test_the_figures_shown_add_up_to_zero_but_for_their_rounding(pv, grid, battery, loads):
    tiles = tuple(field.Consumer(field.KIND_DEVICE, f"G{i}", kw) for i, kw in enumerate(loads))
    now = replace(_NOW, pv_kw=pv, pv_names=_pv_names(len(pv)), grid_kw=grid, battery_kw=battery, consumers=tiles)
    rounding = sum(_watts(text)[1] for text in _labels(now))
    assert abs(_shown_balance(now)) <= rounding + 1e-6


@pytest.mark.parametrize("kw, text", [
    (0.0, "0 W"), (0.023, "23 W"), (0.847, "847 W"), (0.9994, "999 W"), (0.9996, "1,00 kW"), (1.0, "1,00 kW"),
    (2.344, "2,34 kW"), (9.994, "9,99 kW"), (9.996, "10,0 kW"), (11.46, "11,5 kW"), (99.96, "100 kW"),
    (-0.847, "847 W"), (-2.344, "2,34 kW"),
])
def test_a_power_has_at_most_three_digits_and_the_fitting_unit(kw, text):
    assert field._power(kw) == text


def test_tiles_sentence_and_alt_text_use_the_same_figures():
    now = replace(_NOW, pv_kw=(1.2345,), grid_kw=-0.4567, battery_kw=0.3333, prices=_PRICES,
                  consumers=(replace(_CAR, kw=0.0567),))
    assert {"1,23 kW", "457 W", "333 W", "57 W", "1,05 kW"} <= set(_labels(now))
    assert "Netz Einspeisung 457 W" in field.alt_text(now) and "(457 W zu" in field.money_text(now)


def test_the_house_never_shows_a_minus():
    """Readings that balance only up to rounding never show a negative house consumption."""
    now = replace(_NOW, grid_kw=0.14, battery_kw=0.14, consumers=(replace(_CAR, kw=0.28),))
    assert now.rest_kw == 0.0 and "Haus 0 W" in field.alt_text(now)


def test_an_estimated_grid_is_marked_and_an_unknown_house_has_no_figure():
    prices = GridPrices(buy_ct=30.0, buy_band=PRICE_MID, sell_ct=8.0, sell_band=PRICE_MID)
    now = replace(_NOW, grid_estimated=True, prices=prices)
    assert "ca. 9,10 kW" in _labels(now) and "Netz Bezug ca. 9,10 kW" in field.alt_text(now)
    assert "ca. 2,73 € pro Stunde (ca. 9,10 kW" in field.money_text(now)
    unknown = replace(_NOW, house_known=False)
    assert "unklar" in _labels(unknown) and "Haus unklar" in field.alt_text(unknown)


def test_free_wallbox():
    free = field.Consumer(field.KIND_WALLBOX, "Wallbox", 0.0)
    assert _labels(replace(_NOW, consumers=(free,)))[-2:] == ["Wallbox", "frei"]


def test_the_ground_grows_with_the_equipment():
    four = tuple(field.Consumer(field.KIND_DEVICE, f"Gerät {i}", 0.1) for i in range(4))
    small, large = _svg(_NOW).get("viewBox").split(), _svg(replace(_NOW, consumers=four)).get("viewBox").split()
    assert float(small[2]) < float(large[2]) and float(small[3]) < float(large[3])


def _centers(pv: int, batteries: int, consumers: int) -> list[tuple[float, float]]:
    house = [(2.0 * i, 0) for i in range(batteries + 1)]
    above = [(2 * c, -1) for c in field.row_columns(pv)]
    return house + above + [(2 * c, row) for c, row in field.consumer_places(consumers)]


@pytest.mark.parametrize("pv", [1, 2, 3])
@pytest.mark.parametrize("batteries", [0, 1, 2])
@pytest.mark.parametrize("consumers", range(6))
def test_the_tiles_of_the_house_touch_without_gaps(pv, batteries, consumers):
    tiles = _centers(pv, batteries, consumers)
    assert len(set(tiles)) == len(tiles)
    reached, todo = set(), [tiles[0]]
    while todo:
        x, row = todo.pop()
        reached.add((x, row))
        near = [(x - 2, row), (x + 2, row), *((x + d, row + r) for d in (-1, 1) for r in (-1, 1))]
        todo += [t for t in near if t in tiles and t not in reached]
    assert reached == set(tiles)


def test_a_bus_piece_carries_the_sum_behind_it():
    five = tuple(field.Consumer(field.KIND_DEVICE, f"G{i}", 1.0) for i in range(5))
    flows = _flows(replace(_NOW, consumers=five))
    assert flows["0,-12 0,43"][1] == 3.5 + 5 * 0.5
    assert flows["0,43 -52,43"][1] == flows["0,43 52,43"][1] == 3.5 + 2 * 0.5
    assert flows["-52,43 -104,43"][1] == flows["-104,43 -156,43"][1] == 4.0
    assert flows["0,43 0,198"][1] == flows["52,43 52,93"][1] == 4.0


def test_the_pv_bus_runs_to_the_house():
    flows = _flows(replace(_NOW, pv_kw=(2.0, 3.0), pv_names=_pv_names(2), grid_kw=-1.0, dark=False))
    assert flows["0,-62 0,-12"] == (BRAND_GOLD, 6.0)
    assert flows["-52,-62 0,-62"][1] == 4.5 and flows["52,-62 0,-62"][1] == 5.0


def test_a_branch_without_power_stays_thin():
    two = (_CAR, field.Consumer(field.KIND_HEAT, "Heizung", None))
    assert not any(points.endswith("52,43 52,93") for points in _flows(replace(_NOW, consumers=two)))


@pytest.mark.parametrize("consumers", range(6))
def test_the_grid_tile_stands_apart(consumers):
    x = field.grid_x(consumers)
    for column, row in [(0.0, 0), *((c, -1) for c in field.row_columns(3)), *field.consumer_places(consumers)]:
        dx, dy = column * field._W - x, row * field._PITCH
        touching = field._W if row == 0 else field._W / 2
        assert dx >= touching + 15 or dy > field._H


def test_junction_dots_only_where_power_branches_off():
    three = (_CAR, field.Consumer(field.KIND_WALLBOX, "Wallbox", 0.0), field.Consumer(field.KIND_POOL, "Pool", 1.0))
    dots = [c for c in _svg(replace(_NOW, consumers=three)).findall("circle")]
    assert {(c.get("cx"), c.get("cy")) for c in dots} == {("0", "43"), ("-52", "43"), ("156", "43")}


def test_no_label_covers_a_bus():
    five = tuple(field.Consumer(field.KIND_DEVICE, "Waschmaschine", 11.0) for _ in range(5))
    now = replace(_NOW, pv_kw=(9.0, 9.0, 9.0), battery_socs=(50.0, 50.0), consumers=five, pv_names=("Dach Süd",) * 3)
    for _x, y, _w, h in _label_boxes(now):
        assert all(bus <= y - 5 or bus >= y + h + 5 for bus in (field._BUS_PV, field._BUS_LOAD))


def test_more_than_five_consumers_are_summed_up():
    many = tuple(field.Consumer(field.KIND_DEVICE, f"G{i}", 1.0 if i != 6 else None) for i in range(7))
    shown = field.shown_consumers(many)
    assert [c.name for c in shown] == ["G0", "G1", "G2", "G3", "Weitere"]
    assert shown[-1].kw == 2.0


def test_line_direction_and_color():
    assert _flows(_NOW)["-124,-12 0,-12"][0] == BRAND_WHITE
    selling = replace(_NOW, pv_kw=(5.0,), grid_kw=-2.0, dark=False)
    assert _flows(selling)["0,-12 -124,-12"][0] == BRAND_GOLD
    assert _flows(selling)["0,-62 0,-12"][0] == BRAND_GOLD


@pytest.mark.parametrize("pv", [1, 2, 3])
@pytest.mark.parametrize("batteries", [0, 1, 2, 3])
@pytest.mark.parametrize("consumers", range(8))
def test_labels_never_overlap_and_stay_inside(pv, batteries, consumers):
    kinds = (field.KIND_EV, field.KIND_WALLBOX, field.KIND_HEAT, field.KIND_POOL, field.KIND_DEVICE)
    now = replace(
        _NOW, prices=_PRICES, cloud_pct=50.0, outdoor_c=-12.0, pv_kw=(10.5,) * pv, grid_kw=-15.2, battery_kw=-11.5, battery_socs=(100.0,) * batteries,
        pv_names=tuple(f"Dachfläche Garage Nr. {i}" for i in range(pv)),
        consumers=tuple(
            field.Consumer(kinds[i % 5], "Wärmepumpe Keller", 11.0, soc=100.0 if i % 5 == 0 else None)
            for i in range(consumers)
        ),
    )
    left, top, width, height = (float(v) for v in _svg(now).get("viewBox").split())
    boxes = _label_boxes(now)
    for x, y, w, h in boxes:
        assert left <= x and x + w <= left + width and top <= y and y + h <= top + height
    for i, (x, y, w, h) in enumerate(boxes):
        for x2, y2, w2, h2 in boxes[i + 1:]:
            assert x + w <= x2 or x2 + w2 <= x or y + h <= y2 or y2 + h2 <= y, (x, y, x2, y2)


@pytest.mark.parametrize("soc, bars", [
    (None, 0), (0.0, 0), (3.0, 1), (29.0, 1), (30.0, 2), (64.0, 3), (96.0, 5), (100.0, 5),
])
def test_battery_bars(soc, bars):
    assert field.battery_bars(soc) == bars


@pytest.mark.parametrize("soc, kw, css", [
    (64.0, -2.0, "chx-in"), (64.0, 2.0, "chx-out"), (64.0, 0.0, None), (None, -2.0, None),
    (100.0, -2.0, "chx-out"),
])
def test_one_bar_flashes_while_power_flows(soc, kw, css):
    groups = _svg(replace(_NOW, battery_socs=(soc,), battery_kw=kw)).iter("g")
    assert [g.get("class") for g in groups if g.get("class")] == ([css] if css else [])


def test_no_bar_flashes_when_only_the_sum_of_two_batteries_is_known():
    two = _svg(replace(_NOW, battery_socs=(64.0, 20.0), battery_kw=-2.0))
    assert not [g for g in two.iter("g") if g.get("class")]


_PRICES = GridPrices(buy_ct=34.0, buy_band=PRICE_HIGH, sell_ct=8.0, sell_band=PRICE_MID)


@pytest.mark.parametrize("grid_kw, line, sentence", [
    (2.0, "−68 ct/h", "Bezug kostet gerade 68 ct pro Stunde (2,00 kW zu 34,0 ct/kWh)."),
    (12.0, "−4,08 €/h", "Bezug kostet gerade 4,08 € pro Stunde (12,0 kW zu 34,0 ct/kWh)."),
    (-0.5, "+4,0 ct/h", "Einspeisung bringt gerade 4,0 ct pro Stunde (500 W zu 8,0 ct/kWh)."),
])
def test_the_grid_shows_what_it_costs_or_earns(grid_kw, line, sentence):
    now = replace(_NOW, grid_kw=grid_kw, prices=_PRICES)
    labels = _labels(now)
    assert line in labels and "→ 34,0 ct" in labels and "← 8,0 ct" in labels
    assert field.money_text(now) == sentence


def test_negative_prices_turn_cost_and_earning_around():
    prices = replace(_PRICES, buy_ct=-5.0, sell_ct=-3.0)
    assert field.money_text(replace(_NOW, grid_kw=2.0, prices=prices)).startswith("Bezug bringt gerade 10 ct")
    assert field.money_text(replace(_NOW, grid_kw=-2.0, prices=prices)).startswith("Einspeisung kostet gerade 6,0 ct")


def test_a_price_of_zero_keeps_the_usual_word():
    """A price of 0 ct keeps the usual wording for feed-in and draw."""
    prices = replace(_PRICES, buy_ct=0.0, sell_ct=0.0)
    selling, buying = (replace(_NOW, grid_kw=kw, prices=prices) for kw in (-2.0, 2.0))
    assert field.money_text(selling).startswith("Einspeisung bringt gerade 0,0 ct")
    assert field.money_text(buying).startswith("Bezug kostet gerade 0,0 ct")
    assert "+0,0 ct/h" in _labels(selling)


@pytest.mark.parametrize("change", [
    {"prices": None}, {"grid_kw": 0.0, "prices": _PRICES},
    {"grid_kw": -2.0, "prices": replace(_PRICES, sell_ct=None)},
])
def test_no_amount_without_a_price_or_without_power(change):
    now = replace(_NOW, **change)
    assert field.money_text(now) is None
    assert not [label for label in _labels(now) if label.endswith("/h")]


@pytest.mark.parametrize("pv", [1, 2, 3])
@pytest.mark.parametrize("consumers", [0, 2, 5])
def test_price_tags_overlap_no_other_label(pv, consumers):
    tiles = tuple(field.Consumer(field.KIND_DEVICE, "Waschmaschine", 11.0) for _ in range(consumers))
    prices = replace(_PRICES, buy_ct=-134.5, sell_ct=-12.5)
    now = replace(_NOW, pv_kw=(10.5,) * pv, pv_names=_pv_names(pv), consumers=tiles, prices=prices, grid_kw=11.5)
    left = float(_svg(now).get("viewBox").split()[0])
    boxes = _label_boxes(now)
    assert min(x for x, *_ in boxes) >= left
    for i, (x, y, w, h) in enumerate(boxes):
        for x2, y2, w2, h2 in boxes[i + 1:]:
            assert x + w <= x2 or x2 + w2 <= x or y + h <= y2 or y2 + h2 <= y, (x, y, x2, y2)


@pytest.mark.parametrize("cloud, kind", [
    (None, field.SKY_UNKNOWN), (0.0, field.SKY_CLEAR), (24.0, field.SKY_CLEAR),
    (25.0, field.SKY_PARTLY), (79.0, field.SKY_PARTLY), (80.0, field.SKY_OVERCAST), (100.0, field.SKY_OVERCAST),
])
def test_sky_kind(cloud, kind):
    assert field.sky_kind(cloud) == kind


@pytest.mark.parametrize("dark, light", [(False, field._SUN_SHAPE), (True, field._MOON_SHAPE)])
def test_the_sky_shows_the_forecast(dark, light):
    def shapes(cloud: float | None) -> list[str]:
        svg = _svg(replace(_NOW, dark=dark, cloud_pct=cloud, pv_kw=(0.0,)))
        return [p.get("d") for p in svg.iter("path") if p.get("transform")]

    assert shapes(None) == [light] and shapes(10.0) == [light]
    assert shapes(50.0) == [light, field._CLOUD_SHAPE]
    assert shapes(95.0) == [field._CLOUD_SHAPE] * 2


@pytest.mark.parametrize("celsius, text", [(-3.4, "−3 °C"), (-0.4, "0 °C"), (21.6, "22 °C")])
@pytest.mark.parametrize("measured, source", [(True, "gemessen"), (False, "laut Prognose")])
def test_the_sky_carries_the_outdoor_temperature(celsius, text, measured, source):
    now = replace(_NOW, outdoor_c=celsius, outdoor_measured=measured)
    assert text in _labels(now) and f"draußen {text}" in field.alt_text(now)
    assert f"Außentemperatur {source}" in [t.text for t in _svg(now).iter("title")]


def test_without_an_outdoor_temperature_nothing_is_shown():
    assert "°C" not in field.field_svg(_NOW)


@pytest.mark.parametrize("measured, shown", [(3.0, (3.0, True)), (None, (7.0, False))])
def test_the_measured_outdoor_temperature_goes_before_the_forecast(measured, shown):
    facts = StatusFacts(
        now=datetime(2026, 12, 27, 12, tzinfo=timezone.utc), connected=True, absent=False, no_plan=None,
        slots=(), cloud_pct=40.0, outdoor_c=7.0,
    )
    now = energy.with_weather(replace(_NOW, outdoor_c=measured, outdoor_measured=measured is not None), facts)
    assert (now.outdoor_c, now.outdoor_measured) == shown and now.cloud_pct == 40.0


def test_names_are_escaped():
    html = field.field_svg(replace(_NOW, consumers=(field.Consumer(field.KIND_DEVICE, "<b>&", 1.0),)))
    assert "<b>" not in html
    assert not re.search(r"&(?!\w+;|#)", html)


# --- figures


@pytest.mark.parametrize("plugged, kind", [
    (True, field.KIND_EV), (None, field.KIND_EV), (False, field.KIND_WALLBOX),
])
def test_only_a_known_unplugged_car_frees_the_wallbox(plugged, kind):
    assert energy.ev_tile("Golf", 0.0, (plugged, 50.0, 40.0)).kind == kind


_EVS = [{"id": "a", "name": "Golf", "type": "ev"}, {"id": "b", "name": "Zoe", "type": "ev"}]
_LIVES = {"a": (True, 60.0, 40.0), "b": (False, 30.0, 40.0)}


def test_changing_cars_get_one_tile_per_wallbox():
    rows = [{"wallbox_id": "w1", "status": "assigned", "ev_id": "a"}]
    tiles = energy.consumer_tiles(_EVS, {"a": 3.7}, _LIVES, dynamic_ids={"a", "b"}, wallbox_rows=rows)
    assert tiles == (field.Consumer(field.KIND_EV, "Golf", 3.7, soc=60.0),)
    rows = [{"wallbox_id": "w1", "status": "free"}]
    tiles = energy.consumer_tiles(_EVS, {}, _LIVES, dynamic_ids={"a", "b"}, wallbox_rows=rows)
    assert [t.kind for t in tiles] == [field.KIND_WALLBOX]
    rows = [{"wallbox_id": "w1", "status": "plugged_unknown"}]
    tiles = energy.consumer_tiles(_EVS, {}, _LIVES, dynamic_ids={"a", "b"}, wallbox_rows=rows)
    assert (tiles[0].kind, tiles[0].kw) == (field.KIND_EV, None)


def test_without_an_assignment_file_the_cars_stand_for_themselves():
    tiles = energy.consumer_tiles(_EVS, {}, _LIVES, dynamic_ids={"a", "b"}, wallbox_rows=None)
    assert [t.kind for t in tiles] == [field.KIND_EV, field.KIND_WALLBOX]


def test_a_consumer_without_reading_has_no_figure():
    washer = {"id": "washer", "name": "Waschmaschine", "type": "generic"}
    (tile,) = energy.consumer_tiles([washer], {}, {}, dynamic_ids=set(), wallbox_rows=None)
    assert tile == field.Consumer(field.KIND_DEVICE, "Waschmaschine", None)


def test_a_heated_pool_is_no_second_heating():
    """A heated pool is shown as pool, not as a second heating."""
    spa = {"id": "pool_swimspa", "name": "SwimSpa", "daily_target_source": "thermal_annual"}
    heating = {"id": "wp", "name": "Wärmepumpe", "daily_target_source": "thermal_annual"}
    tiles = energy.consumer_tiles([spa, heating], {}, {}, dynamic_ids=set(), wallbox_rows=None)
    assert [(t.kind, t.name) for t in tiles] == [(field.KIND_HEAT, "Wärmepumpe"), (field.KIND_POOL, "SwimSpa")]


@pytest.mark.parametrize("total, fields, expected", [
    (5.0, [3.0, 2.0], (3.0, 2.0)),
    (5.0, None, (5.0,)),
    (5.0, [3.0, 1.0], (5.0,)),
    (4.0, [1.0, 1.0, 1.0, 1.0], (4.0,)),
    (5.0, [5.0], (5.0,)),
    (4.8, [3.0, 2.0], (2.88, 1.92)),
    (0.0, [0.0, 0.0], (0.0, 0.0)),
])
def test_pv_fields_only_when_they_add_up(total, fields, expected):
    assert energy.pv_figures(total, fields) == pytest.approx(expected)
