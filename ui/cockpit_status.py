"""Status sentence of the Cockpit: what Earnie does now and why; pure, no Streamlit, no I/O."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Iterable

from optimizer.sim_chart_rows import (
    COL_BATTERIE_AKTION,
    COL_EINSPEISEVERGUETUNG,
    COL_NETZBEZUG,
    COL_PV_PROGNOSE,
    COL_VERBRAUCH_PROGNOSE,
)
from optimizer.targets import consumer_column_name
from runtime_store.live_optimization_debug import NO_PLAN_AUTOMATIK, NO_PLAN_FORECAST_FAILED

# [kW]
POWER_EPS_KW = 0.1
# [ct/kWh]
PRICE_DIFF_CT = 2.0
PRICE_REASON_DIFF_CT = 5.0
# share of the consumption, 0..1
GRID_SHARE_MINOR = 0.1
LOOKAHEAD = timedelta(hours=24)
SLOT = timedelta(minutes=15)

# value of ``StatusFacts.no_plan``: no usable snapshot
NO_PLAN_MISSING = "missing"

COL_PRICE = "Strompreis (Cent/kWh)"
COL_COMMAND = "Steuerbefehl"


@dataclass(frozen=True)
class PlanSlot:
    """One 15-minute slot of the live plan, in the plan's own sign convention."""

    start: datetime
    price_ct: float
    feed_in_ct: float | None
    pv_kw: float
    load_kw: float
    battery_kw: float  # [kW], > 0 charges, < 0 discharges
    grid_kw: float  # [kW], > 0 buys, < 0 sells
    battery_command: str
    ev_kw: float
    heat_kw: float


@dataclass(frozen=True)
class StatusFacts:
    now: datetime
    connected: bool
    absent: bool
    no_plan: str | None  # NO_PLAN_* of the snapshot, NO_PLAN_MISSING, or None
    slots: tuple[PlanSlot, ...]  # from the slot that contains ``now`` on; empty with no_plan
    # every EV reads „not plugged in“
    ev_unplugged: bool = False
    cloud_pct: float | None = None  # forecast cloud cover now [%]; None: not known
    outdoor_c: float | None = None  # forecast outdoor temperature now [°C]; None: not known
    silent: bool = False  # Silent mode: the plan is not sent to the plant
    awaits_confirmation: bool = False  # MQTT, setpoints not allowed yet
    # False: the battery charges from the grid although the plan does not want it
    grid_charge_planned: bool = True


@dataclass(frozen=True)
class CockpitStatus:
    icon: str
    sentence: str
    reason: str
    rule: str


# --- snapshot → facts


def _is_ev(consumer: dict) -> bool:
    from optimizer.targets import _consumer_is_ev

    return _consumer_is_ev(consumer)


def _is_house_heat(consumer: dict) -> bool:
    from optimizer.thermal_flex_base import is_thermal_flex_consumer

    return is_thermal_flex_consumer(consumer)


def _sum_columns(row: dict, columns: Iterable[str]) -> float:
    return sum(float(row.get(col) or 0.0) for col in columns)


def _slot_from_row(row: dict, ev_cols: list[str], heat_cols: list[str]) -> PlanSlot:
    start = datetime.fromisoformat(str(row["slot_datetime"]))
    feed_in = row.get(COL_EINSPEISEVERGUETUNG)
    return PlanSlot(
        start=start,
        price_ct=float(row[COL_PRICE]),
        feed_in_ct=None if feed_in is None else float(feed_in),
        pv_kw=float(row[COL_PV_PROGNOSE]),
        load_kw=float(row[COL_VERBRAUCH_PROGNOSE]),
        battery_kw=float(row[COL_BATTERIE_AKTION]),
        grid_kw=float(row[COL_NETZBEZUG]),
        battery_command=str(row.get(COL_COMMAND) or ""),
        ev_kw=_sum_columns(row, ev_cols),
        heat_kw=_sum_columns(row, heat_cols),
    )


def value_at(by_hour: dict[str, float], now: datetime) -> float | None:
    """Value of the hour next to ``now`` (UTC ISO keys); ``None`` when none is within an hour."""
    near = {abs(datetime.fromisoformat(hour) - now): value for hour, value in by_hour.items()}
    if not near or min(near) > timedelta(hours=1):
        return None
    return float(near[min(near)])


def status_facts_from_snapshot(
    snapshot: dict[str, Any] | None,
    consumers: list[dict],
    *,
    now: datetime,
    connected: bool,
    absent: bool,
    fresh: bool,
) -> StatusFacts:
    """Facts for ``cockpit_status`` from a live snapshot; ``now`` must be timezone-aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    cloud_pct = value_at((snapshot or {}).get("cloud_cover_pct") or {}, now)
    outdoor_c = value_at((snapshot or {}).get("outdoor_temp_c") or {}, now)

    def _facts(no_plan: str | None, slots: tuple[PlanSlot, ...] = ()) -> StatusFacts:
        return StatusFacts(
            now=now, connected=connected, absent=absent, no_plan=no_plan, slots=slots, cloud_pct=cloud_pct,
            outdoor_c=outdoor_c,
        )

    if not snapshot or not fresh:
        return _facts(NO_PLAN_MISSING)
    reason = snapshot.get("no_plan")
    if reason:
        return _facts(str(reason))
    ev_cols = [consumer_column_name(c) for c in consumers if _is_ev(c)]
    heat_cols = [consumer_column_name(c) for c in consumers if _is_house_heat(c)]
    rows = [r for r in snapshot.get("simulation_rows") or [] if isinstance(r, dict)]
    slots = sorted(
        (_slot_from_row(r, ev_cols, heat_cols) for r in rows if r.get("slot_datetime")),
        key=lambda s: s.start,
    )
    current = [s for s in slots if s.start <= now < s.start + SLOT]
    if not current:
        return _facts(NO_PLAN_MISSING)
    return _facts(None, tuple(s for s in slots if s.start >= current[0].start))


def with_live_power(
    facts: StatusFacts, power: dict[str, float], *, ev_kw: float | None, heat_kw: float | None
) -> StatusFacts:
    """``facts`` with the measured power [kW] in the current slot; ``power["battery"]`` > 0 discharges."""
    if not facts.slots:
        return facts
    planned = facts.slots[0]
    current = replace(
        planned,
        pv_kw=power["pv"],
        load_kw=power["house"],
        battery_kw=-power["battery"],
        grid_kw=power["grid"],
        ev_kw=planned.ev_kw if ev_kw is None or facts.ev_unplugged else ev_kw,
        heat_kw=planned.heat_kw if heat_kw is None else heat_kw,
    )
    return replace(
        facts,
        slots=(current, *facts.slots[1:]),
        grid_charge_planned=planned.battery_kw > POWER_EPS_KW and planned.grid_kw > POWER_EPS_KW,
    )


# --- wording helpers


def _ct(value: float) -> str:
    return f"{round(value):d} ct"


def _time(when: datetime, now: datetime) -> str:
    clock = f"{when.hour} Uhr" if when.minute == 0 else f"{when.hour}:{when.minute:02d} Uhr"
    days = (when.date() - now.date()).days
    if days == 1:
        return f"morgen {clock}"
    if days > 1:
        return f"{when:%d.%m.} {clock}"
    return clock


def _ahead(facts: StatusFacts) -> list[PlanSlot]:
    first = facts.slots[0].start
    return [s for s in facts.slots[1:] if s.start < first + LOOKAHEAD]


def _later_peak(facts: StatusFacts) -> PlanSlot | None:
    later = _ahead(facts)
    if not later:
        return None
    top = max(s.price_ct for s in later)
    if top < facts.slots[0].price_ct + PRICE_REASON_DIFF_CT:
        return None
    return next(s for s in later if s.price_ct == top)


def _sun_surplus(slot: PlanSlot) -> bool:
    return (
        slot.grid_kw <= POWER_EPS_KW
        and slot.battery_kw >= -POWER_EPS_KW
        and slot.pv_kw > POWER_EPS_KW
    )


def _own_supply_reason(slot: PlanSlot) -> str | None:
    consumption_kw = slot.pv_kw + slot.grid_kw - slot.battery_kw
    if slot.grid_kw > max(POWER_EPS_KW, GRID_SHARE_MINOR * consumption_kw):
        return None
    from_battery = min(slot.grid_kw, 0.0) - slot.battery_kw > POWER_EPS_KW
    from_sun = slot.pv_kw > POWER_EPS_KW
    if from_sun and from_battery:
        return "Der Strom dafür kommt von der Sonne und aus der Batterie."
    if from_battery:
        return "Der Strom dafür kommt aus der Batterie."
    if from_sun:
        return "Der Strom dafür kommt von der Sonne."
    return "Dafür muss Earnie gerade keinen Strom kaufen."


def _peak_reason(facts: StatusFacts, fallback: str) -> str:
    peak = _later_peak(facts)
    if peak is None:
        return fallback
    now_slot = facts.slots[0]
    return (
        f"Jetzt kostet der Strom {_ct(now_slot.price_ct)}, "
        f"ab {_time(peak.start, facts.now)} {_ct(peak.price_ct)}."
    )


# --- rules


def _rule_state(facts: StatusFacts) -> CockpitStatus | None:
    if not facts.connected:
        return CockpitStatus(
            "⚠️",
            "Earnie erreicht deine Anlage gerade nicht.",
            "Batterie und Geräte regeln sich selbst. Es geht nichts kaputt, du sparst nur "
            "gerade nicht.",
            "connection_lost",
        )
    if facts.no_plan == NO_PLAN_AUTOMATIK:
        return CockpitStatus(
            "⏸️",
            "Earnie hat gerade keinen Plan.",
            "Die Geräte laufen im Normalbetrieb, bis der nächste Plan steht.",
            "no_plan",
        )
    if facts.no_plan == NO_PLAN_FORECAST_FAILED:
        return CockpitStatus(
            "⏸️",
            "Earnie hat geplant, kann den Plan aber gerade nicht zeigen.",
            "Die Anzeige kommt mit dem nächsten Plan zurück.",
            "plan_not_shown",
        )
    if facts.no_plan is not None:
        return CockpitStatus(
            "⏸️",
            "Earnie hat noch keinen aktuellen Plan.",
            "Der Plan wird alle 15 Minuten neu gerechnet.",
            "plan_missing",
        )
    if facts.awaits_confirmation:
        return CockpitStatus(
            "👀",
            "Earnie beobachtet nur und steuert nichts (Backend MQTT).",
            "Sollwerte über MQTT gibst du auf der Seite „Optimierer-Dienst“ frei.",
            "silent",
        )
    if facts.silent:
        return CockpitStatus(
            "👀",
            "Earnie beobachtet nur und steuert nichts (Silent).",
            "Umschalten kannst du das auf der Seite „Optimierer-Dienst“.",
            "silent",
        )
    if facts.absent:
        return CockpitStatus(
            "🏖️",
            "Du bist abwesend, Earnie spart für dich.",
            "Geräte, die bei Abwesenheit pausieren, bleiben aus, bis du zurück bist.",
            "absent",
        )
    return None


def _charges_from_grid(slot: PlanSlot) -> bool:
    return (
        slot.battery_kw > POWER_EPS_KW
        and slot.grid_kw > POWER_EPS_KW
        and slot.grid_kw >= slot.battery_kw / 2
    )


def _rule_battery_grid(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if not facts.grid_charge_planned or not _charges_from_grid(now_slot):
        return None
    return CockpitStatus(
        "🔌",
        "Earnie lädt die Batterie mit günstigem Netzstrom.",
        _peak_reason(facts, f"Strom kostet jetzt nur {_ct(now_slot.price_ct)}."),
        "battery_grid",
    )


def _rule_ev_charging(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if now_slot.ev_kw <= POWER_EPS_KW:
        return None
    if facts.ev_unplugged:
        return CockpitStatus(
            "🚗",
            "Das Auto lädt, sobald es angesteckt ist.",
            "Earnie hat das Laden für jetzt eingeplant.",
            "ev_charging",
        )
    if _sun_surplus(now_slot):
        return CockpitStatus(
            "🚗",
            "Das Auto lädt gerade mit Sonnenstrom.",
            "Die Sonne liefert mehr, als das Haus braucht.",
            "ev_charging",
        )
    own_supply = _own_supply_reason(now_slot)
    if own_supply is not None:
        return CockpitStatus("🚗", "Das Auto lädt gerade.", own_supply, "ev_charging")
    cheaper = [s for s in _ahead(facts) if s.price_ct <= now_slot.price_ct - PRICE_DIFF_CT]
    reason = (
        f"Jetzt kostet der Strom {_ct(now_slot.price_ct)}, günstiger wird er in den nächsten "
        "Stunden nicht."
        if not cheaper
        else "So ist das Auto rechtzeitig geladen."
    )
    return CockpitStatus("🚗", "Das Auto lädt gerade.", reason, "ev_charging")


def _rule_heat_pump(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if now_slot.heat_kw <= POWER_EPS_KW:
        return None
    if _sun_surplus(now_slot):
        return CockpitStatus(
            "♨️",
            "Die Wärmepumpe heizt mit Sonnenstrom vor.",
            "Die Sonne liefert mehr, als das Haus braucht. Die Wärme hält bis später.",
            "heat_pump",
        )
    own_supply = _own_supply_reason(now_slot)
    if own_supply is not None:
        return CockpitStatus("♨️", "Die Wärmepumpe heizt gerade.", own_supply, "heat_pump")
    peak = _later_peak(facts)
    if peak is not None:
        return CockpitStatus(
            "♨️",
            "Die Wärmepumpe heizt jetzt vor.",
            _peak_reason(facts, ""),
            "heat_pump",
        )
    return CockpitStatus(
        "♨️",
        "Die Wärmepumpe heizt gerade.",
        f"Das Haus braucht Wärme, und der Strom kostet jetzt {_ct(now_slot.price_ct)}.",
        "heat_pump",
    )


def _rule_battery_unplanned(facts: StatusFacts) -> CockpitStatus | None:
    if facts.grid_charge_planned or not _charges_from_grid(facts.slots[0]):
        return None
    return CockpitStatus(
        "🔌",
        "Die Batterie lädt gerade aus dem Netz.",
        "Earnie hat das nicht geplant. Meist regelt der Wechselrichter nur kurz nach.",
        "battery_unplanned",
    )


def _rule_battery_pv(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if now_slot.battery_kw <= POWER_EPS_KW:
        return None
    peak = _later_peak(facts)
    reason = (
        "Die Sonne liefert mehr, als das Haus braucht."
        if peak is None
        else f"Den Strom nutzt Earnie ab {_time(peak.start, facts.now)}, wenn er "
        f"{_ct(peak.price_ct)} kostet."
    )
    return CockpitStatus("☀️", "Die Sonne lädt gerade die Batterie.", reason, "battery_pv")


def _rule_battery_hold(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if "Entladesperre" not in now_slot.battery_command or now_slot.battery_kw < -POWER_EPS_KW:
        return None
    return CockpitStatus(
        "🔋",
        "Earnie hält die Batterie für später voll.",
        _peak_reason(facts, "Den Strom braucht das Haus später dringender."),
        "battery_hold",
    )


def _rule_battery_supplies(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    if now_slot.battery_kw >= -POWER_EPS_KW:
        return None
    return CockpitStatus(
        "🔋",
        "Die Batterie versorgt gerade das Haus.",
        f"Strom aus dem Netz würde jetzt {_ct(now_slot.price_ct)} kosten.",
        "battery_supplies",
    )


def _rule_ev_waiting(facts: StatusFacts) -> CockpitStatus | None:
    now_slot = facts.slots[0]
    start = next((s for s in _ahead(facts) if s.ev_kw > POWER_EPS_KW), None)
    if start is None:
        return None
    if start.price_ct <= now_slot.price_ct - PRICE_REASON_DIFF_CT:
        reason = (
            f"Dann kostet der Strom {_ct(start.price_ct)} statt jetzt {_ct(now_slot.price_ct)}."
        )
    elif _sun_surplus(start):
        reason = "Dann reicht die Sonne zum Laden."
    else:
        reason = "So ist das Auto rechtzeitig geladen."
    when = _time(start.start, facts.now)
    sentence = (
        f"Das Auto lädt ab {when}, sobald es angesteckt ist."
        if facts.ev_unplugged
        else f"Das Auto lädt ab {when}."
    )
    return CockpitStatus("🚗", sentence, reason, "ev_waiting")


def _rule_quiet(facts: StatusFacts) -> CockpitStatus:
    now_slot = facts.slots[0]
    if now_slot.grid_kw <= POWER_EPS_KW and now_slot.pv_kw > POWER_EPS_KW:
        if now_slot.grid_kw < -POWER_EPS_KW and now_slot.feed_in_ct is not None:
            reason = f"Den Überschuss verkauft Earnie für {_ct(now_slot.feed_in_ct)}."
        else:
            reason = "Für das Haus muss Earnie gerade keinen Strom kaufen."
        return CockpitStatus(
            "☀️", "Alles ruhig: Die Sonne deckt den Hausverbrauch.", reason, "sun_covers"
        )
    return CockpitStatus(
        "🏠",
        "Das Haus nimmt gerade Strom aus dem Netz.",
        f"Strom kostet jetzt {_ct(now_slot.price_ct)}, mehr ist gerade nicht zu tun.",
        "grid_supplies",
    )


_DEVICE_RULES = (
    _rule_battery_grid,
    _rule_ev_charging,
    _rule_heat_pump,
    _rule_battery_unplanned,
    _rule_battery_pv,
    _rule_battery_hold,
    _rule_battery_supplies,
    _rule_ev_waiting,
)


def cockpit_status(facts: StatusFacts) -> CockpitStatus:
    """The status sentence for ``facts``; ValueError without a current slot and without ``no_plan``."""
    state = _rule_state(facts)
    if state is not None:
        return state
    if not facts.slots:
        raise ValueError("StatusFacts without no_plan must carry the current slot")
    for rule in _DEVICE_RULES:
        status = rule(facts)
        if status is not None:
            return status
    return _rule_quiet(facts)
