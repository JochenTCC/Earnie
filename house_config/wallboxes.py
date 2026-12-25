"""Wallboxes ``components.wallboxes[]`` and the EV ↔ wallbox pair (multi-EV M1, D1–D3).

A wallbox is plant hardware next to the batteries: Kennung, voltage, phases, current range and
the charger bindings (``EVCS_KINDS``). The EV stays a consumer in the house profile with its own
phases and current range and ``wallbox_assignment``.

:func:`resolve_ev_pair` builds the view the runtime code reads from the EV and its fixed
wallbox: ``nominal_power_kw`` / ``min_power_kw`` of the pair, voltage and phases in
``charging_schedule``, ``charger_id`` = the wallbox and the wallbox's charger bindings under its
own Kennung (``evcs.<Wallbox>.*``, M4) merged into the EV's ``ehal_bindings``. Only the
new shape is stored; the view is never written back (:func:`split_ev_view`).

A ``dynamic`` EV (multi-EV M3) has no wallbox of its own: the loader gives it the limits of
the pair with the smallest maximum power among the wallboxes it may use (D8) and no charger
bindings (:func:`resolve_dynamic_ev_view`). The live daemon replaces that view per cycle by the
pair with the wallbox it was assigned to, or by the pool view of the free wallboxes while it is
not assigned (:func:`pool_dynamic_ev_view`, ``runtime_store.ev_assignments``, M4).
"""
from __future__ import annotations

from typing import Any

from ehal.qualified_ids import NS_EVCS, field_kind
from house_config.wallbox_catalog import (  # noqa: F401 (re-exported: public import surface)
    ASSIGNMENT_DYNAMIC,
    ASSIGNMENT_FIXED,
    EV_MAX_CURRENT_KEY,
    EV_MIN_CURRENT_KEY,
    EV_PHASES_KEY,
    LEGACY_EV_POWER_KEYS,
    LEGACY_SCHEDULE_CONVERSION_KEYS,
    UNKNOWN_VEHICLE_IMMEDIATE,
    UNKNOWN_VEHICLE_KEY,
    UNKNOWN_VEHICLE_OFF,
    UNKNOWN_VEHICLE_POLICIES,
    UNKNOWN_VEHICLE_PV_ONLY,
    VIEW_CHARGER_ID_KEY,
    VIEW_DYNAMIC_KEY,
    VIEW_POOL_KEY,
    VIEW_SCHEDULE_PHASES,
    VIEW_SCHEDULE_VOLTAGE,
    VIEW_WALLBOX_KEY,
    WALLBOXES_KEY,
    WALLBOX_ASSIGNMENT_KEY,
    is_charger_binding_key,
    load_wallboxes_for_house,
    normalize_ev_current_fields,
    normalize_wallbox,
    normalize_wallbox_assignment,
    normalize_wallboxes,
    reject_legacy_ev_fields,
    serialize_wallbox,
    wallbox_binding_key,
    wallboxes_by_id,
)

# kW of a pair = A × V × phases / 1000; the round trip kW → A → kW of a migrated pack must
# give back the stored kW, so float noise below this precision is cut (not a unit rounding).
_KW_DIGITS = 9


def _dynamic_wallbox_first_ev(consumers: list[dict[str, Any]]) -> dict[str, str]:
    """Wallbox id -> id of the first dynamic EV that may use it."""
    dynamic: dict[str, str] = {}
    for consumer in consumers:
        if str(consumer.get("type") or "") != "ev":
            continue
        for wallbox_id in dynamic_wallbox_ids(consumer):
            dynamic.setdefault(wallbox_id, str(consumer.get("id") or ""))
    return dynamic


def reject_shared_fixed_wallboxes(consumers: list[dict[str, Any]], *, profile_id: str) -> None:
    """Two EVs of one house profile at the same fixed wallbox raise (D3).

    A fixed pair is planned on its own: two cars on one wallbox would be planned as charging
    at the same time. Sharing a wallbox is ``mode: dynamic``. A wallbox is either fixed to one
    EV or open to dynamic EVs within one profile (M3). The same EV in several profiles
    (copied profiles) is no conflict.
    """
    by_wallbox: dict[str, str] = {}
    dynamic = _dynamic_wallbox_first_ev(consumers)
    for consumer in consumers:
        if str(consumer.get("type") or "") != "ev":
            continue
        wallbox_id = assigned_wallbox_id(consumer)
        if not wallbox_id:
            continue
        if wallbox_id in dynamic:
            raise ValueError(
                f"profiles '{profile_id}': Wallbox '{wallbox_id}' ist dem E-Auto "
                f"'{consumer.get('id')}' fest zugeordnet und zugleich für das dynamische "
                f"E-Auto '{dynamic[wallbox_id]}' freigegeben. Eine Wallbox ist entweder fest "
                "oder dynamisch."
            )
        other = by_wallbox.get(wallbox_id)
        if other is not None:
            raise ValueError(
                f"profiles '{profile_id}': E-Autos '{other}' und '{consumer.get('id')}' sind "
                f"beide fest der Wallbox '{wallbox_id}' zugeordnet. Eine Wallbox lädt in "
                "dieser Version ein E-Auto je Hausprofil; geteilte Wallboxen folgen mit der "
                "dynamischen Zuordnung."
            )
        by_wallbox[wallbox_id] = str(consumer.get("id") or "")


def pair_limits(ev: dict[str, Any], wallbox: dict[str, Any], *, label: str) -> dict[str, Any]:
    """Current range, phases and voltage of an (EV, wallbox) pair (D2); never clamped."""
    low = max(float(ev[EV_MIN_CURRENT_KEY]), float(wallbox[EV_MIN_CURRENT_KEY]))
    high = min(float(ev[EV_MAX_CURRENT_KEY]), float(wallbox[EV_MAX_CURRENT_KEY]))
    if low > high:
        raise ValueError(
            f"{label}: E-Auto und Wallbox '{wallbox['id']}' haben keinen gemeinsamen Ladestrom "
            f"(Mindeststrom {low} A > Höchststrom {high} A)."
        )
    phases = min(int(ev[EV_PHASES_KEY]), int(wallbox["phases"]))
    voltage = float(wallbox["voltage_v"])
    return {
        "min_current_a": low,
        "max_current_a": high,
        "phases": phases,
        "voltage_v": voltage,
        "min_power_kw": round(low * voltage * phases / 1000.0, _KW_DIGITS),
        "max_power_kw": round(high * voltage * phases / 1000.0, _KW_DIGITS),
    }


def _charger_bindings_of(wallbox: dict[str, Any]) -> dict[str, str]:
    """Charger bindings of a wallbox under its own Kennung (``evcs.<Wallbox>.<kind>``, M4).

    A bare key (``set_evcs_max_current``) is qualified with the wallbox: on an EV's view it
    would otherwise read as the EV's own (``evcs.<EV>.*``).
    """
    return {
        f"{NS_EVCS}.{wallbox['id']}.{field_kind(key)}": value
        for key, value in (wallbox.get("ehal_bindings") or {}).items()
    }


def resolve_ev_pair(
    spec: dict[str, Any],
    wallboxes: dict[str, dict[str, Any]] | None,
    *,
    label: str,
) -> None:
    """Fill the runtime view of the fixed pair into the normalized EV ``spec`` (in place).

    A dynamic EV gets the view of :func:`resolve_dynamic_ev_view` instead.
    """
    if is_dynamic_ev(spec):
        resolve_dynamic_ev_view(spec, wallboxes, label=label)
        return
    wallbox_id = spec[WALLBOX_ASSIGNMENT_KEY]["wallbox_id"]
    wallbox = (wallboxes or {}).get(wallbox_id)
    if wallbox is None:
        raise ValueError(
            f"{label}: Wallbox '{wallbox_id}' fehlt in components.json (wallboxes)."
        )
    _apply_pair_limits(spec, pair_limits(spec, wallbox, label=label))
    spec[VIEW_WALLBOX_KEY] = dict(wallbox)
    spec[VIEW_CHARGER_ID_KEY] = wallbox_id
    merged = _charger_bindings_of(wallbox)
    merged.update(spec.get("ehal_bindings") or {})
    if merged:
        spec["ehal_bindings"] = merged


def _apply_pair_limits(spec: dict[str, Any], limits: dict[str, Any]) -> None:
    spec["nominal_power_kw"] = limits["max_power_kw"]
    spec["min_power_kw"] = limits["min_power_kw"]
    sched = spec["charging_schedule"]
    sched[VIEW_SCHEDULE_VOLTAGE] = limits["voltage_v"]
    sched[VIEW_SCHEDULE_PHASES] = limits["phases"]


def resolve_dynamic_ev_view(
    spec: dict[str, Any],
    wallboxes: dict[str, dict[str, Any]] | None,
    *,
    label: str,
) -> None:
    """Loader view of a dynamic EV (in place): no wallbox of its own, no charger bindings.

    Every wallbox it may use must exist, share a current range with the car and carry an
    ``unknown_vehicle`` policy (D6). The plug signal is checked by the live daemon only
    (:func:`require_plug_signals`). The limits are those of the pair with the smallest
    maximum power (D8: a car that is not plugged in; ties by wallbox Kennung). The live
    daemon replaces this view by :func:`assigned_dynamic_ev_view` or :func:`pool_dynamic_ev_view`.
    """
    bindings = spec.get("ehal_bindings") or {}
    charger = sorted(k for k in bindings if is_charger_binding_key(k))
    if charger:
        raise ValueError(
            f"{label}: ein dynamisch zugeordnetes E-Auto hat keine Lade-Bindings "
            f"({', '.join(charger)}); sie gehören an die Wallboxen."
        )
    resolved: list[dict[str, Any]] = []
    for wallbox_id in dynamic_wallbox_ids(spec):
        wallbox = (wallboxes or {}).get(wallbox_id)
        if wallbox is None:
            raise ValueError(
                f"{label}: Wallbox '{wallbox_id}' fehlt in components.json (wallboxes)."
            )
        if not wallbox.get(UNKNOWN_VEHICLE_KEY):
            raise ValueError(
                f"wallboxes '{wallbox_id}': {UNKNOWN_VEHICLE_KEY} fehlt — Pflicht an jeder "
                "Wallbox, die ein dynamisch zugeordnetes E-Auto nutzen darf "
                f"({', '.join(UNKNOWN_VEHICLE_POLICIES)})."
            )
        resolved.append(dict(wallbox))
    smallest = min(
        resolved,
        key=lambda w: (pair_limits(spec, w, label=label)["max_power_kw"], w["id"]),
    )
    _apply_pair_limits(spec, pair_limits(spec, smallest, label=label))
    spec[VIEW_DYNAMIC_KEY] = resolved


def require_plug_signals(wallboxes: dict[str, dict[str, Any]]) -> None:
    """Live only: every wallbox open to dynamic EVs needs ``sens_evcs_connected``.

    Without the plug signal the live assignment never sees a car plug in. The config loader
    does not check it: the Scenario Explorer and backtesting assign by arrival (D9) and use no
    plug signals, so a planned wallbox in a study needs no binding.
    """
    missing = sorted(
        wallbox_id
        for wallbox_id, wallbox in wallboxes.items()
        if not wallbox_binding_key(wallbox, "sens_evcs_connected")
    )
    if missing:
        raise ValueError(
            "wallboxes "
            + ", ".join(f"'{w}'" for w in missing)
            + ": Binding sens_evcs_connected fehlt — ohne Stecker-Signal erkennt Earnie "
            "kein angestecktes Auto (EHAL-Com)."
        )


def assigned_dynamic_ev_view(consumer: dict[str, Any], wallbox_id: str) -> dict[str, Any]:
    """Live view of a dynamic EV assigned to ``wallbox_id`` (a copy; M3).

    Limits of that pair (D2), the wallbox's charger bindings under their own Kennung
    (``evcs.<Wallbox>.*``: the binding stays with the box while the car moves) and
    ``charger_id`` = the wallbox.
    """
    by_id = {w["id"]: w for w in consumer.get(VIEW_DYNAMIC_KEY) or []}
    wallbox = by_id.get(wallbox_id)
    if wallbox is None:
        raise ValueError(
            f"E-Auto '{consumer['id']}' darf Wallbox '{wallbox_id}' nicht nutzen "
            f"(wallbox_ids: {sorted(by_id)})."
        )
    out = dict(consumer)
    out["charging_schedule"] = dict(consumer["charging_schedule"])
    _apply_pair_limits(out, pair_limits(out, wallbox, label=f"E-Auto '{consumer['id']}'"))
    if not out["min_power_kw"]:
        out["min_power_kw"] = None  # MILP shape: no minimum (planning_ev_to_milp)
    out[VIEW_CHARGER_ID_KEY] = wallbox_id
    merged = _charger_bindings_of(wallbox)
    merged.update(consumer.get("ehal_bindings") or {})
    out["ehal_bindings"] = merged
    return out


def wallbox_max_power_kw(wallbox: dict[str, Any]) -> float:
    """Maximum power of a wallbox on its own (max current × voltage × phases)."""
    kw = float(wallbox[EV_MAX_CURRENT_KEY]) * float(wallbox["voltage_v"]) * int(wallbox["phases"])
    return round(kw / 1000.0, _KW_DIGITS)


def pool_dynamic_ev_view(consumer: dict[str, Any], free_wallbox_ids) -> dict[str, Any]:
    """Live view of a dynamic EV that is not assigned (a copy; M4, D8).

    :data:`VIEW_POOL_KEY` lists the wallboxes it may use that are free; the limits are those
    of the pair with the smallest maximum power among them (ties by wallbox Kennung). With no
    free wallbox the list is empty and the loader limits stay: the charging context makes the
    EV inactive (``optimizer.charging_resolve``). No charger: the EV is never written.
    """
    free = {str(w) for w in free_wallbox_ids}
    usable = [dict(w) for w in consumer.get(VIEW_DYNAMIC_KEY) or [] if w["id"] in free]
    out = dict(consumer)
    out["charging_schedule"] = dict(consumer["charging_schedule"])
    out[VIEW_POOL_KEY] = [w["id"] for w in usable]
    if not usable:
        return out
    label = f"E-Auto '{consumer['id']}'"
    smallest = min(usable, key=lambda w: (pair_limits(out, w, label=label)["max_power_kw"], w["id"]))
    _apply_pair_limits(out, pair_limits(out, smallest, label=label))
    if not out["min_power_kw"]:
        out["min_power_kw"] = None  # MILP shape: no minimum (planning_ev_to_milp)
    return out


def is_pool_ev(consumer: dict[str, Any]) -> bool:
    """True for the live view of a dynamic EV that is not assigned (:func:`pool_dynamic_ev_view`)."""
    return VIEW_POOL_KEY in consumer


def split_ev_view(consumer: dict[str, Any], out: dict[str, Any]) -> None:
    """Stored EV fields from a resolved consumer; the pair view is dropped, never written.

    A charger binding on the EV that differs from its wallbox's was edited on the view:
    that edit belongs to the wallbox (Komponenten), so it fails loud instead of being lost.
    """
    out.pop("nominal_power_kw", None)
    out.pop("min_power_kw", None)
    out.pop(VIEW_DYNAMIC_KEY, None)
    out.pop(VIEW_CHARGER_ID_KEY, None)
    out.pop(VIEW_POOL_KEY, None)
    for key in (EV_PHASES_KEY, EV_MIN_CURRENT_KEY, EV_MAX_CURRENT_KEY):
        out[key] = consumer[key]
    out[WALLBOX_ASSIGNMENT_KEY] = dict(consumer[WALLBOX_ASSIGNMENT_KEY])
    sched = dict(out.get("charging_schedule") or {})
    for key in LEGACY_SCHEDULE_CONVERSION_KEYS:
        sched.pop(key, None)
    out["charging_schedule"] = sched
    bindings = out.get("ehal_bindings")
    if not isinstance(bindings, dict):
        return
    wallbox = consumer.get(VIEW_WALLBOX_KEY) or {}
    expected = _charger_bindings_of(wallbox) if wallbox else {}
    kept: dict[str, str] = {}
    for key, value in bindings.items():
        if not is_charger_binding_key(key):
            kept[key] = value
            continue
        if expected.get(key) != value:
            raise ValueError(
                f"E-Auto '{consumer['id']}': Lade-Binding '{key}' gehört an die Wallbox "
                f"'{wallbox.get('id', '?')}' (Komponenten), nicht an das E-Auto."
            )
    if kept:
        out["ehal_bindings"] = kept
    else:
        out.pop("ehal_bindings", None)


# Import key: the voltage of a wallbox an importer creates together with its EV (one set of
# limits for car and wallbox). The save writes it to ``components.json``
# (:func:`route_evs_to_wallboxes`) and drops the key from the EV. The Hauskonfigurator edits
# wallboxes on their own tab and never sends it.
WALLBOX_VOLTAGE_FORM_KEY = "wallbox_voltage_v"


def iter_house_evs(house: Any):
    """(profile id, EV consumer) for every EV of a house document (file or view shape)."""
    for profile in _house_profile_items(house):
        if isinstance(profile, dict):
            yield from _profile_evs(profile)


def _house_profile_items(house: Any):
    profiles = house.get("profiles") if isinstance(house, dict) else None
    return list(profiles.values()) if isinstance(profiles, dict) else profiles or []


def _profile_evs(profile: dict[str, Any]):
    for key in ("consumers", "inactive_consumers"):
        for consumer in profile.get(key) or []:
            if isinstance(consumer, dict) and str(consumer.get("type") or "") == "ev":
                yield str(profile.get("id") or ""), consumer


def assigned_wallbox_id(consumer: dict[str, Any]) -> str:
    """Fixed wallbox of an EV; ``""`` for a dynamic EV or without an assignment."""
    raw = consumer.get(WALLBOX_ASSIGNMENT_KEY)
    if not isinstance(raw, dict) or raw.get("mode") == ASSIGNMENT_DYNAMIC:
        return ""
    return str(raw.get("wallbox_id") or "").strip()


def is_dynamic_ev(consumer: dict[str, Any]) -> bool:
    raw = consumer.get(WALLBOX_ASSIGNMENT_KEY)
    return isinstance(raw, dict) and raw.get("mode") == ASSIGNMENT_DYNAMIC


def dynamic_wallbox_ids(consumer: dict[str, Any]) -> list[str]:
    """Wallboxes a dynamic EV may use; ``[]`` for a fixed EV."""
    if not is_dynamic_ev(consumer):
        return []
    raw = consumer[WALLBOX_ASSIGNMENT_KEY].get("wallbox_ids") or []
    return [str(i or "").strip() for i in raw]


def evs_at_wallbox(house: Any, wallbox_id: str) -> list[tuple[str, dict[str, Any]]]:
    """(profile id, EV) of every EV whose fixed wallbox is ``wallbox_id`` or that may use it."""
    target = str(wallbox_id or "").strip()
    return [
        (pid, ev)
        for pid, ev in iter_house_evs(house)
        if assigned_wallbox_id(ev) == target or target in dynamic_wallbox_ids(ev)
    ]


def dynamic_charger_consumers(
    house: Any, components: dict | None = None
) -> list[dict[str, Any]]:
    """One charger entry per wallbox open to dynamic EVs (multi-EV M3), file or view shape.

    ``{"id": <Wallbox>, "type": "ev", "ehal_bindings": <wallbox bindings>}``: binding and
    push code treats it like an EV consumer, so its IDs are ``evcs.<Wallbox>.*``. The
    wallboxes come from ``components["wallboxes"]`` when given, else from the dynamic EVs'
    view (:data:`VIEW_DYNAMIC_KEY`). A wallbox named by a dynamic EV but missing raises.
    """
    catalog: dict[str, dict[str, Any]] = {}
    if isinstance(components, dict) and components.get(WALLBOXES_KEY) is not None:
        catalog = wallboxes_by_id(components)
    wanted: list[str] = []
    for _pid, ev in iter_house_evs(house):
        for wallbox in ev.get(VIEW_DYNAMIC_KEY) or []:
            catalog.setdefault(wallbox["id"], wallbox)
        for wallbox_id in dynamic_wallbox_ids(ev):
            if wallbox_id not in wanted:
                wanted.append(wallbox_id)
    out: list[dict[str, Any]] = []
    for wallbox_id in wanted:
        wallbox = catalog.get(wallbox_id)
        if wallbox is None:
            raise ValueError(f"Wallbox '{wallbox_id}' fehlt in components.json (wallboxes).")
        out.append(
            {
                "id": wallbox_id,
                "type": "ev",
                "ehal_bindings": dict(wallbox.get("ehal_bindings") or {}),
                VIEW_WALLBOX_KEY: dict(wallbox),
            }
        )
    return out


def check_wallbox_pairs(house: Any, wallbox: dict[str, Any]) -> None:
    """Every EV at ``wallbox`` (normalized) keeps a common current with it, else ValueError."""
    for profile_id, ev in evs_at_wallbox(house, wallbox["id"]):
        label = f"Hausprofil '{profile_id}', E-Auto '{ev.get('label') or ev.get('id')}'"
        pair_limits(normalize_ev_current_fields(ev, label=label), wallbox, label=label)


def _charger_bindings_for_wallbox(
    bindings: dict[str, Any], *, wallbox_id: str
) -> dict[str, str]:
    """Charger bindings an EV brings, under the stored spelling ``evcs.<Wallbox>.<kind>``.

    An import (or a pre-M4 editor) names them ``<kind>`` or ``evcs.<EV>.<kind>``, also next to
    the view's qualified key; any other spelling would leave ``dm6.wallbox_charger_keys``
    pending. The last address wins (an edit follows the view), an empty activation flag never
    replaces one.
    """
    from house_config.migrate_wallbox_charger_keys import canonical_charger_key

    out: dict[str, str] = {}
    for key, raw in bindings.items():
        if not is_charger_binding_key(key):
            continue
        target = canonical_charger_key(wallbox_id, key)
        value = str(raw or "").strip()
        out[target] = value or out.get(target, "")
    return out


def _drop_kind(bindings: dict[str, str], kind: str) -> None:
    for key in [k for k in bindings if field_kind(k) == kind]:
        bindings.pop(key)


def _strip_pair_view_keys(item: dict[str, Any]) -> None:
    """Pair view keys (resolve_ev_pair) dropped in place; the stored EV has currents only."""
    for key in LEGACY_EV_POWER_KEYS:
        item.pop(key, None)
    sched = item.get("charging_schedule")
    if isinstance(sched, dict):
        item["charging_schedule"] = {
            k: v for k, v in sched.items() if k not in LEGACY_SCHEDULE_CONVERSION_KEYS
        }


def _resolve_wallbox_entry(
    item: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    order: list[str],
    *,
    ev_id: str,
    wallbox_id: str,
    voltage: Any,
    charger: dict[str, str],
) -> dict[str, Any] | None:
    """The EV's wallbox entry; a new one (added to ``order``) when the EV brings its side."""
    entry = by_id.get(wallbox_id)
    if entry is not None or (voltage is None and not charger):
        return entry
    if voltage is None:
        raise ValueError(
            f"E-Auto '{ev_id}': Wallbox '{wallbox_id}' fehlt in components.json und das "
            "Formular nennt keine Spannung."
        )
    label = str(item.get("label") or ev_id).strip() or ev_id
    order.append(wallbox_id)
    return {"id": wallbox_id, "label": f"Wallbox {label}", "ehal_bindings": {}}


def _merge_view_charger_bindings(
    stored: dict[str, str],
    charger: dict[str, str],
    view_wallbox: dict[str, Any],
    *,
    ev_id: str,
    wallbox_id: str,
) -> None:
    """Only what the editor changed against the view is written: several EVs at one
    wallbox each show its bindings, an unchanged view must not undo another's edit."""
    if view_wallbox.get("id") != wallbox_id:
        raise ValueError(
            f"E-Auto '{ev_id}': die Lade-Bindings stammen von Wallbox "
            f"'{view_wallbox.get('id')}', das E-Auto ist aber Wallbox '{wallbox_id}' "
            "zugeordnet."
        )
    # The view shows them qualified (``evcs.<Wallbox>.*``); a stored bare key of the
    # same kind stays as it is unless its value changed.
    shown = _charger_bindings_of(view_wallbox)
    for key, value in charger.items():
        if shown.get(key) != value:
            _drop_kind(stored, field_kind(key))
            stored[key] = value
    for key in shown:
        if key not in charger:
            _drop_kind(stored, field_kind(key))


def _merge_import_charger_bindings(stored: dict[str, str], charger: dict[str, str]) -> None:
    # A bare stored key and the qualified incoming one are the same field.
    for key, value in charger.items():
        _drop_kind(stored, field_kind(key))
        stored[key] = value


def _write_wallbox_side(
    entry: dict[str, Any],
    item: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    *,
    is_view: bool,
    view_wallbox: dict[str, Any],
    ev_id: str,
    wallbox_id: str,
    voltage: Any,
    charger: dict[str, str],
) -> None:
    """Pair limits (an import's) and charger bindings of the EV onto its wallbox in ``by_id``."""
    from house_config.required_signal_activation import activate_wallbox_required

    entry = dict(entry)
    if voltage is not None:
        entry.update(
            voltage_v=float(voltage),
            phases=int(item[EV_PHASES_KEY]),
            min_current_a=float(item[EV_MIN_CURRENT_KEY]),
            max_current_a=float(item[EV_MAX_CURRENT_KEY]),
        )
    stored = dict(entry.get("ehal_bindings") or {})
    if is_view:
        _merge_view_charger_bindings(
            stored, charger, view_wallbox, ev_id=ev_id, wallbox_id=wallbox_id
        )
    else:
        _merge_import_charger_bindings(stored, charger)
    entry["ehal_bindings"] = stored
    by_id[wallbox_id] = activate_wallbox_required(entry)


def _route_one_ev(
    consumer: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    order: list[str],
) -> dict[str, Any]:
    item = dict(consumer)
    ev_id = str(item.get("id") or "").strip()
    if is_dynamic_ev(item):
        return _route_dynamic_ev(item)
    is_view = VIEW_WALLBOX_KEY in item
    # The view's wallbox limits are edited on the wallbox, never written back from here;
    # its bindings are what the view showed (the base of the binding diff below).
    view_wallbox = item.pop(VIEW_WALLBOX_KEY, None) or {}
    item.pop(VIEW_CHARGER_ID_KEY, None)
    voltage = item.pop(WALLBOX_VOLTAGE_FORM_KEY, None)
    if is_view:
        _strip_pair_view_keys(item)
    if WALLBOX_ASSIGNMENT_KEY not in item:
        item[WALLBOX_ASSIGNMENT_KEY] = {"mode": ASSIGNMENT_FIXED, "wallbox_id": ev_id}
    wallbox_id = str(item[WALLBOX_ASSIGNMENT_KEY].get("wallbox_id") or "").strip()
    bindings = item.get("ehal_bindings") if isinstance(item.get("ehal_bindings"), dict) else {}
    charger = _charger_bindings_for_wallbox(bindings, wallbox_id=wallbox_id)
    entry = _resolve_wallbox_entry(
        item, by_id, order, ev_id=ev_id, wallbox_id=wallbox_id, voltage=voltage, charger=charger
    )
    if entry is not None:
        _write_wallbox_side(
            entry,
            item,
            by_id,
            is_view=is_view,
            view_wallbox=view_wallbox,
            ev_id=ev_id,
            wallbox_id=wallbox_id,
            voltage=voltage,
            charger=charger,
        )
    kept = {k: v for k, v in bindings.items() if not is_charger_binding_key(k)}
    if kept:
        item["ehal_bindings"] = kept
    else:
        item.pop("ehal_bindings", None)
    return item


def _route_dynamic_ev(item: dict[str, Any]) -> dict[str, Any]:
    """Stored shape of a dynamic EV: view keys dropped; it has no wallbox side to write."""
    ev_id = str(item.get("id") or "").strip()
    is_view = VIEW_DYNAMIC_KEY in item
    item.pop(VIEW_DYNAMIC_KEY, None)
    item.pop(VIEW_CHARGER_ID_KEY, None)
    if item.pop(WALLBOX_VOLTAGE_FORM_KEY, None) is not None:
        raise ValueError(
            f"E-Auto '{ev_id}': ein dynamisch zugeordnetes E-Auto legt keine Wallbox an."
        )
    if is_view:
        _strip_pair_view_keys(item)
    bindings = item.get("ehal_bindings") if isinstance(item.get("ehal_bindings"), dict) else {}
    charger = sorted(k for k in bindings if is_charger_binding_key(k))
    if charger:
        raise ValueError(
            f"E-Auto '{ev_id}': Lade-Bindings ({', '.join(charger)}) gehören an die Wallboxen "
            "eines dynamisch zugeordneten E-Autos (Komponenten)."
        )
    return item


def route_evs_to_wallboxes(
    profiles: list[dict[str, Any]], wallboxes: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(profiles in file shape, wallboxes) for a house save.

    Editors hand back EVs as the loader showed them (pair view: kW limits, voltage / phases,
    the wallbox's charger bindings merged in) or as the form / an import built them. The save
    writes the wallbox side to ``components.json``:

    - an import's pair limits (``wallbox_voltage_v`` + the EV's phases and currents) to the
      EV's wallbox; without an assignment the EV gets its own fixed wallbox with its Kennung.
      The view's wallbox limits are never written back (the car limits are the EV's own, D2);
    - charger bindings on the EV to the wallbox (a view's changes against what it showed, an
      import's keys are added);
    - the view keys are dropped from the EV.
    """
    by_id = {str(w.get("id")): dict(w) for w in wallboxes if isinstance(w, dict)}
    order = [str(w.get("id")) for w in wallboxes if isinstance(w, dict)]
    out_profiles: list[dict[str, Any]] = []
    for profile in profiles:
        if not isinstance(profile, dict):
            out_profiles.append(profile)
            continue
        out = dict(profile)
        for key in ("consumers", "inactive_consumers"):
            if key not in out:
                continue
            out[key] = [
                _route_one_ev(c, by_id, order)
                if isinstance(c, dict) and str(c.get("type") or "") == "ev"
                else c
                for c in out.get(key) or []
            ]
        out_profiles.append(out)
    return out_profiles, [by_id[i] for i in order]
