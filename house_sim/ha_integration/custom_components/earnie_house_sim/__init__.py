"""Earnie House Simulator — Home Assistant custom integration (HouseSim S4)."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ._core.archetype import load_archetype_from_roots
from ._core.evcs import parse_evs, parse_wallboxes
from .const import CONF_ARCHETYPE, DOMAIN, EXTERNAL_ARCHETYPES_PARTS
from .coordinator import FIXTURES_DIR, HouseSimCoordinator
from .entity_map import ha_entity_id

PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Fixture JSON is read from disk: not in the event loop (HA warns about blocking I/O).
    external_dir = Path(hass.config.path(*EXTERNAL_ARCHETYPES_PARTS))
    package = await hass.async_add_executor_job(
        lambda: load_archetype_from_roots(
            str(entry.data[CONF_ARCHETYPE]),
            fixtures_dir=FIXTURES_DIR,
            external_dir=external_dir,
        )
    )
    coordinator = HouseSimCoordinator(hass, entry, package)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator: HouseSimCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_persist()
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "cloud_pass")
            for service in (
                "car_arrives",
                "car_leaves",
                "load_spike",
                "set_soc",
                "set_unavailable",
                "reject_writes",
                "setpoint_lag",
                "unit_flip",
            ):
                if hass.services.has_service(DOMAIN, service):
                    hass.services.async_remove(DOMAIN, service)
    return unload_ok


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> HouseSimCoordinator:
    """The simulator a service call targets.

    With one config entry that entry; with several the call must name the
    archetype (``archetype`` field), so a call never lands on a guessed house.
    """
    entries: dict[str, HouseSimCoordinator] = hass.data.get(DOMAIN) or {}
    if not entries:
        raise vol.Invalid("earnie_house_sim is not configured")
    wanted = call.data.get("archetype")
    if wanted is None:
        if len(entries) > 1:
            names = sorted(c.package.name for c in entries.values())
            raise vol.Invalid(f"Several simulators run ({names}); name one with 'archetype'")
        return next(iter(entries.values()))
    matches = [c for c in entries.values() if c.package.name == str(wanted)]
    if len(matches) != 1:
        raise vol.Invalid(f"No single simulator with archetype {wanted!r}")
    return matches[0]


def _with_archetype(fields: dict) -> vol.Schema:
    """Service schema plus the optional ``archetype`` selector."""
    return vol.Schema({**fields, vol.Optional("archetype"): cv.string})


def _overlay_car_arrives(coord: HouseSimCoordinator, call: ServiceCall) -> None:
    """``car_arrives`` on the overlay: wallbox + ev with a wallbox model, else ``power_w``."""
    wallbox = call.data.get("wallbox")
    ev = call.data.get("ev")
    if not coord.has_wallbox_model:
        if wallbox or ev:
            raise vol.Invalid("car_arrives: this archetype has no wallbox model; use power_w")
        coord.overlay.car_arrives(float(call.data.get("power_w", 7000)))
        return
    params = coord.package.house_params
    if wallbox not in {w.id for w in parse_wallboxes(params)}:
        raise vol.Invalid(f"car_arrives: unknown or missing wallbox {wallbox!r}")
    if ev not in {e.id for e in parse_evs(params)}:
        raise vol.Invalid(f"car_arrives: unknown or missing ev {ev!r}")
    soc = call.data.get("soc_pct")
    coord.overlay.car_arrives(
        wallbox=str(wallbox), ev=str(ev), soc_pct=None if soc is None else float(soc)
    )


def _overlay_car_leaves(coord: HouseSimCoordinator, call: ServiceCall) -> None:
    """``car_leaves`` on the overlay: named wallbox with a wallbox model, else the single car."""
    wallbox = call.data.get("wallbox")
    if not coord.has_wallbox_model:
        if wallbox:
            raise vol.Invalid("car_leaves: this archetype has no wallbox model")
        coord.overlay.car_leaves()
        return
    if wallbox not in {w.id for w in parse_wallboxes(coord.package.house_params)}:
        raise vol.Invalid(f"car_leaves: unknown or missing wallbox {wallbox!r}")
    coord.overlay.car_leaves(wallbox=str(wallbox))


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "cloud_pass"):
        return

    async def cloud_pass(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        minutes = float(call.data.get("minutes", 15))
        scale = float(call.data.get("scale", 0.2))
        coord.overlay.apply_cloud_pass(minutes=minutes, scale=scale)
        await coord.async_request_refresh()

    async def car_arrives(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        _overlay_car_arrives(coord, call)
        await coord.async_request_refresh()

    async def car_leaves(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        _overlay_car_leaves(coord, call)
        await coord.async_request_refresh()

    async def load_spike(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        minutes = float(call.data.get("minutes", 15))
        extra_kw = float(call.data.get("extra_kw", 3.0))
        coord.overlay.apply_load_spike(minutes=minutes, extra_kw=extra_kw)
        await coord.async_request_refresh()

    async def set_soc(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        soc = max(0.0, min(100.0, float(call.data["soc_pct"])))
        coord.physics = replace(coord.physics, soc_pct=soc)
        await coord.async_persist()
        await coord.async_request_refresh()

    async def set_unavailable(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        entity_id = str(call.data["entity_id"])
        minutes = float(call.data.get("minutes", 5))
        until = dt_util.utcnow().timestamp() + minutes * 60.0
        coord.unavailable_until[ha_entity_id(entity_id)] = until
        await coord.async_request_refresh()

    async def reject_writes(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        coord.reject_writes = bool(call.data.get("enabled", True))

    async def setpoint_lag(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        coord.setpoint_lag_s = max(0.0, float(call.data.get("seconds", 0)))

    async def unit_flip(call: ServiceCall) -> None:
        coord = _coordinator(hass, call)
        coord.unit_flip = bool(call.data.get("enabled", True))
        await coord.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        "cloud_pass",
        cloud_pass,
        schema=_with_archetype(
            {
                vol.Optional("minutes", default=15): vol.Coerce(float),
                vol.Optional("scale", default=0.2): vol.Coerce(float),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "car_arrives",
        car_arrives,
        schema=_with_archetype(
            {
                vol.Optional("power_w", default=7000): vol.Coerce(float),
                vol.Optional("wallbox"): cv.string,
                vol.Optional("ev"): cv.string,
                vol.Optional("soc_pct"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "car_leaves",
        car_leaves,
        schema=_with_archetype({vol.Optional("wallbox"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        "load_spike",
        load_spike,
        schema=_with_archetype(
            {
                vol.Optional("minutes", default=15): vol.Coerce(float),
                vol.Optional("extra_kw", default=3.0): vol.Coerce(float),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "set_soc",
        set_soc,
        schema=_with_archetype({vol.Required("soc_pct"): vol.Coerce(float)}),
    )
    hass.services.async_register(
        DOMAIN,
        "set_unavailable",
        set_unavailable,
        schema=_with_archetype(
            {
                vol.Required("entity_id"): cv.string,
                vol.Optional("minutes", default=5): vol.Coerce(float),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "reject_writes",
        reject_writes,
        schema=_with_archetype({vol.Optional("enabled", default=True): cv.boolean}),
    )
    hass.services.async_register(
        DOMAIN,
        "setpoint_lag",
        setpoint_lag,
        schema=_with_archetype({vol.Optional("seconds", default=0): vol.Coerce(float)}),
    )
    hass.services.async_register(
        DOMAIN,
        "unit_flip",
        unit_flip,
        schema=_with_archetype({vol.Optional("enabled", default=True): cv.boolean}),
    )
