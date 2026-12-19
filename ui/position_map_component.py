"""Streamlit component: map with one marked position (setup assistant, step Haus).

A small tile map without a library: drag to move, +/− (or Ctrl + wheel, two fingers) to zoom,
click to set the position; ``position`` ({"lat", "lon"}) goes back to Python on a click. The
aspect ratio width:height stays between 3:1 and 1:2 at every width. HTML, CSS and JS are inline
strings like in ``ui/horizon_bars_component.py``, so no asset has to be packaged. The browser
loads the tiles from OpenStreetMap (attribution in the map, required by its terms).
"""
from __future__ import annotations

from collections.abc import Callable

import streamlit as st

# Height: 380 px, but at least a third of the width (3:1) and at most twice the width (1:2).
_CSS = """
.pm { container-type: inline-size; width: 100%; }
.pm-view {
  position: relative; overflow: hidden; width: 100%;
  height: clamp(33.4cqw, 380px, 199cqw);
  border-radius: var(--st-base-radius); background: var(--st-secondary-background-color);
  cursor: crosshair; touch-action: none; user-select: none; font-family: var(--st-font);
}
.pm-view.drag { cursor: grabbing; }
.pm-tiles img { position: absolute; width: 256px; height: 256px; max-width: none; pointer-events: none; }
.pm-pin { position: absolute; width: 28px; height: 38px; margin: -37px 0 0 -14px; pointer-events: none; }
.pm-zoom { position: absolute; top: 10px; left: 10px; display: flex; flex-direction: column; gap: 4px; }
.pm-zoom button {
  width: 34px; height: 34px; font-size: 20px; line-height: 1; cursor: pointer;
  color: #222; background: #fff; border: 1px solid #999; border-radius: 4px;
}
.pm-copy {
  position: absolute; right: 0; bottom: 0; padding: 1px 6px; font-size: 11px;
  color: #222; background: rgba(255, 255, 255, 0.85);
}
.pm-copy a { color: #0a58ca; }
"""

_HTML = """
<div class="pm"><div class="pm-view">
  <div class="pm-tiles"></div>
  <svg class="pm-pin" viewBox="0 0 28 38" hidden>
    <path d="M14 37 C14 37 26 22 26 13 A12 12 0 1 0 2 13 C2 22 14 37 14 37 Z"
      fill="#d62828" stroke="#fff" stroke-width="2"/>
    <circle cx="14" cy="13" r="4.5" fill="#fff"/>
  </svg>
  <div class="pm-zoom">
    <button type="button" data-step="1">+</button>
    <button type="button" data-step="-1">−</button>
  </div>
  <div class="pm-copy">© <a href="https://www.openstreetmap.org/copyright" target="_blank"
    rel="noopener">OpenStreetMap-Mitwirkende</a></div>
</div></div>
"""

_JS = """
const TILE = 256, MIN_ZOOM = 3, MAX_ZOOM = 19, MAX_LAT = 85.05, CLICK_PX = 5;

const worldX = (lon, zoom) => ((lon + 180) / 360) * TILE * 2 ** zoom;
const worldY = (lat, zoom) => {
  const s = Math.sin((Math.max(-MAX_LAT, Math.min(MAX_LAT, lat)) * Math.PI) / 180);
  return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE * 2 ** zoom;
};
const lonOf = (x, zoom) => (x / (TILE * 2 ** zoom)) * 360 - 180;
const latOf = (y, zoom) =>
  (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / (TILE * 2 ** zoom)))) * 180) / Math.PI;

function build(view) {
  const map = { lat: 0, lon: 0, zoom: 6, position: null, seen: undefined, commit: null };
  const layer = view.querySelector('.pm-tiles');
  const pin = view.querySelector('.pm-pin');
  const tiles = new Map();
  const pointers = new Map();
  let start = null, pinch = 0;

  map.draw = () => {
    const w = view.clientWidth, h = view.clientHeight;
    if (!w || !h) return;
    const left = worldX(map.lon, map.zoom) - w / 2;
    const top = worldY(map.lat, map.zoom) - h / 2;
    const count = 2 ** map.zoom;
    const wanted = new Set();
    for (let x = Math.floor(left / TILE); x * TILE < left + w; x++) {
      for (let y = Math.max(0, Math.floor(top / TILE)); y < count && y * TILE < top + h; y++) {
        const key = `${map.zoom}/${x}/${y}`;
        wanted.add(key);
        let img = tiles.get(key);
        if (!img) {
          img = document.createElement('img');
          img.alt = '';
          img.draggable = false;
          img.referrerPolicy = 'strict-origin-when-cross-origin';
          img.src = `https://tile.openstreetmap.org/${map.zoom}/${((x % count) + count) % count}/${y}.png`;
          tiles.set(key, img);
          layer.appendChild(img);
        }
        img.style.left = `${Math.round(x * TILE - left)}px`;
        img.style.top = `${Math.round(y * TILE - top)}px`;
      }
    }
    for (const [key, img] of tiles) {
      if (!wanted.has(key)) { img.remove(); tiles.delete(key); }
    }
    pin.toggleAttribute('hidden', !map.position);
    pin.style.display = map.position ? '' : 'none';
    if (map.position) {
      pin.style.left = `${worldX(map.position.lon, map.zoom) - left}px`;
      pin.style.top = `${worldY(map.position.lat, map.zoom) - top}px`;
    }
  };

  const local = (event) => {
    const box = view.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };
  const at = (point) => ({
    lat: Math.max(-MAX_LAT, Math.min(MAX_LAT,
      latOf(worldY(map.lat, map.zoom) - view.clientHeight / 2 + point.y, map.zoom))),
    lon: lonOf(worldX(map.lon, map.zoom) - view.clientWidth / 2 + point.x, map.zoom),
  });
  // Zoom around a point: the place under it stays where it is.
  const zoomBy = (step, point) => {
    const zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, map.zoom + step));
    if (zoom === map.zoom) return;
    const fixed = at(point);
    map.zoom = zoom;
    map.lon = lonOf(worldX(fixed.lon, zoom) - point.x + view.clientWidth / 2, zoom);
    map.lat = latOf(worldY(fixed.lat, zoom) - point.y + view.clientHeight / 2, zoom);
    map.draw();
  };
  const spread = () => {
    const [a, b] = [...pointers.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };

  view.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || event.target.closest('.pm-zoom, .pm-copy')) return;
    view.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, local(event));
    if (pointers.size === 1) {
      const p = local(event);
      start = { x: p.x, y: p.y, cx: worldX(map.lon, map.zoom), cy: worldY(map.lat, map.zoom), moved: false };
    } else if (pointers.size === 2) {
      pinch = spread();
      start = null;
    }
  });
  view.addEventListener('pointermove', (event) => {
    if (!pointers.has(event.pointerId)) return;
    const p = local(event);
    pointers.set(event.pointerId, p);
    if (pointers.size === 2) {
      const now = spread();
      const [a, b] = [...pointers.values()];
      const middle = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      if (now > pinch * 1.5) { zoomBy(1, middle); pinch = now; }
      else if (now < pinch / 1.5) { zoomBy(-1, middle); pinch = now; }
      return;
    }
    if (!start) return;
    if (!start.moved && Math.hypot(p.x - start.x, p.y - start.y) < CLICK_PX) return;
    start.moved = true;
    view.classList.add('drag');
    map.lon = lonOf(start.cx - (p.x - start.x), map.zoom);
    map.lat = latOf(start.cy - (p.y - start.y), map.zoom);
    map.draw();
  });
  const release = (event, cancelled) => {
    if (!pointers.delete(event.pointerId)) return;
    view.classList.remove('drag');
    if (start && !start.moved && !cancelled) {
      const hit = at(start);
      map.position = { lat: +hit.lat.toFixed(5), lon: +(((hit.lon + 540) % 360) - 180).toFixed(5) };
      map.seen = JSON.stringify(map.position);
      map.draw();
      map.commit('position', map.position);
    }
    start = null;
  };
  view.addEventListener('pointerup', (event) => release(event, false));
  view.addEventListener('pointercancel', (event) => release(event, true));
  view.addEventListener('wheel', (event) => {
    if (!event.ctrlKey && !event.metaKey) return;  // plain wheel scrolls the page
    event.preventDefault();
    zoomBy(event.deltaY < 0 ? 1 : -1, local(event));
  }, { passive: false });
  view.querySelectorAll('.pm-zoom button').forEach((button) =>
    button.addEventListener('click', () =>
      zoomBy(Number(button.dataset.step), { x: view.clientWidth / 2, y: view.clientHeight / 2 })));
  return map;
}

export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const view = parentElement.querySelector('.pm-view');
  const map = view.__pm || (view.__pm = build(view));
  map.commit = setStateValue;
  view.title = data.hint;
  view.querySelectorAll('.pm-zoom button').forEach((button) => {
    const text = button.dataset.step === '1' ? data.zoom_in : data.zoom_out;
    button.title = text;
    button.setAttribute('aria-label', text);
  });
  // Centre only on a position that did not come from a click here (search, coordinate fields).
  const seen = JSON.stringify(data.position || data.overview);
  if (seen !== map.seen) {
    map.seen = seen;
    map.position = data.position;
    const target = data.position ? { ...data.position, zoom: data.zoom } : data.overview;
    Object.assign(map, { lat: target.lat, lon: target.lon, zoom: target.zoom });
  }
  map.draw();
  const observer = new ResizeObserver(map.draw);
  observer.observe(view);
  return () => observer.disconnect();
}
"""

_POSITION_ZOOM = 16  # streets and single houses

_position_map = st.components.v2.component("earnie_position_map", html=_HTML, css=_CSS, js=_JS)


def position_map(
    *,
    key: str,
    position: tuple[float, float] | None,
    overview: tuple[float, float, int],
    on_change: Callable[[], None],
) -> None:
    """Mount the map; a click stores ``position`` in ``st.session_state[key]`` and calls back.

    ``position`` is (latitude, longitude) or ``None``; then the map shows ``overview``
    (latitude, longitude, zoom) without a mark.
    """
    _position_map(
        key=key,
        data={
            "position": None
            if position is None
            else {"lat": float(position[0]), "lon": float(position[1])},
            "zoom": _POSITION_ZOOM,
            "overview": {"lat": overview[0], "lon": overview[1], "zoom": overview[2]},
            "hint": "Klicken: Position setzen · Ziehen: Karte verschieben · Strg + Mausrad: Zoom",
            "zoom_in": "Vergrößern",
            "zoom_out": "Verkleinern",
        },
        on_position_change=on_change,
    )
