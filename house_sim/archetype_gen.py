"""HouseSim archetype generator — Earnie pack → S4 archetype directory (HA Testbed P1).

From the activated ``ehal_bindings`` keys of ``house_profiles.json`` +
``components.json`` it writes an archetype in the layout ``load_archetype`` reads
(``entities.json``, ``ehal.ha.entities.json``, ``house_params.json``,
``pv_series.json``) plus ``placeholders.json`` (``ehal_id`` → ``entity_id``, the
single source for filling the carrier YAML) and ``meta.json``.

Design (internal doc ha-contract-testbed §3b):

* Physics looks up *flat* field names; the generator emits flat keys for the
  physical subset, so ``house_sim/core`` stays untouched and ``ehal``-free.
* Only grid, PV (one inverter), one house battery and the wallboxes are physical.
  With ``components.wallboxes`` (data model 6) every wallbox with activated
  ``evcs.<id>.*`` signals and every EV run on the wallbox / EV model of
  ``house_sim/core/evcs.py``; an older pack keeps one flat wallbox power.
  Every other signal gets an explicit static value, listed in ``meta.json``.
  S4 serves static values only from numbers, so static *reads* are ``number``
  entities seeded from the fixture state.
* The pack must be canonical (PV per inverter, ``ess.<id>.sens_ess_power`` for
  grid-tied house batteries). Missing required inputs abort; nothing is
  defaulted silently.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ehal.push_signals import Signal
from ehal.qualified_ids import field_kind, parse_qualified_id
from ehal.required_signals import grid_tied_house_batteries, inverter_has_attached_pv
from house_sim.archetype_entities import (  # noqa: F401  (re-exported)
    STATIC_READ_VALUES,
    STATIC_WRITE_INITIAL,
    StaticSpec,
    _EntityRegistry,
    _limit_w,
    _positive,
    _register_reads,
    _register_writes,
    _with_entity_ids,
)
from house_sim.archetype_wallbox import _pack_evs, _wallbox_model  # noqa: F401  (re-exported)
from house_sim.contract import (
    ContractBundle,
    build_contract,
)
from house_sim.core.archetype import TELEMETRY_PROJECTION
from integrations.ha_units import field_quantity

GENERATOR_VERSION = 1
HOURS_PER_YEAR = 8760.0
# Synthetic PV day: sin² bell, peak = fraction × installed kWp.
PV_PEAK_FRACTION = 0.8
DEFAULT_PV_POINTS = 48
DEFAULT_INITIAL_SOC_PCT = 50.0
BATTERY_TYPE_HOUSE = "house"

ARCHETYPE_FILES = (
    "entities.json",
    "ehal.ha.entities.json",
    "house_params.json",
    "pv_series.json",
    "placeholders.json",
    "meta.json",
)

# Physics flat key ← plant/grid kinds (same name on both sides).
_GRID_PHYSICAL = frozenset(
    {"sens_grid_power_active", "sens_grid_energy_import", "sens_grid_energy_export"}
)
_ESS_PHYSICAL = frozenset(
    {
        "sens_ess_soc",
        "sens_ess_power",
        "set_ess_active_power",
        "set_ess_charge_power_limit",
        "set_ess_discharge_power_limit",
    }
)
_PV_FLAT = "sens_pv_production_active"
_BATTERY_ENERGY = {
    "sens_ess_energy_charge": "charge",
    "sens_ess_energy_discharge": "discharge",
}


@dataclass
class GeneratedArchetype:
    """In-memory result; ``write_archetype`` puts it on disk."""

    entities: dict[str, Any]
    ehal_entities: dict[str, Any]
    house_params: dict[str, Any]
    pv_series: dict[str, Any]
    placeholders: dict[str, str]
    meta: dict[str, Any]
    bundle: ContractBundle = field(repr=False, default=None)  # type: ignore[assignment]

    def files(self) -> dict[str, Any]:
        return {
            "entities.json": self.entities,
            "ehal.ha.entities.json": self.ehal_entities,
            "house_params.json": self.house_params,
            "pv_series.json": self.pv_series,
            "placeholders.json": self.placeholders,
            "meta.json": self.meta,
        }


def load_pack(config_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read ``house_profiles.json`` + ``components.json`` (as ``ha_carrier_yaml_gen``)."""
    house = json.loads((config_dir / "house_profiles.json").read_text(encoding="utf-8"))
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    return house, components


def pack_sha256(house: dict[str, Any], components: dict[str, Any]) -> str:
    blob = json.dumps(
        {"house_profiles": house, "components": components},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --- canonical pack checks ---------------------------------------------------


def _check_canonical(bundle: ContractBundle) -> None:
    house, components = bundle.house, bundle.components
    read_ids = {s.ehal_id for s in bundle.read_signals}
    _check_no_plant_pv_flat(house)
    _check_inverter_pv_signals(components, read_ids)
    _check_house_battery_signals(components, read_ids)


def _check_no_plant_pv_flat(house: dict[str, Any]) -> None:
    plant_bindings = (house.get("plant") or {}).get("ehal_bindings") or {}
    if any(field_kind(k) == _PV_FLAT for k in plant_bindings):
        raise ValueError(
            "pack is not canonical: plant sens_pv_production_active is retired "
            "(PV is bound per inverter as inv.<id>.sens_inv_power_pv). "
            "Run python -m scripts.migrate_config first."
        )


def _check_inverter_pv_signals(components: dict[str, Any], read_ids: set[str]) -> None:
    pv_systems = components.get("pv_systems") or []
    for inv in components.get("inverters") or []:
        iid = str(inv.get("id") or "").strip()
        if inverter_has_attached_pv(iid, pv_systems) and f"inv.{iid}.sens_inv_power_pv" not in read_ids:
            raise ValueError(
                f"pack is not canonical: inverter {iid!r} has attached PV but "
                f"inv.{iid}.sens_inv_power_pv is not activated "
                "(python -m scripts.migrate_config)."
            )


def _check_house_battery_signals(components: dict[str, Any], read_ids: set[str]) -> None:
    for bat in grid_tied_house_batteries(
        components.get("batteries") or [], components.get("inverters") or []
    ):
        bid = str(bat.get("id") or "").strip()
        for kind in ("sens_ess_soc", "sens_ess_power"):
            if f"ess.{bid}.{kind}" not in read_ids:
                raise ValueError(
                    f"pack is not canonical: grid-tied house battery {bid!r} "
                    f"needs ess.{bid}.{kind} activated (python -m scripts.migrate_config)."
                )


# --- physical selection ------------------------------------------------------


def _house_batteries(components: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        b
        for b in components.get("batteries") or []
        if str(b.get("type") or BATTERY_TYPE_HOUSE).strip().lower() == BATTERY_TYPE_HOUSE
    ]


def _physical_battery(components: dict[str, Any]) -> dict[str, Any] | None:
    batteries = _house_batteries(components)
    if len(batteries) > 1:
        ids = ", ".join(str(b.get("id")) for b in batteries)
        raise ValueError(
            f"archetype physics models exactly one house battery, pack has {len(batteries)} ({ids})"
        )
    return batteries[0] if batteries else None


def _battery_capacity_kwh(battery: dict[str, Any] | None, override: float | None) -> tuple[float, str]:
    if override is not None:
        return _positive(override, "--battery-kwh"), "argument"
    if battery is None:
        raise ValueError(
            "no house battery in the pack and no --battery-kwh: the simulator physics needs a battery capacity"
        )
    if battery.get("battery_capacity_kwh") in (None, ""):
        raise ValueError(
            f"battery {battery.get('id')!r} has no battery_capacity_kwh; pass --battery-kwh"
        )
    return _positive(battery["battery_capacity_kwh"], f"battery {battery.get('id')!r} battery_capacity_kwh"), "components.json"


def _load_kw(house: dict[str, Any], override: float | None) -> tuple[float, str]:
    if override is not None:
        number = float(override)
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"--load-kw must be >= 0, got {override!r}")
        return number, "argument"
    profiles = house.get("profiles") or {}
    items = list(profiles.values()) if isinstance(profiles, dict) else list(profiles)
    annual = [p for p in items if isinstance(p, dict) and p.get("annual_kwh") not in (None, "")]
    if len(annual) != 1:
        raise ValueError(
            f"cannot derive the base load: {len(annual)} profiles with annual_kwh "
            "(need exactly one); pass --load-kw"
        )
    kwh = _positive(annual[0]["annual_kwh"], f"profile {annual[0].get('id')!r} annual_kwh")
    return round(kwh / HOURS_PER_YEAR, 4), f"profile {annual[0].get('id')!r} annual_kwh / {HOURS_PER_YEAR:g}"


def _pv_series(components: dict[str, Any], points: int) -> tuple[list[float], float]:
    if points < 2:
        raise ValueError("--pv-points must be >= 2")
    systems = components.get("pv_systems") or []
    if not systems:
        return [0.0], 0.0
    kwp = 0.0
    for pv in systems:
        kwp += _positive(pv.get("kwp"), f"pv_system {pv.get('id')!r} kwp")
    peak = kwp * PV_PEAK_FRACTION
    series = [round(peak * math.sin(math.pi * (i + 0.5) / points) ** 2, 4) for i in range(points)]
    return series, kwp


def _pv_signal_ids(reads: list[Signal], kwp: float) -> list[str]:
    """The one activated inverter PV signal (or none without PV systems)."""
    pv_ids = [s.ehal_id for s in reads if field_kind(s.ehal_id) == "sens_inv_power_pv"]
    if len(pv_ids) > 1:
        raise ValueError(
            "archetype physics models one PV source, pack activates "
            f"{len(pv_ids)} inverter PV signals ({', '.join(pv_ids)})"
        )
    if kwp > 0 and not pv_ids:
        raise ValueError("pack has PV systems but no inv.<id>.sens_inv_power_pv activated")
    return pv_ids


def _physical_target(
    ehal_id: str, pv_ids: list[str], phys_bid: str | None, evcs_ids: list[str]
) -> tuple[str, str] | None:
    """``("physical", flat key)`` / ``("battery_energy", direction)`` or ``None`` (static)."""
    kind = field_kind(ehal_id)
    parsed = parse_qualified_id(ehal_id)
    ns = parsed.namespace if parsed else None
    if ns == "grid" and kind in _GRID_PHYSICAL:
        return "physical", kind
    if ns is None and kind == "sens_pv_energy":
        return "physical", kind
    if ehal_id in pv_ids:
        return "physical", _PV_FLAT
    own_battery = ns == "ess" and parsed.kennung == phys_bid
    if own_battery and kind in _ESS_PHYSICAL:
        return "physical", kind
    if own_battery and kind in _BATTERY_ENERGY:
        return "battery_energy", _BATTERY_ENERGY[kind]
    if evcs_ids and ehal_id == evcs_ids[0]:
        return "physical", kind
    return None


def _physical_signals(
    signals: list[Signal], pv_ids: list[str], phys_bid: str | None, evcs_ids: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Physical flat key → ehal_id and battery charge/discharge → ehal_id."""
    targets: dict[str, dict[str, str]] = {"physical": {}, "battery_energy": {}}
    for sig in signals:
        target = _physical_target(sig.ehal_id, pv_ids, phys_bid, evcs_ids)
        if target is not None:
            targets[target[0]][target[1]] = sig.ehal_id
    physical = targets["physical"]
    for flat, ehal_id in physical.items():
        proj_qty = TELEMETRY_PROJECTION.get(flat, (None, None, None))[1]
        if flat in TELEMETRY_PROJECTION and field_quantity(field_kind(ehal_id)) != proj_qty:
            raise ValueError(f"{ehal_id}: quantity does not match physics field {flat}")
    return physical, targets["battery_energy"]


def _self_consumption_params(
    battery: dict[str, Any] | None, physical: dict[str, str]
) -> dict[str, Any]:
    """ESS fallback params when the battery has no active power setpoint (empty otherwise)."""
    if battery is None or "set_ess_active_power" in physical:
        return {}
    params: dict[str, Any] = {"ess_fallback": "self_consumption"}
    if "set_ess_charge_power_limit" not in physical:
        params["ess_max_charge_w"] = _limit_w(battery, "battery_max_charge_power_kw", "self_consumption")
    if "set_ess_discharge_power_limit" not in physical:
        params["ess_max_discharge_w"] = _limit_w(battery, "battery_max_discharge_power_kw", "self_consumption")
    return params


def _meta_notes(wallbox_model: bool) -> list[str]:
    return [
        "Static reads are number entities: S4 serves static values from numbers only.",
        "Setpoints are numbers (carrier writes via number.set_value); switch/select setpoints are not modelled.",
        (
            "Wallboxes of components.wallboxes and all EVs use the wallbox model "
            "(current setpoint, charge power, plug state, car SoC); cars are plugged in "
            "with the service car_arrives(wallbox=<Kennung>, ev=<Kennung>)."
            if wallbox_model
            else "Wallboxes beyond the first are static (pack without components.wallboxes)."
        ),
        "All non-physical signals are static; consumer loads are not simulated.",
    ]


def generate_archetype(
    house: dict[str, Any],
    components: dict[str, Any],
    *,
    battery_kwh: float | None = None,
    load_kw: float | None = None,
    initial_soc_pct: float = DEFAULT_INITIAL_SOC_PCT,
    static_overrides: dict[str, str] | None = None,
    pv_points: int = DEFAULT_PV_POINTS,
    ev_initial_soc_pct: float = DEFAULT_INITIAL_SOC_PCT,
) -> GeneratedArchetype:
    """Build the archetype for a pack; raises ``ValueError`` on anything missing."""
    overrides = dict(static_overrides or {})
    bundle = build_contract(house, components)
    _check_canonical(bundle)
    reads, writes = bundle.read_signals, bundle.write_signals
    if not reads and not writes:
        raise ValueError("pack has no activated signals")
    if not 0.0 <= float(initial_soc_pct) <= 100.0:
        raise ValueError(f"initial SoC must be within 0..100 %, got {initial_soc_pct!r}")

    battery = _physical_battery(components)
    phys_bid = str(battery.get("id")) if battery else None
    capacity, capacity_src = _battery_capacity_kwh(battery, battery_kwh)
    base_load, load_src = _load_kw(house, load_kw)
    series, kwp = _pv_series(components, pv_points)

    pv_ids = _pv_signal_ids(reads, kwp)
    if not 0.0 <= float(ev_initial_soc_pct) <= 100.0:
        raise ValueError(f"EV initial SoC must be within 0..100 %, got {ev_initial_soc_pct!r}")
    model_wallboxes, model_evs, model_roles = _wallbox_model(
        house,
        components,
        {s.ehal_id for s in reads + writes},
        ev_initial_soc_pct,
    )
    # Without a wallbox model (pack before data model 6) the first wallbox power is the
    # flat physics field, as before.
    evcs_ids = (
        []
        if model_wallboxes
        else sorted(s.ehal_id for s in reads if field_kind(s.ehal_id) == "sens_evcs_active_power")
    )
    physical, battery_energy = _physical_signals(reads + writes, pv_ids, phys_bid, evcs_ids)

    reg = _EntityRegistry()
    physical_ids = set(physical.values()) | set(battery_energy.values())
    _register_reads(
        reg,
        reads,
        model_roles=model_roles,
        physical_ids=physical_ids,
        initial_soc_pct=initial_soc_pct,
        ev_initial_soc_pct=ev_initial_soc_pct,
        components=components,
        overrides=overrides,
    )
    _register_writes(reg, writes, model_roles=model_roles, physical_ids=physical_ids, battery=battery)
    reg.check_unique()
    entity_by_ehal = reg.by_ehal

    ehal_map = {flat: entity_by_ehal[eid] for flat, eid in physical.items()}
    sign = {k: "ehal" for k in ehal_map if k != "sens_ess_soc"}
    house_params: dict[str, Any] = {
        "battery_capacity_kwh": capacity,
        "initial_soc_pct": float(initial_soc_pct),
        "load_kw": base_load,
        "initial_evcs_power_w": 0.0,
    }
    if model_wallboxes:
        house_params["wallboxes"] = _with_entity_ids(model_wallboxes, entity_by_ehal)
        house_params["evs"] = _with_entity_ids(model_evs, entity_by_ehal)
    if battery_energy:
        house_params["battery_energy_entities"] = {
            direction: entity_by_ehal[eid] for direction, eid in battery_energy.items()
        }
    fallback = _self_consumption_params(battery, physical)
    self_consumption = bool(fallback)
    house_params.update(fallback)

    meta = {
        "title": "Generated from an Earnie configuration pack (HA Testbed P1)",
        "generator": "house_sim.archetype_gen",
        "generator_version": GENERATOR_VERSION,
        "source_pack_sha256": pack_sha256(house, components),
        "physical": {flat: {"ehal_id": eid, "entity_id": entity_by_ehal[eid]} for flat, eid in sorted(physical.items())},
        "physical_battery_energy": {d: entity_by_ehal[e] for d, e in sorted(battery_energy.items())},
        "physical_wallboxes": {
            eid: {"owner": r.owner, "id": r.owner_id, "role": r.role, "entity_id": entity_by_ehal[eid]}
            for eid, r in sorted(model_roles.items())
        },
        "static_signals": sorted(reg.static_signals, key=lambda s: s["ehal_id"]),
        "params": {
            "battery_capacity_kwh": {"value": capacity, "source": capacity_src},
            "load_kw": {"value": base_load, "source": load_src},
            "initial_soc_pct": {"value": float(initial_soc_pct), "source": "argument"},
            "pv": {
                "kwp": kwp,
                "peak_fraction": PV_PEAK_FRACTION,
                "points": len(series),
                "inverter_signal": pv_ids[0] if pv_ids else None,
            },
            "ess_fallback": "self_consumption" if self_consumption else None,
            "ev_initial_soc_pct": (
                {"value": float(ev_initial_soc_pct), "source": "argument"} if model_evs else None
            ),
        },
        "notes": _meta_notes(bool(model_wallboxes)),
    }

    return GeneratedArchetype(
        entities={"devices": reg.devices(), "entities": reg.entities},
        ehal_entities={"entities": ehal_map, "sign": sign},
        house_params=house_params,
        pv_series={"kw": series},
        placeholders=dict(sorted(entity_by_ehal.items())),
        meta=meta,
        bundle=bundle,
    )


def write_archetype(archetype: GeneratedArchetype, out_dir: Path) -> list[Path]:
    """Write the archetype files into ``out_dir`` (created if missing)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, doc in archetype.files().items():
        path = out_dir / name
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written
