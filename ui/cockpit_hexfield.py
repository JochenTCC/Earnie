"""„Energie gerade“ as a picture: a field of hexagons in the style of an old video game.

The house stands on a honeycomb without gaps: PV on top, house and batteries in the middle,
consumers below (a second row from the fourth on). The public grid does not belong to the
house, so its tile stands apart. The PV fields share one bus to the house, the consumers
another; it branches off to every device and each piece carries the sum of what lies behind
it. Lines run from the source to the sink, thicker with more power, in the colour of the main
source.
``field_svg`` is pure: ``EnergyNow`` in, SVG markup out, no Streamlit;
``ui/cockpit_energy_now.py`` collects the figures.

A device without a reading keeps its tile with „kein Wert“ and a thin line; its power is part
of the house then. No figure is estimated here.

The figures shown add up to 0 (sources minus loads): the house has no meter of its own, so its
figure is what remains of the others as they are shown, rounded to 0.1 kW. A battery with no more
than its own consumption counts as idle (0), with the threshold of the status sentence.

Tiles carry the user's names, shortened where needed (``ui/hexfield_names.py``); ``name_legend``
gives the full names of the shortened ones.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from html import escape

from ui.chart_colors import (
    BRAND_GOLD,
    BRAND_GOLD_DARK,
    BRAND_GREEN,
    BRAND_LIME,
    BRAND_SLATE,
    BRAND_WHITE,
    COCKPIT_PRICE_HIGH,
    COCKPIT_PRICE_LOW,
    COCKPIT_PRICE_MID,
)
from ui.cockpit_cards import PRICE_HIGH, PRICE_LOW, PRICE_MID, GridPrices
from ui.cockpit_status import POWER_EPS_KW
from ui.hexfield_names import short_names

ACTIVE_KW = 0.05
MAX_CONSUMERS = 5
MAX_PV_FIELDS = 3
BATTERY_BARS = 5

KIND_EV = "ev"
KIND_WALLBOX = "wallbox"  # no car plugged in
KIND_HEAT = "heat"
KIND_POOL = "pool"
KIND_DEVICE = "device"
KIND_MORE = "more"

_W, _H = 104, 140  # size of a tile; neighbours in a row share an edge
_PITCH = _H * 3 // 4  # from row to row, each shifted by half a tile
_GRID_GAP = 20  # the public grid stands apart
_DEVICE_DY = -8  # devices stand in the upper part of the tile, the label below
_LABEL_DY = 9
_LINE_DY = -12  # lines end behind the devices
_BUS_PV, _BUS_LOAD = -62, 43  # height of the two buses, between the rows
_LINE_H = 14  # height of a text line
_LABEL_CHARS = 12
_CHAR_W = 7.2
# (column, row) of the fourth and fifth consumer: below the bus and at its left end.
_MORE_PLACES = ((0.0, 2), (-1.5, 1))
_SCALE = 1.18  # size of the drawings, from their foot upwards

# Earnie colours (website); the shades of a block (top, left, right) derive from them.
_SUN, _BATTERY, _GRID = BRAND_GOLD, BRAND_LIME, BRAND_WHITE
_NIGHT, _INK = BRAND_SLATE, "#132222"
_TILE, _TILE_EDGE, _TILE_SIDE = BRAND_GREEN, "#4FAE4F", "#145214"
_CAR = ("#A9F0A9", "#6BDD6B", "#2AA82A")
_WHITE = (BRAND_WHITE, "#DDE3EE", "#AEB7C9")
_PRICE_COLOR = {
    PRICE_LOW: COCKPIT_PRICE_LOW, PRICE_MID: COCKPIT_PRICE_MID, PRICE_HIGH: COCKPIT_PRICE_HIGH,
}
_GRAY = ("#C9CEDB", "#8E96AB", "#6A7288")
_CSS = (
    ".chx text{font-family:ui-monospace,Consolas,Menlo,monospace;font-size:12px;fill:#F4F1E4}"
    ".chx .chx-m{fill:#B9CCCC}"
    f".chx .chx-p{{fill:{_INK};font-weight:600}}"
    ".chx polygon,.chx rect{shape-rendering:crispEdges}"
    ".chx .chx-in{opacity:0}"
    "@media (prefers-reduced-motion:no-preference){"
    ".chx .chx-in,.chx .chx-out{animation:chx-bar 1.6s step-end infinite}"
    "@keyframes chx-bar{0%{opacity:1}50%{opacity:0}}"
    ".chx-go{animation:chx-go .9s steps(6) infinite}"
    "@keyframes chx-go{to{stroke-dashoffset:-12}}}"
)

Point = tuple[float, float]


@dataclass(frozen=True)
class Consumer:
    kind: str
    name: str
    kw: float | None  # ``None``: not measured, its power is part of the house
    soc: float | None = None  # charge level of a plugged-in EV


@dataclass(frozen=True)
class EnergyNow:
    """Live figures in kW: grid > 0 buys, battery > 0 gives power."""

    pv_kw: tuple[float, ...]  # one figure per PV field drawn, at least one
    grid_kw: float
    battery_kw: float
    battery_socs: tuple[float | None, ...]  # one per battery, empty without a battery
    consumers: tuple[Consumer, ...]
    dark: bool
    cloud_pct: float | None = None  # cloud cover of the forecast; None: not known
    prices: GridPrices | None = None  # None: no current plan, so no price is shown
    pv_names: tuple[str, ...] = ()  # one per field in ``pv_kw``, empty for the total alone
    battery_names: tuple[str, ...] = ()  # one per battery, or empty when not known
    grid_estimated: bool = False  # the grid meter is late, ``grid_kw`` is calculated
    house_known: bool = True  # False: the readings do not fit together, the house has no figure

    @property
    def battery_flow_kw(self) -> float:
        """Battery power as the picture shows it: 0 up to the threshold of the status sentence.

        A held battery still covers its own consumption; that is no „gibt“.
        """
        return self.battery_kw if abs(self.battery_kw) > POWER_EPS_KW else 0.0

    @property
    def grid_ct_per_hour(self) -> float | None:
        """Money at the present power: < 0 costs, > 0 earns; ``None`` when idle or not known."""
        if self.prices is None or abs(self.grid_kw) < ACTIVE_KW:
            return None
        price = self.prices.buy_ct if self.grid_kw > 0 else self.prices.sell_ct
        return None if price is None else -self.grid_kw * price

    @property
    def rest_kw(self) -> float:
        """The house without the consumers that have a reading of their own.

        Taken from the figures as shown, so that they add up. A house does not produce power: a
        remainder below 0 is rounding or meter tolerance and shown as 0. Readings that do not
        fit together are handled before, in ``ui/cockpit_balance.py``.
        """
        sources = [*self.pv_kw, self.grid_kw, self.battery_flow_kw]
        loads = [c.kw or 0.0 for c in shown_consumers(self.consumers)]
        return max(0.0, _shown(sum(map(_shown, sources)) - sum(map(_shown, loads))))


def _shown(kw: float) -> float:
    """``kw`` as the picture shows it, see ``_kw``."""
    return round(kw, 1)


def _kw(value: float) -> str:
    from ui.number_format import format_decimal

    return f"{format_decimal(abs(value), 1)} kW"


def _house_value(now: EnergyNow) -> str:
    return _kw(now.rest_kw) if now.house_known else "unklar"


def _grid_value(now: EnergyNow) -> str:
    return f"{'ca. ' if now.grid_estimated else ''}{_kw(now.grid_kw)}"


def shown_consumers(consumers: tuple[Consumer, ...]) -> tuple[Consumer, ...]:
    """At most ``MAX_CONSUMERS`` tiles; the last one sums up the rest."""
    if len(consumers) <= MAX_CONSUMERS:
        return consumers
    rest = consumers[MAX_CONSUMERS - 1:]
    measured = [c.kw for c in rest if c.kw is not None]
    more = Consumer(KIND_MORE, "Weitere", sum(measured) if measured else None)
    return (*consumers[: MAX_CONSUMERS - 1], more)


def main_source_color(now: EnergyNow) -> str:
    sources = ((sum(now.pv_kw), _SUN), (now.grid_kw, _GRID), (now.battery_flow_kw, _BATTERY))
    return max(sources, key=lambda s: s[0])[1]


# --- shapes ---------------------------------------------------------------------------------


def _poly(points: list[Point], fill: str, stroke: str = "") -> str:
    path = " ".join(f"{x:g},{y:g}" for x, y in points)
    edge = f' stroke="{stroke}"' if stroke else ""
    return f'<polygon points="{path}" fill="{fill}"{edge}/>'


def _path(d: str, stroke: str, width: float = 1) -> str:
    return f'<path d="{d}" stroke="{stroke}" stroke-width="{width:g}" fill="none"/>'


def _tile(x: float, y: float) -> str:
    a, b = _W / 2, _H / 2
    top = [(0, -b), (a, -b / 2), (a, b / 2), (0, b), (-a, b / 2), (-a, -b / 2)]
    edge = [(-a, b / 2), (0, b), (a, b / 2), (a, b / 2 + 6), (0, b + 6), (-a, b / 2 + 6)]
    side = _poly([(x + dx, y + dy) for dx, dy in edge], _TILE_SIDE)
    return side + _poly([(x + dx, y + dy) for dx, dy in top], _TILE, _TILE_EDGE)


def _box(x: float, y: float, a: float, h: float, colors: tuple[str, str, str]) -> str:
    """Block with its front corner at (x, y): top, left and right face."""
    b = a / 2
    top, left, right = colors
    return (
        _poly([(x - a, y - b), (x, y), (x, y - h), (x - a, y - b - h)], left)
        + _poly([(x, y), (x + a, y - b), (x + a, y - b - h), (x, y - h)], right)
        + _poly([(x, y - h), (x + a, y - b - h), (x, y - 2 * b - h), (x - a, y - b - h)], top)
    )


def _draw_pv(x: float, y: float) -> str:
    panel = [(x - 24, y - 4), (x + 4, y + 7), (x + 24, y - 14), (x - 4, y - 25)]
    lines = f"M{x - 14} {y - 14.5}L{x + 14} {y - 3.5}M{x - 10} {y + 1.5}L{x + 10} {y - 19.5}"
    return _box(x, y + 4, 5, 8, _GRAY) + _poly(panel, "#123A63", BRAND_WHITE) + _path(lines, "#9DB4CC")


def _draw_house(x: float, y: float, dark: bool) -> str:
    window = BRAND_GOLD if dark else "#33506E"
    return (
        _box(x, y + 12, 22, 21, _WHITE)
        + _poly([(x - 25, y - 20), (x, y - 7), (x, y - 42)], BRAND_GOLD)
        + _poly([(x, y - 7), (x + 25, y - 20), (x, y - 42)], BRAND_GOLD_DARK)
        + _poly([(x - 15, y - 9), (x - 8, y - 5.5), (x - 8, y + 2), (x - 15, y - 1.5)], window)
        + _poly([(x + 8, y - 5), (x + 14, y - 8), (x + 14, y + 5), (x + 8, y + 8)], BRAND_GREEN)
    )


def battery_bars(soc: float | None) -> int:
    """Lit bars of ``BATTERY_BARS``, rounded; a battery that is not empty shows at least one."""
    if soc is None or soc <= 0:
        return 0
    return min(BATTERY_BARS, max(1, math.floor(soc / 100 * BATTERY_BARS + 0.5)))


def _battery_bar(x: float, y: float, index: int, css: str = "") -> str:
    """Bar ``index`` (0 = lowest) around both visible faces."""
    low = y + 8 - 1.5 - 5.3 * index
    left = [(x - 14, low - 7), (x, low), (x, low - 4), (x - 14, low - 11)]
    right = [(x, low), (x + 14, low - 7), (x + 14, low - 11), (x, low - 4)]
    group = f' class="{css}"' if css else ""
    return f"<g{group}>{_poly(left, BRAND_LIME)}{_poly(right, BRAND_GREEN)}</g>"


def _draw_battery(x: float, y: float, soc: float | None, power_kw: float | None) -> str:
    """Block with five bars for the charge level, none lit without a reading.

    Charging: the next bar flashes; discharging: the top lit one. ``power_kw`` is ``None``
    when the power of this single battery is not known, then nothing flashes.
    """
    lit = battery_bars(soc)
    active = soc is not None and power_kw is not None and abs(power_kw) >= ACTIVE_KW
    flash = ""
    if active and power_kw < 0 and lit < BATTERY_BARS:
        flash = _battery_bar(x, y, lit, "chx-in")
    elif active and lit:
        lit -= 1
        flash = _battery_bar(x, y, lit, "chx-out")
    case = _box(x, y + 8, 14, 28, ("#C9CEDB", "#4A5268", "#343B4F")) + _box(x, y - 26, 4, 3, _GRAY)
    return case + "".join(_battery_bar(x, y, i) for i in range(lit)) + flash


def _mast_leg(x: float, y: float, corner: Point, t: float) -> Point:
    """Point on a leg of the pylon, ``t`` = 0 at the foot, 1 at the top."""
    shrink = 1 - 0.85 * t
    return (x + corner[0] * shrink, y + 5 + corner[1] * shrink - 36 * t)


def _mast_face(x: float, y: float, a: Point, b: Point, color: str) -> str:
    """One side of the pylon: cross struts between two legs."""
    steps = (0, 0.36, 0.64, 0.84)
    d = ""
    for low, high in zip(steps, steps[1:]):
        for start, end in ((a, b), (b, a)):
            (x1, y1), (x2, y2) = _mast_leg(x, y, start, low), _mast_leg(x, y, end, high)
            d += f"M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}"
    return _path(d, color, 1.2)


def _mast_arm(x: float, y: float, reach: float) -> str:
    """Crossbar in depth: top and front face, an insulator at each end."""
    ends = [(x - reach, y - reach / 2), (x + reach, y + reach / 2)]
    (x1, y1), (x2, y2) = ends
    top = _poly([(x1, y1), (x2, y2), (x2 + 3, y2 - 1.5), (x1 + 3, y1 - 1.5)], "#FFFFFF")
    front = _poly([(x1, y1), (x2, y2), (x2, y2 + 2.5), (x1, y1 + 2.5)], "#C9CEDB")
    hang = "".join(f'<rect x="{px - 1:g}" y="{py + 2:g}" width="2.5" height="5" fill="{_SUN}"/>' for px, py in ends)
    return hang + front + top


def _draw_grid(x: float, y: float) -> str:
    """High-voltage pylon: four legs, struts on both visible sides, two crossbars."""
    left, front, right, back = (-13, 0), (0, 6.5), (13, 0), (0, -6.5)

    def leg(corner: Point, color: str, width: float) -> str:
        (x1, y1), (x2, y2) = _mast_leg(x, y, corner, 0), _mast_leg(x, y, corner, 1)
        return _path(f"M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}", color, width)

    return (
        leg(back, "#6A7288", 1.5)
        + _mast_face(x, y, front, right, "#8E96AB") + _mast_face(x, y, left, front, "#DDE3EE")
        + leg(right, "#8E96AB", 2) + leg(left, "#FFFFFF", 2) + leg(front, "#EEF2FF", 2)
        + _mast_arm(x, y - 19, 14) + _mast_arm(x, y - 28, 18)
    )


# The car: its side view as (length, height), pulled into depth.
_CAR_LENGTH, _CAR_WIDTH = 32, 16
_CAR_SIDE = [(0, 3), (0, 11), (5, 12.5), (9, 21), (20, 21), (25, 12.5), (32, 10.5), (32, 3)]
_CAR_TOPS = (  # surfaces seen from above and from the front, back to front
    ((0, 11), (5, 12.5), _CAR[0]),
    ((9, 21), (20, 21), "#C6F7C6"),
    ((20, 21), (25, 12.5), "#BFE9FF"),  # windscreen
    ((25, 12.5), (32, 10.5), _CAR[0]),
    ((32, 10.5), (32, 3), _CAR[2]),
)
_CAR_WINDOWS = (
    [(6.8, 13), (10, 19.3), (14, 19.3), (14, 13)],
    [(15.5, 13), (15.5, 19.3), (19.3, 19.3), (23, 13)],
)
_FLASH = [(23, -32), (16, -22), (21, -22), (18, -14), (27, -25), (22, -25), (26, -32)]


def _wheel(length: float, radius: float) -> list[Point]:
    """Circle in the side view, as a polygon."""
    angles = [math.tau * i / 14 for i in range(14)]
    return [(length + radius * math.cos(a), 3 + radius * math.sin(a)) for a in angles]


def _draw_ev(x: float, y: float) -> str:
    """Car from the front left: bonnet, cabin with windows, wheels, a charging flash."""

    def at(point: Point, depth: float) -> Point:
        length, height = point
        return (x - 24 + length + depth, y - 6 + (length - depth) / 2 - height)

    def side(points: list[Point], fill: str) -> str:
        return _poly([at(p, 0) for p in points], fill)

    def front(low: float, high: float, near: float, far: float, fill: str) -> str:
        end = _CAR_LENGTH
        corners = (((end, low), near), ((end, low), far), ((end, high), far), ((end, high), near))
        return _poly([at(p, depth) for p, depth in corners], fill)

    tops = "".join(
        _poly([at(a, 0), at(b, 0), at(b, _CAR_WIDTH), at(a, _CAR_WIDTH)], fill)
        for a, b, fill in _CAR_TOPS
    )
    lights = front(6, 8.8, 1, 4.5, "#FFE9A8") + front(6, 8.8, 11.5, 15, "#FFE9A8")
    return (
        tops + lights + side(_CAR_SIDE, _CAR[1])
        + "".join(side(window, "#D5F0FF") for window in _CAR_WINDOWS)
        + "".join(side(_wheel(l, 4.6), _INK) + side(_wheel(l, 2), "#C9CEDB") for l in (7.5, 25))
        + _poly([(x + dx, y + dy) for dx, dy in _FLASH], _SUN, _INK)
    )


def _draw_wallbox(x: float, y: float) -> str:
    """Charging point as a block on a post, display and cable on its left face."""

    def face(points: list[Point], fill: str) -> str:
        return _poly([(x - 11 + dx, y - 11.5 + dx / 2 - height) for dx, height in points], fill)

    display = face([(2, 14), (9, 14), (9, 20), (2, 20)], _BATTERY)
    socket = face([(3, 4), (8, 4), (8, 10), (3, 10)], _INK)
    cable = _path(f"M{x - 5.5} {y - 14}C{x - 7} {y + 6} {x + 17} {y + 12} {x + 14} {y - 9}", _INK, 2.5)
    return (
        _box(x, y + 11, 11, 3, _GRAY) + _box(x, y + 6, 4, 14, _GRAY)
        + _box(x, y - 6, 11, 24, _WHITE) + display + socket + cable
    )


def _draw_heat(x: float, y: float) -> str:
    fan = f'<circle cx="{x - 8}" cy="{y - 6}" r="5.5" fill="#39435C"/>'
    blades = _path(f"M{x - 12} {y - 6}h8M{x - 8} {y - 10}v8", "#DDE3EE")
    return _box(x, y + 8, 16, 20, _WHITE) + fan + blades


def _draw_pool(x: float, y: float) -> str:
    rim = [(x - 24, y - 4), (x, y + 8), (x + 24, y - 4), (x, y - 16)]
    water = [(x - 18, y - 4), (x, y + 5), (x + 18, y - 4), (x, y - 13)]
    waves = _path(f"M{x - 8} {y - 5}h6M{x + 2} {y - 1}h6", "#D5F6FF", 2)
    return _poly(rim, "#EDE3CC") + _poly(water, "#3EC1E8") + waves


def _draw_device(x: float, y: float) -> str:
    """Any other appliance: a block with a round door, like a washing machine."""
    door = (
        f'<ellipse cx="{x - 8}" cy="{y - 5}" rx="5.5" ry="6.5" fill="#39435C"/>'
        f'<ellipse cx="{x - 8}" cy="{y - 5}" rx="3" ry="4" fill="#7FA6D9"/>'
    )
    panel = _poly([(x - 15, y - 16), (x - 2, y - 9.5), (x - 2, y - 13), (x - 15, y - 19.5)], "#B79E74")
    return _box(x, y + 8, 16, 24, ("#FFF6E3", "#E9D9B8", "#BFA97F")) + door + panel


def _draw_more(x: float, y: float) -> str:
    return "".join(_box(x + dx, y + 3, 7, 9, _GRAY) for dx in (-15, 0, 15))


_DRAW_CONSUMER = {
    KIND_EV: _draw_ev, KIND_WALLBOX: _draw_wallbox, KIND_HEAT: _draw_heat, KIND_POOL: _draw_pool,
    KIND_DEVICE: _draw_device, KIND_MORE: _draw_more,
}


SKY_CLEAR, SKY_PARTLY, SKY_OVERCAST, SKY_UNKNOWN = "clear", "partly", "overcast", "unknown"
_SUN_SHAPE = "M4 0h16v4h4v16h-4v4h-16v-4h-4v-16h4z"
_MOON_SHAPE = "M6 0h12v4h-6v4h-4v10h4v4h6v4h-12v-4h-4v-18h4z"
_CLOUD_SHAPE = (
    "M8 22h-4v-3h-3v-7h3v-3h6v-5h3v-3h12v3h4v4h7v3h4v3h3v6h-3v2z"
)


def sky_kind(cloud_pct: float | None) -> str:
    if cloud_pct is None:
        return SKY_UNKNOWN
    if cloud_pct < 25:
        return SKY_CLEAR
    return SKY_PARTLY if cloud_pct < 80 else SKY_OVERCAST


def _shape(x: float, y: float, scale: float, shape: str, color: str) -> str:
    return f'<path transform="translate({x:g} {y:g}) scale({scale:g})" d="{shape}" fill="{color}"/>'


def _rays(x: float, y: float) -> str:
    """Eight pixel rays around (x, y)."""
    turns = [(math.cos(math.tau * i / 8), math.sin(math.tau * i / 8)) for i in range(8)]
    return "".join(
        f'<rect x="{x + 24 * dx - 2.5:.1f}" y="{y + 24 * dy - 2.5:.1f}" width="5" height="5" fill="{_SUN}"/>'
        for dx, dy in turns
    )


def _stars(x: float, y: float) -> str:
    return "".join(
        f'<rect x="{x + dx}" y="{y + dy}" width="3" height="3" fill="{BRAND_WHITE}"/>'
        for dx, dy in ((40, 6), (52, 22), (38, 38))
    )


def _sky(x: float, y: float, dark: bool, cloud_pct: float | None) -> str:
    """Sun or moon, large in a clear sky, behind a cloud, or clouds alone; about 60 wide."""
    kind = sky_kind(cloud_pct)
    shape, color = (_MOON_SHAPE, BRAND_WHITE) if dark else (_SUN_SHAPE, _SUN)
    cloud = "#8FA3A3" if dark else "#E8EEF0"
    if kind == SKY_UNKNOWN:
        return _shape(x, y, 0.8, shape, color)
    if kind == SKY_CLEAR:
        around = _stars(x, y) if dark else _rays(x + 28, y + 28)
        picture = around + _shape(x + 13, y + 13, 1.25, shape, color)
    elif kind == SKY_PARTLY:
        picture = _shape(x + 6, y + 2, 1.1, shape, color) + _shape(x + 12, y + 20, 1.05, _CLOUD_SHAPE, cloud)
    else:
        back = "#6B7F7F" if dark else "#A9B7BA"
        picture = _shape(x, y + 4, 0.95, _CLOUD_SHAPE, back) + _shape(x + 12, y + 18, 1.05, _CLOUD_SHAPE, cloud)
    return f"<g><title>Bewölkung {cloud_pct:.0f} %</title>{picture}</g>"


# --- labels and lines -----------------------------------------------------------------------


def _label(x: float, y: float, *lines: str) -> str:
    """Text lines from ``y`` on, each on a dark ground of its own width."""
    out = []
    for i, line in enumerate(lines):
        width = len(line) * _CHAR_W + 4
        muted = ' class="chx-m"' if i == 0 and len(lines) > 1 else ""
        out.append(
            f'<rect x="{x - width / 2:g}" y="{y + _LINE_H * i:g}" width="{width:g}" height="{_LINE_H}" fill="{_INK}"/>'
            f'<text{muted} x="{x:g}" y="{y + 10 + _LINE_H * i:g}" text-anchor="middle">{escape(line)}</text>'
        )
    return "".join(out)


def _line(start: Point, end: Point, kw: float, color: str) -> str:
    """Line from ``start`` to ``end`` for kw > 0 and back for kw < 0; thin without power."""
    (x1, y1), (x2, y2) = (start, end) if kw >= 0 else (end, start)
    path = f'points="{x1:g},{y1:g} {x2:g},{y2:g}" fill="none"'
    if abs(kw) < ACTIVE_KW:
        return f'<polyline {path} stroke="{_INK}" stroke-width="2" opacity=".55"/>'
    width = min(8.0, 3.5 + abs(kw) * 0.5)
    return (
        f'<polyline {path} stroke="{_INK}" stroke-width="{width + 3:g}" stroke-linecap="round"/>'
        f'<polyline class="chx-go" {path} stroke="{color}" stroke-width="{width:g}" stroke-dasharray="8 4"/>'
    )


def bus_way(x: float, y: float, bus_y: float) -> list[Point]:
    """From the house to its bus, along it past every half tile, then to the device."""
    steps = int(abs(x) / (_W / 2))
    along = [(math.copysign(i * _W / 2, x) if i else 0.0, bus_y) for i in range(steps + 1)]
    return [(0.0, _LINE_DY), *along, (x, y)]


def row_columns(count: int) -> list[float]:
    """Columns of a row next to the house row: half tiles, around the house or right of it."""
    middle = 0.5 if count % 2 else 0.0
    return [middle + i - (count - 1) / 2 for i in range(count)]


def consumer_places(count: int) -> list[tuple[float, int]]:
    """(column, row) per consumer: three below the house, then one further down and one on the left."""
    first = min(count, 3)
    return [(c, 1) for c in row_columns(first)] + list(_MORE_PLACES[: count - first])


# --- the field ------------------------------------------------------------------------------


@dataclass
class _Layers:
    tiles: list[tuple[float, str]]
    lines: list[tuple[float, str]]
    buses: dict[tuple[Point, Point], tuple[float, str]]  # piece: kW away from the house, colour
    devices: list[tuple[float, str]]
    labels: list[str]
    centers: list[Point]

    def device(self, x: float, y: float, drawing: str, name: str, *label: str) -> None:
        self.centers.append((x, y))
        self.tiles.append((y, _tile(x, y)))
        foot = y + 4
        grow = f' transform="translate({x:g} {foot:g}) scale({_SCALE}) translate({-x:g} {-foot:g})"'
        self.devices.append((y, f"<g{grow}><title>{escape(name)}</title>{drawing}</g>"))
        self.labels.append(_label(x, y + _LABEL_DY, *label))

    def line(self, x: float, y: float, kw: float, color: str) -> None:
        """Straight line between the house and the device at (x, y); kw > 0 runs to the device."""
        self.lines.append((abs(kw), _line((0, _LINE_DY), (x, y + _LINE_DY), kw, color)))

    def branch(self, x: float, y: float, bus_y: float, kw: float, color: str) -> None:
        """Way over the bus to the device at (x, y); shared pieces add up."""
        way = bus_way(x, y + _LINE_DY, bus_y)
        for piece in zip(way, way[1:]):
            before = self.buses.get(piece, (0.0, color))[0]
            self.buses[piece] = (before + kw, color)

    def _add_buses(self) -> None:
        for (start, end), (kw, color) in self.buses.items():
            self.lines.append((abs(kw), _line(start, end, kw, color)))
            if abs(kw) >= ACTIVE_KW and start[0] == end[0]:  # a junction: up or down from the bus
                x, y = end if end[1] in (_BUS_PV, _BUS_LOAD) else start
                dot = f'<circle cx="{x:g}" cy="{y:g}" r="5" fill="{color}" stroke="{_INK}" stroke-width="1.5"/>'
                self.lines.append((math.inf, dot))

    def markup(self) -> str:
        self._add_buses()
        layers = (self.tiles, self.lines, self.devices)
        parts = [text for layer in layers for _key, text in sorted(layer, key=lambda t: t[0])]
        return "".join([*parts, *self.labels])


def _pv_titles(now: EnergyNow) -> tuple[str, ...]:
    names = now.pv_names or ("PV",)
    return short_names(names, [_LABEL_CHARS] * len(names))


def _add_pv(out: _Layers, now: EnergyNow) -> None:
    names, titles = now.pv_names or ("PV",), _pv_titles(now)
    for column, kw, name, title in zip(row_columns(len(now.pv_kw)), now.pv_kw, names, titles, strict=True):
        x, y = column * _W, -_PITCH
        out.branch(x, y, _BUS_PV, -kw, _SUN)
        out.device(x, y, _draw_pv(x, y + _DEVICE_DY), name, title, _kw(kw) if kw >= ACTIVE_KW else "aus")


def grid_x(consumers: int) -> float:
    """The public grid: left of the house, one tile further out beside a fifth consumer."""
    return -_W * (2 if consumers > 4 else 1) - _GRID_GAP


def _money(ct: float) -> str:
    """„71 ct“, small sums with a decimal, from one euro on „3,60 €“; without a sign."""
    from ui.number_format import format_decimal

    amount = abs(ct)
    if amount >= 99.5:
        return f"{format_decimal(amount / 100, 2)} €"
    return f"{format_decimal(amount, 1 if amount < 9.95 else 0)} ct"


def _price(ct: float) -> str:
    from ui.number_format import format_decimal

    return f"{format_decimal(ct, 1 if abs(ct) < 99.95 else 0)} ct"


def _price_tag(x: float, y: float, text: str, band: str) -> str:
    width = len(text) * _CHAR_W + 4
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{width:g}" height="{_LINE_H}" fill="{_PRICE_COLOR[band]}"/>'
        f'<text class="chx-p" x="{x + 2:g}" y="{y + 10:g}">{escape(text)}</text>'
    )


def _price_tags(x: float, prices: GridPrices) -> list[str]:
    """Above the pylon: → price for buying, ← for selling, coloured by its band.

    The arrows point like the line below: the house stands to the right of the grid.
    """
    left, y = x - _W / 2 - 2, -_H / 2 - 2 * _LINE_H - 10
    tags = [_price_tag(left, y, f"→ {_price(prices.buy_ct)}", prices.buy_band)]
    if prices.sell_ct is not None:
        tags.append(_price_tag(left, y + _LINE_H + 2, f"← {_price(prices.sell_ct)}", prices.sell_band))
    return tags


def money_text(now: EnergyNow) -> str | None:
    """What the grid costs or earns now, as a sentence; ``None`` when nothing flows."""
    money = now.grid_ct_per_hour
    if money is None or now.prices is None:
        return None
    buying = now.grid_kw > 0
    price = now.prices.buy_ct if buying else now.prices.sell_ct
    costs = money < 0 or (money == 0 and buying)  # selling for 0 ct earns 0 ct
    return (
        f"{'Bezug' if buying else 'Einspeisung'} {'kostet' if costs else 'bringt'} gerade "
        f"{'ca. ' if now.grid_estimated else ''}{_money(money)} pro Stunde ({_grid_value(now)} zu {_price(price)}/kWh)."
    )


def _money_line(now: EnergyNow) -> list[str]:
    money = now.grid_ct_per_hour
    return [] if money is None else [f"{'−' if money < 0 else '+'}{_money(money)}/h"]


def _add_grid(out: _Layers, now: EnergyNow, source: str) -> None:
    kw = now.grid_kw
    x = grid_x(len(now.consumers))
    active = abs(kw) >= ACTIVE_KW
    out.line(x, 0, -kw, _GRID if kw > 0 else source)
    title = "verkauft" if active and kw < 0 else "Netz"
    value = _grid_value(now) if active else "Pause"
    out.device(x, 0, _draw_grid(x, _DEVICE_DY), "Stromnetz", title, value, *_money_line(now))
    if now.prices is not None:
        out.labels.extend(_price_tags(x, now.prices))


def _battery_verb(kw: float) -> str:
    if kw == 0:
        return "wartet"
    return "gibt" if kw > 0 else "lädt"


def _add_batteries(out: _Layers, now: EnergyNow, source: str) -> None:
    count, verb = len(now.battery_socs), _battery_verb(now.battery_flow_kw)
    color = _BATTERY if now.battery_flow_kw > 0 else source
    single_kw = now.battery_flow_kw if count == 1 else None
    if count:
        out.line(count * _W, 0, -now.battery_flow_kw, color)
    for i, soc in enumerate(now.battery_socs, start=1):
        level = "?" if soc is None else f"{soc:.0f}%"
        label = (f"{verb} {level}", _kw(now.battery_flow_kw)) if count == 1 else (level,)
        drawing = _draw_battery(i * _W, _DEVICE_DY, soc, single_kw)
        name = now.battery_names[i - 1] if now.battery_names else "Batterie"
        out.device(i * _W, 0, drawing, name, *label)
    if count > 1:  # only the sum is measured: one label across all batteries
        out.labels.append(_label((count + 1) / 2 * _W, _LABEL_DY + _LINE_H, f"{verb} {_kw(now.battery_flow_kw)}"))


def _consumer_value(consumer: Consumer) -> str:
    if consumer.kind == KIND_WALLBOX:
        return "frei"
    if consumer.kw is None:
        return "kein Wert"
    return _kw(consumer.kw) if abs(consumer.kw) >= ACTIVE_KW else "aus"


def _level(consumer: Consumer) -> str:
    return "" if consumer.soc is None else f" {consumer.soc:.0f}%"


def _consumer_names(consumers: tuple[Consumer, ...]) -> tuple[str, ...]:
    """Names as they fit the tiles; an EV needs room for its charge level."""
    return short_names([c.name for c in consumers], [_LABEL_CHARS - len(_level(c)) for c in consumers])


def name_legend(now: EnergyNow) -> str | None:
    """Full names of the shortened tiles, and which battery is which; ``None`` without any."""
    shown = shown_consumers(now.consumers)
    pairs = [
        *zip(_pv_titles(now), now.pv_names),
        *zip(_consumer_names(shown), (c.name for c in shown)),
    ]
    entries = [f"{short} = {name}" for short, name in pairs if short != name]
    if len(now.battery_names) > 1:
        entries.append(f"Batterien von links: {', '.join(now.battery_names)}")
    return " · ".join(entries) or None


def _add_consumers(out: _Layers, consumers: tuple[Consumer, ...], source: str) -> None:
    places = consumer_places(len(consumers))
    for (column, row), consumer, name in zip(places, consumers, _consumer_names(consumers), strict=True):
        x, y = column * _W, row * _PITCH
        out.branch(x, y, _BUS_LOAD, consumer.kw or 0.0, source)
        drawing = _DRAW_CONSUMER[consumer.kind](x, y + _DEVICE_DY)
        out.device(x, y, drawing, consumer.name, name + _level(consumer), _consumer_value(consumer))


def field_svg(now: EnergyNow) -> str:
    """The picture as HTML markup (``<style>`` and ``<svg>``)."""
    source = main_source_color(now)
    out = _Layers([], [], {}, [], [], [])
    _add_pv(out, now)
    _add_grid(out, now, source)
    _add_batteries(out, now, source)
    out.device(0, 0, _draw_house(0, _DEVICE_DY, now.dark), "Haus", "Haus", _house_value(now))
    _add_consumers(out, shown_consumers(now.consumers), source)

    left = min(x for x, _y in out.centers) - _W / 2 - 6
    width = max(x for x, _y in out.centers) + _W / 2 + 6 - left
    top = -_PITCH - _H / 2 - 6
    height = max(y for _x, y in out.centers) + _H / 2 + 12 - top
    return (
        f"<style>{_CSS}</style>"
        f'<div class="chx"><svg viewBox="{left:g} {top:g} {width:g} {height:g}" role="img" '
        f'aria-label="{escape(alt_text(now))}" style="display:block;margin:0 auto;width:100%;'
        f'max-width:{1.35 * width:.0f}px;border-radius:4px;background:{_NIGHT}">'
        f"{_sky(left + 8, top + 8, now.dark, now.cloud_pct)}{out.markup()}</svg></div>"
    )


def alt_text(now: EnergyNow) -> str:
    """The figures as a sentence for screen readers."""
    parts = [f"PV {_kw(sum(map(_shown, now.pv_kw)))}", f"Netz {'Einspeisung' if now.grid_kw < 0 else 'Bezug'} {_grid_value(now)}"]
    if now.battery_socs:
        parts.append(f"Batterie {_battery_verb(now.battery_flow_kw)} {_kw(now.battery_flow_kw)}")
    parts.append(f"Haus {_house_value(now)}")
    parts += [_consumer_alt(c) for c in now.consumers]
    return "Energie gerade: " + ", ".join(parts) + (f". {money_text(now)}" if money_text(now) else "")


def _consumer_alt(consumer: Consumer) -> str:
    level = "" if consumer.soc is None else f" {consumer.soc:.0f} % voll"
    return f"{consumer.name}{level} {_consumer_value(consumer)}"
