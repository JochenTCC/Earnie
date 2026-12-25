"""Figures for the picture „Energie gerade“ (``ui/cockpit_hexfield.py``), read live.

Which devices stand on the field comes from the house profile; a figure appears only when it is
measured. The sums (PV, grid, battery, house) are those of ``ehal_live.read_live_power_kw``.
Per PV field, figures are shown only when every field has a reading and they add up to the sum
(within a tolerance); they then share out the sum, which is the figure of the power balance.
An EV shows its charge level while plugged in; a wallbox without a car is shown as free, and
only when the plug signal says so (unknown = the car stays, without a claim).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import config
from ui import cockpit_demo as demo
from ui import cockpit_hexfield as field

logger = logging.getLogger(__name__)

EvLive = tuple[bool | None, float | None, float | None]  # plugged in, SoC %, capacity kWh
_PV_SUM_TOLERANCE = 0.1
_POOL_WORDS = ("pool", "swimspa", "whirlpool")


def consumer_name(consumer: dict) -> str:
    """The user's name for a consumer, a PV field or a battery."""
    return str(consumer.get("name") or consumer.get("label") or consumer["id"])


def _kind(consumer: dict) -> str:
    from ui.cockpit_status import _is_ev, _is_house_heat

    if _is_ev(consumer):
        return field.KIND_EV
    text = f"{consumer['id']} {consumer_name(consumer)}".lower()
    if any(word in text for word in _POOL_WORDS):
        return field.KIND_POOL  # before the heating: a heated pool is a thermal consumer too
    return field.KIND_HEAT if _is_house_heat(consumer) else field.KIND_DEVICE


def ev_tile(name: str, kw: float | None, live: EvLive) -> field.Consumer:
    """The car, or the free wallbox when the plug signal reads „not plugged in“."""
    plugged, soc, _capacity = live
    if plugged is False:
        return field.Consumer(field.KIND_WALLBOX, "Wallbox", 0.0)
    return field.Consumer(field.KIND_EV, name, kw, soc=soc)


def wallbox_tiles(
    rows: list[dict], names: dict[str, str], power: dict[str, float], lives: dict[str, EvLive]
) -> list[field.Consumer]:
    """One tile per wallbox with changing cars (rows of ``runtime/ev_assignments.json``)."""
    from optimizer.ev_assignment import STATUS_ASSIGNED, STATUS_FREE

    tiles = []
    for row in rows:
        ev_id = str(row.get("ev_id") or "")
        if row.get("status") == STATUS_FREE:
            tiles.append(field.Consumer(field.KIND_WALLBOX, "Wallbox", 0.0))
        elif row.get("status") == STATUS_ASSIGNED and ev_id in names:
            soc = lives.get(ev_id, (None, None, None))[1]
            tiles.append(field.Consumer(field.KIND_EV, names[ev_id], power.get(ev_id), soc=soc))
        else:
            tiles.append(field.Consumer(field.KIND_EV, "Auto ?", None))
    return tiles


def _dynamic_ev_ids() -> set[str]:
    from house_config.wallboxes import is_dynamic_ev

    evs = config.get_flexible_consumers(raw_dynamic=True)
    return {str(c["id"]) for c in evs if c.get("type") == "ev" and is_dynamic_ev(c)}


def _wallbox_rows() -> list[dict] | None:
    """Rows of a current assignment file; ``None`` when it is missing or old."""
    from runtime_store import ev_assignments
    from runtime_store.live_display_loader import is_persisted_display_fresh

    snapshot = ev_assignments.read_assignments_snapshot()
    if snapshot is None or not is_persisted_display_fresh(snapshot.get("updated_at")):
        return None
    return list(snapshot.get("wallboxes") or [])


def _measured_kw() -> dict[str, float]:
    """Measured power per consumer id; without the ones that have no reading."""
    from data.live_consumption import _ui_slot_datetime, filter_contexts_for_ui
    from integrations import ehal_live
    from runtime_store import run_state

    contexts = filter_contexts_for_ui(run_state.load_run_state())
    live = ehal_live.resolve_flexible_consumers_live_power(
        filter_contexts=contexts, slot_datetime=_ui_slot_datetime()
    )
    return dict(live.chart_kw)


def _safe(what: str, read, default):
    """One failed read leaves its devices without a value and is logged."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - the picture stays usable without this read
        logger.warning("Cockpit: %s nicht lesbar: %s", what, exc)
        return default


def _order(tile: field.Consumer) -> int:
    first = (field.KIND_EV, field.KIND_WALLBOX, field.KIND_HEAT, field.KIND_POOL)
    return first.index(tile.kind) if tile.kind in first else len(first)


def consumer_tiles(
    consumers: list[dict],
    power: dict[str, float],
    lives: dict[str, EvLive],
    *,
    dynamic_ids: set[str],
    wallbox_rows: list[dict] | None,
) -> tuple[field.Consumer, ...]:
    """Cars and wallboxes first, then heating, pool and the other devices."""
    names = {str(c["id"]): consumer_name(c) for c in consumers}
    by_wallbox = dynamic_ids if wallbox_rows is not None else set()
    tiles = wallbox_tiles(wallbox_rows or [], names, power, lives)
    for consumer in consumers:
        cid, kind = str(consumer["id"]), _kind(consumer)
        if cid in by_wallbox:
            continue  # stands at its wallbox, or is away
        if kind == field.KIND_EV:
            tiles.append(ev_tile(names[cid], power.get(cid), lives.get(cid, (None, None, None))))
        else:
            tiles.append(field.Consumer(kind, names[cid], power.get(cid)))
    return tuple(sorted(tiles, key=_order))


def _pv_fields() -> list[tuple[str, float]] | None:
    """Name and reading per PV field at a grid-tied inverter; ``None`` when a reading is missing."""
    from ehal.pv_fields import pv_field
    from integrations import ehal_live
    from integrations.pv_attribution import grid_tied_inverters_with_pv, load_components_for_attribution

    components = load_components_for_attribution()
    fields = list(components.get("pv_systems") or [])
    inverters = grid_tied_inverters_with_pv(list(components.get("inverters") or []), fields)
    tied = {str(inv["id"]) for inv in inverters}
    live = ehal_live.collect_scoped_pv_live_w()
    values = [
        (consumer_name(pv), live.get(pv_field(str(pv["id"]), "sens_pv_production_active")))
        for pv in fields
        if str(pv.get("inverter_id") or "") in tied
    ]
    if any(value is None for _name, value in values):
        return None
    return [(name, max(0.0, float(value)) / 1000.0) for name, value in values]


def pv_figures(total_kw: float, fields_kw: list[float] | None) -> tuple[float, ...]:
    """The total shared out by the single fields when they add up to it, else the total alone."""
    if not fields_kw or not 1 < len(fields_kw) <= field.MAX_PV_FIELDS:
        return (total_kw,)
    fields_sum = sum(fields_kw)
    if abs(fields_sum - total_kw) > max(field.ACTIVE_KW, _PV_SUM_TOLERANCE * total_kw):
        return (total_kw,)
    if fields_sum <= 0:
        return (total_kw, *([0.0] * (len(fields_kw) - 1)))
    return tuple(kw * total_kw / fields_sum for kw in fields_kw)


def kind_kw(tiles: tuple[field.Consumer, ...], *kinds: str) -> float | None:
    """Sum over the tiles of these kinds; ``None`` without one or when one has no reading."""
    values = [tile.kw for tile in tiles if tile.kind in kinds]
    if not values or any(value is None for value in values):
        return None
    return sum(values)


def _battery_names() -> tuple[str, ...]:
    planning = config.get_resolved_runtime_settings().get("_planning_batteries") or []
    return tuple(consumer_name(battery) for battery in planning)


def _battery_socs() -> tuple[float | None, ...]:
    from integrations import ehal_live

    planning = config.get_resolved_runtime_settings().get("_planning_batteries") or []
    if not planning:
        return ()
    by_id = _safe("Batterie-Ladestand", ehal_live.read_ess_soc_by_id, {})
    return tuple(by_id.get(str(battery.get("id") or "")) for battery in planning)


def _sun_is_down() -> bool:
    from data.solar_horizon import sun_position

    lat, lon = config.get("LATITUDE", cast=float), config.get("LONGITUDE", cast=float)
    return sun_position(lat, lon, datetime.now(timezone.utc))[0] < 0


def _demo_energy(power: dict[str, float], lives: dict[str, EvLive]) -> field.EnergyNow:
    day = demo.day()
    slot = day.slots[0]
    evs = [ev_tile(consumer_name(ev), slot.ev_kw, lives[str(ev["id"])]) for ev in demo.evs()]
    return field.EnergyNow(
        pv_kw=(power["pv"],),
        grid_kw=power["grid"],
        battery_kw=power["battery"],
        battery_socs=(day.battery_soc,),
        consumers=(*evs, field.Consumer(field.KIND_HEAT, "Heizung", slot.heat_kw)),
        dark=power["pv"] < field.ACTIVE_KW,
    )


def energy_now(power: dict[str, float], lives: dict[str, EvLive]) -> field.EnergyNow:
    """Devices and figures of this moment; ``power`` and ``lives`` are the page's own reads."""
    if demo.active():
        return _demo_energy(power, lives)
    from ui.sankey import _sankey_breakdown_consumers

    dynamic = _dynamic_ev_ids()
    pv_fields = _safe("Leistung je PV-Feld", _pv_fields, None) or []
    pv_kw = pv_figures(power["pv"], [kw for _name, kw in pv_fields])
    return field.EnergyNow(
        pv_kw=pv_kw,
        pv_names=tuple(name for name, _kw in pv_fields) if len(pv_kw) > 1 else (),
        grid_kw=power["grid"],
        battery_kw=power["battery"],
        # A battery that has power but is not planned with still gets its tile.
        battery_socs=_battery_socs() or ((None,) if abs(power["battery"]) >= field.ACTIVE_KW else ()),
        battery_names=_battery_names(),
        consumers=consumer_tiles(
            _sankey_breakdown_consumers(),
            _safe("Leistung der Verbraucher", _measured_kw, {}),
            lives,
            dynamic_ids=dynamic,
            wallbox_rows=_safe("Wallbox-Zuordnung", _wallbox_rows, None) if dynamic else None,
        ),
        dark=_safe("Sonnenstand", _sun_is_down, power["pv"] < field.ACTIVE_KW),
    )
