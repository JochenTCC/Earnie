"""Status sentence of the Cockpit: one test per rule, priority, no-plan cases."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from runtime_store.live_optimization_debug import NO_PLAN_AUTOMATIK, NO_PLAN_FORECAST_FAILED
from ui.cockpit_status import (
    NO_PLAN_MISSING,
    PlanSlot,
    StatusFacts,
    cockpit_status,
    status_facts_from_snapshot,
    with_live_power,
)

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 14, 13, 5, tzinfo=TZ)
START = datetime(2026, 12, 14, 13, 0, tzinfo=TZ)


def _slot(i: int = 0, **kw) -> PlanSlot:
    values = dict(
        start=START + timedelta(minutes=15 * i),
        price_ct=20.0,
        feed_in_ct=8.0,
        pv_kw=0.0,
        load_kw=0.5,
        battery_kw=0.0,
        grid_kw=0.5,
        battery_command="Automatikbetrieb",
        ev_kw=0.0,
        heat_kw=0.0,
    )
    values.update(kw)
    return PlanSlot(**values)


def _plan(first: PlanSlot, later: dict[int, dict] | None = None, n: int = 48) -> tuple[PlanSlot, ...]:
    later = later or {}
    return (first, *(_slot(i, **later.get(i, {})) for i in range(1, n)))


def _facts(slots=(), *, connected=True, absent=False, no_plan=None) -> StatusFacts:
    return StatusFacts(now=NOW, connected=connected, absent=absent, no_plan=no_plan, slots=tuple(slots))


def _status(*args, **kw):
    return cockpit_status(_facts(*args, **kw))


_FORBIDDEN = re.compile(r"kW|kWh|[+−]\s?\d|-\d|smart|KI|intelligent", re.IGNORECASE)


def _plain(status) -> None:
    text = f"{status.sentence} {status.reason}"
    assert status.reason, status
    assert not _FORBIDDEN.search(text), text


# --- state rules


def test_connection_lost():
    status = _status(_plan(_slot(battery_kw=2.0, grid_kw=2.5)), connected=False)
    assert status.rule == "connection_lost"
    _plain(status)


def test_no_plan_automatik():
    status = _status(no_plan=NO_PLAN_AUTOMATIK)
    assert status.rule == "no_plan"
    assert "Normalbetrieb" in status.reason
    _plain(status)


def test_plan_not_shown():
    status = _status(no_plan=NO_PLAN_FORECAST_FAILED)
    assert status.rule == "plan_not_shown"
    _plain(status)


@pytest.mark.parametrize("reason", [NO_PLAN_MISSING, "something_new"])
def test_plan_missing(reason):
    status = _status(no_plan=reason)
    assert status.rule == "plan_missing"
    _plain(status)


def test_absent():
    status = _status(_plan(_slot(battery_kw=2.0, grid_kw=2.5)), absent=True)
    assert status.rule == "absent"
    _plain(status)


# --- device rules


def test_battery_grid_cites_later_peak():
    later = {16: {"price_ct": 34.0}}
    status = _status(_plan(_slot(price_ct=12.0, battery_kw=3.0, grid_kw=3.5), later))
    assert status.rule == "battery_grid"
    assert status.reason == "Jetzt kostet der Strom 12 ct, ab 17 Uhr 34 ct."
    _plain(status)


def test_battery_grid_without_peak_cites_price_now():
    status = _status(_plan(_slot(price_ct=20.0, battery_kw=3.0, grid_kw=3.5)))
    assert status.reason == "Strom kostet jetzt nur 20 ct."


def test_ev_charging_with_sun():
    status = _status(_plan(_slot(pv_kw=6.0, ev_kw=4.0, grid_kw=0.0)))
    assert status.rule == "ev_charging"
    assert "Sonnenstrom" in status.sentence
    _plain(status)


@pytest.mark.parametrize("pv", [6.0, 0.0])
def test_ev_charging_while_unplugged_says_it_must_be_plugged_in(pv):
    """Planned charging of an unplugged car is told as charging once it is plugged in."""
    slot = _slot(pv_kw=pv, ev_kw=4.0, grid_kw=0.0 if pv else 4.5)
    status = cockpit_status(replace(_facts(_plan(slot)), ev_unplugged=True))
    assert status.rule == "ev_charging"
    assert status.sentence == "Das Auto lädt, sobald es angesteckt ist."


def test_ev_charging_from_grid_when_nothing_cheaper_ahead():
    status = _status(_plan(_slot(ev_kw=11.0, grid_kw=11.5, price_ct=15.0)))
    assert status.rule == "ev_charging"
    assert "günstiger wird er in den nächsten Stunden nicht" in status.reason
    _plain(status)


def test_ev_charging_from_grid_with_cheaper_hours_ahead_names_the_deadline():
    later = {20: {"price_ct": 10.0}}
    status = _status(_plan(_slot(ev_kw=11.0, grid_kw=11.5, price_ct=25.0), later))
    assert status.reason == "So ist das Auto rechtzeitig geladen."


def test_heat_pump_with_sun():
    status = _status(_plan(_slot(pv_kw=5.0, heat_kw=2.0, grid_kw=0.0)))
    assert status.rule == "heat_pump"
    assert status.sentence == "Die Wärmepumpe heizt mit Sonnenstrom vor."
    _plain(status)


@pytest.mark.parametrize("kind", ["heat_kw", "ev_kw"])
def test_battery_power_is_no_sun_surplus(kind):
    """Battery discharge is not described as sun power."""
    status = _status(_plan(_slot(pv_kw=0.3, battery_kw=-1.8, grid_kw=0.0, **{kind: 1.6})))
    text = f"{status.sentence} {status.reason}"
    assert "Sonnenstrom" not in text and "Sonne liefert mehr" not in text
    assert "aus der Batterie" in text


@pytest.mark.parametrize("kind, sentence", [
    ("heat_kw", "Die Wärmepumpe heizt gerade."),
    ("ev_kw", "Das Auto lädt gerade."),
])
@pytest.mark.parametrize("pv, battery, reason", [
    (1.25, -1.13, "Der Strom dafür kommt von der Sonne und aus der Batterie."),
    (0.0, -2.4, "Der Strom dafür kommt aus der Batterie."),
    (0.0, 0.0, "Dafür muss Earnie gerade keinen Strom kaufen."),
])
@pytest.mark.parametrize("later", [{}, {20: {"price_ct": 35.0}}])
def test_no_grid_price_as_reason_while_nothing_is_bought(kind, sentence, pv, battery, reason, later):
    slot = _slot(pv_kw=pv, battery_kw=battery, grid_kw=0.0, price_ct=24.0, **{kind: 1.9})
    status = _status(_plan(slot, later))
    assert status.sentence == sentence
    assert status.reason == reason
    _plain(status)


def test_measured_own_supply_beats_the_planned_grid_purchase():
    planned = _slot(heat_kw=1.9, grid_kw=2.4, price_ct=24.0)
    status = _live(planned, (1.25, 0.0, 1.13), heat=1.9)
    assert status.reason == "Der Strom dafür kommt von der Sonne und aus der Batterie."


@pytest.mark.parametrize("power, reason", [
    ((0.0, 0.11, 2.2), "Der Strom dafür kommt aus der Batterie."),
    ((1.2, 0.2, 1.0), "Der Strom dafür kommt von der Sonne und aus der Batterie."),
    ((2.2, 0.2, 0.0), "Der Strom dafür kommt von der Sonne."),
    ((5.0, 0.2, -2.8), "Der Strom dafür kommt von der Sonne."),
    ((1.2, 0.3, 0.9), "Jetzt kostet der Strom 24 ct, ab 18 Uhr 35 ct."),
])
def test_a_small_grid_share_does_not_bring_the_price_back(power, reason):
    pv, grid, battery = power
    live = {"pv": pv, "grid": grid, "battery": battery, "house": pv + grid + battery}
    facts = _facts(_plan(_slot(heat_kw=1.9, price_ct=24.0), {20: {"price_ct": 35.0}}))
    status = cockpit_status(with_live_power(facts, live, ev_kw=0.0, heat_kw=1.9))
    assert status.rule == "heat_pump"
    assert status.reason == reason


@pytest.mark.parametrize("kind", ["heat_kw", "ev_kw"])
def test_a_battery_that_feeds_the_grid_is_not_the_source(kind):
    status = _status(_plan(_slot(pv_kw=6.0, battery_kw=-3.0, grid_kw=-6.0, **{kind: 2.0})))
    assert status.reason == "Der Strom dafür kommt von der Sonne."


def test_ev_waiting_for_battery_power_is_not_sun():
    later = {8: {"ev_kw": 4.0, "pv_kw": 0.3, "battery_kw": -4.2, "grid_kw": 0.0}}
    status = _status(_plan(_slot(), later))
    assert status.rule == "ev_waiting"
    assert "Sonne" not in status.reason


def test_heat_pump_preheats_before_peak():
    later = {20: {"price_ct": 35.0}}
    status = _status(_plan(_slot(heat_kw=2.0, grid_kw=2.5, price_ct=18.0), later))
    assert status.sentence == "Die Wärmepumpe heizt jetzt vor."
    assert status.reason == "Jetzt kostet der Strom 18 ct, ab 18 Uhr 35 ct."


def test_heat_pump_without_peak_just_heats():
    status = _status(_plan(_slot(heat_kw=2.0, grid_kw=2.5)))
    assert status.sentence == "Die Wärmepumpe heizt gerade."
    _plain(status)


def test_battery_pv_with_evening_use():
    later = {16: {"price_ct": 34.0}}
    status = _status(_plan(_slot(pv_kw=5.0, battery_kw=3.0, grid_kw=0.0), later))
    assert status.rule == "battery_pv"
    assert status.sentence == "Die Sonne lädt gerade die Batterie."
    assert status.reason == "Den Strom nutzt Earnie ab 17 Uhr, wenn er 34 ct kostet."


def test_battery_pv_without_peak():
    status = _status(_plan(_slot(pv_kw=5.0, battery_kw=3.0, grid_kw=0.0)))
    assert status.reason == "Die Sonne liefert mehr, als das Haus braucht."


def test_battery_hold():
    later = {16: {"price_ct": 34.0}}
    status = _status(_plan(_slot(battery_command="Entladesperre aktiv", price_ct=20.0), later))
    assert status.rule == "battery_hold"
    assert status.reason == "Jetzt kostet der Strom 20 ct, ab 17 Uhr 34 ct."
    _plain(status)


def test_battery_supplies():
    status = _status(_plan(_slot(battery_kw=-1.5, grid_kw=0.0, price_ct=31.0)))
    assert status.rule == "battery_supplies"
    assert status.reason == "Strom aus dem Netz würde jetzt 31 ct kosten."
    _plain(status)


def test_ev_waiting_for_cheaper_power_tomorrow_night():
    later = {48: {"ev_kw": 11.0, "price_ct": 9.0}}
    status = _status(_plan(_slot(price_ct=25.0), later, n=60))
    assert status.rule == "ev_waiting"
    assert status.sentence == "Das Auto lädt ab morgen 1 Uhr."
    assert status.reason == "Dann kostet der Strom 9 ct statt jetzt 25 ct."
    _plain(status)


def test_ev_waiting_for_sun():
    later = {4: {"ev_kw": 4.0, "pv_kw": 6.0, "grid_kw": 0.0, "price_ct": 20.0}}
    status = _status(_plan(_slot(price_ct=20.0), later))
    assert status.sentence == "Das Auto lädt ab 14 Uhr."
    assert status.reason == "Dann reicht die Sonne zum Laden."


def test_ev_waiting_while_unplugged_says_it_must_be_plugged_in():
    """A later planned charge of an unplugged car says it must be plugged in."""
    later = {4: {"ev_kw": 4.0, "pv_kw": 6.0, "grid_kw": 0.0, "price_ct": 20.0}}
    facts = replace(_facts(_plan(_slot(price_ct=20.0), later)), ev_unplugged=True)
    status = cockpit_status(facts)
    assert status.sentence == "Das Auto lädt ab 14 Uhr, sobald es angesteckt ist."


def test_ev_waiting_beyond_lookahead_is_ignored():
    later = {100: {"ev_kw": 11.0, "price_ct": 5.0}}
    status = _status(_plan(_slot(), later, n=110))
    assert status.rule == "grid_supplies"


def test_sun_covers_and_sells_surplus():
    status = _status(_plan(_slot(pv_kw=4.0, grid_kw=-3.5, feed_in_ct=8.4)))
    assert status.rule == "sun_covers"
    assert status.reason == "Den Überschuss verkauft Earnie für 8 ct."
    _plain(status)


def test_sun_covers_without_export():
    status = _status(_plan(_slot(pv_kw=0.6, grid_kw=0.0)))
    assert status.rule == "sun_covers"
    assert status.reason == "Für das Haus muss Earnie gerade keinen Strom kaufen."


def test_grid_supplies():
    status = _status(_plan(_slot(price_ct=22.0)))
    assert status.rule == "grid_supplies"
    assert "22 ct" in status.reason
    _plain(status)


def test_time_with_minutes():
    later = {17: {"price_ct": 34.0}}
    status = _status(_plan(_slot(price_ct=12.0, battery_kw=3.0, grid_kw=3.5), later))
    assert status.reason == "Jetzt kostet der Strom 12 ct, ab 17:15 Uhr 34 ct."


def test_small_price_difference_is_no_reason():
    later = {16: {"price_ct": 21.5}}
    status = _status(_plan(_slot(price_ct=20.0, battery_command="Entladesperre aktiv"), later))
    assert status.reason == "Den Strom braucht das Haus später dringender."


@pytest.mark.parametrize("peak, sentence, reason", [
    (28.9, "Die Wärmepumpe heizt gerade.", "Das Haus braucht Wärme, und der Strom kostet jetzt 24 ct."),
    (29.0, "Die Wärmepumpe heizt jetzt vor.", "Jetzt kostet der Strom 24 ct, ab 17 Uhr 29 ct."),
])
def test_heat_pump_cites_a_later_price_from_five_cents_on(peak, sentence, reason):
    later = {16: {"price_ct": peak}}
    status = _status(_plan(_slot(heat_kw=1.9, grid_kw=2.4, price_ct=24.0), later))
    assert (status.sentence, status.reason) == (sentence, reason)


@pytest.mark.parametrize("price, reason", [
    (21.0, "So ist das Auto rechtzeitig geladen."),
    (19.0, "Dann kostet der Strom 19 ct statt jetzt 24 ct."),
])
def test_ev_waiting_cites_a_cheaper_price_from_five_cents_on(price, reason):
    later = {8: {"ev_kw": 11.0, "grid_kw": 11.5, "price_ct": price}}
    assert _status(_plan(_slot(price_ct=24.0), later)).reason == reason


def test_ev_charging_does_not_deny_slightly_cheaper_hours():
    later = {20: {"price_ct": 21.0}}
    status = _status(_plan(_slot(ev_kw=11.0, grid_kw=11.5, price_ct=24.0), later))
    assert status.reason == "So ist das Auto rechtzeitig geladen."


# --- priority


def test_connection_lost_wins_over_no_plan_and_absence():
    status = _status(no_plan=NO_PLAN_AUTOMATIK, connected=False, absent=True)
    assert status.rule == "connection_lost"


def test_no_plan_wins_over_absence():
    assert _status(no_plan=NO_PLAN_AUTOMATIK, absent=True).rule == "no_plan"


def test_battery_grid_wins_over_ev_and_heat():
    first = _slot(battery_kw=3.0, ev_kw=11.0, heat_kw=2.0, grid_kw=16.0)
    assert _status(_plan(first)).rule == "battery_grid"


def test_ev_charging_wins_over_heat_pump_and_battery_pv():
    first = _slot(pv_kw=9.0, battery_kw=2.0, ev_kw=4.0, heat_kw=2.0, grid_kw=0.0)
    assert _status(_plan(first)).rule == "ev_charging"


def test_heat_pump_wins_over_battery_pv():
    first = _slot(pv_kw=6.0, battery_kw=2.0, heat_kw=2.0, grid_kw=0.0)
    assert _status(_plan(first)).rule == "heat_pump"


def test_battery_hold_wins_over_ev_waiting():
    later = {8: {"ev_kw": 11.0, "price_ct": 9.0}}
    first = _slot(battery_command="Entladesperre aktiv")
    assert _status(_plan(first, later)).rule == "battery_hold"


def test_battery_supplies_wins_over_ev_waiting():
    later = {8: {"ev_kw": 11.0, "price_ct": 9.0}}
    first = _slot(battery_kw=-1.0, grid_kw=0.0)
    assert _status(_plan(first, later)).rule == "battery_supplies"


def test_noise_below_threshold_is_no_action():
    first = _slot(battery_kw=0.05, ev_kw=0.05, heat_kw=0.05, pv_kw=1.0, grid_kw=0.0)
    assert _status(_plan(first)).rule == "sun_covers"


def test_facts_without_slots_and_without_no_plan_are_an_error():
    with pytest.raises(ValueError):
        _status(())


# --- measured power


def _live(first: PlanSlot, power: tuple[float, float, float], *, ev=None, heat=None, unplugged=False):
    pv, grid, battery = power
    live = {"pv": pv, "grid": grid, "battery": battery, "house": pv + grid + battery}
    facts = replace(_facts(_plan(first)), ev_unplugged=unplugged)
    return cockpit_status(with_live_power(facts, live, ev_kw=ev, heat_kw=heat))


def test_grid_purchase_measured_beats_the_planned_sun():
    """A measured grid purchase overrides a planned sun-only status."""
    planned = _slot(pv_kw=0.6, grid_kw=0.0)
    assert _status(_plan(planned)).rule == "sun_covers"
    assert _live(planned, (0.4, 0.2, 0.0)).rule == "grid_supplies"


@pytest.mark.parametrize("power, rule", [
    ((5.0, 0.0, -3.0), "battery_pv"),
    ((5.0, 0.2, -3.0), "battery_pv"),
    ((0.0, 3.5, -3.0), "battery_unplanned"),
    ((0.0, 0.0, 1.5), "battery_supplies"),
])
def test_battery_sentence_follows_the_measured_power(power, rule):
    assert _live(_slot(), power).rule == rule


def test_only_planned_grid_charging_is_named_as_earnies_choice():
    """Unplanned battery charging is not called cheap; planned grid charging has its own rule."""
    status = _live(_slot(price_ct=45.0), (2.0, 2.0, -1.8))
    assert status.rule == "battery_unplanned"
    assert "günstig" not in status.sentence + status.reason
    _plain(status)
    planned = _slot(battery_kw=3.0, grid_kw=3.5)
    assert _live(planned, (0.0, 3.4, -2.9)).rule == "battery_grid"
    assert _live(_slot(), (2.0, 9.0, -1.8), ev=7.0).rule == "ev_charging"


def test_a_discharging_battery_is_not_held():
    hold = _slot(battery_command="Entladesperre aktiv")
    assert _live(hold, (0.0, 0.5, 0.0)).rule == "battery_hold"
    assert _live(hold, (0.0, 0.0, 0.5)).rule == "battery_supplies"


def test_planned_devices_that_do_not_run_are_not_named():
    planned = _slot(ev_kw=4.0, heat_kw=2.0, grid_kw=6.5)
    assert _live(planned, (0.0, 0.5, 0.0), ev=0.0, heat=0.0).rule == "grid_supplies"
    assert _live(planned, (0.0, 2.5, 0.0), ev=0.0).rule == "heat_pump"
    assert _live(planned, (0.0, 0.5, 0.0), ev=0.0, unplugged=True).rule == "ev_charging"


def test_live_power_without_a_plan_changes_nothing():
    facts = _facts(no_plan=NO_PLAN_MISSING)
    power = {"pv": 1.0, "grid": 0.0, "battery": 0.0, "house": 1.0}
    assert with_live_power(facts, power, ev_kw=None, heat_kw=None) == facts


# --- snapshot adapter

_CONSUMERS = [
    {"id": "e_auto", "name": "Auto", "type": "ev"},
    {"id": "wp", "name": "Haus Wärme", "daily_target_source": "thermal_annual"},
    {"id": "pool", "name": "Pool"},
]


def _row(i: int, **kw) -> dict:
    row = {
        "Uhrzeit": "x",
        "slot_datetime": (START + timedelta(minutes=15 * i)).isoformat(),
        "Strompreis (Cent/kWh)": 20.0,
        "Einspeisevergütung (Cent/kWh)": 8.0,
        "PV-Prognose (kW)": 0.0,
        "Verbrauch-Prognose (kW)": 0.5,
        "Geplante Batterie-Aktion (kW)": 0.0,
        "Netzbezug (kW)": 0.5,
        "Steuerbefehl": "Automatikbetrieb",
        "Auto (kW)": 0.0,
        "Haus Wärme (kW)": 0.0,
        "Pool (kW)": 0.0,
    }
    row.update(kw)
    return row


def _adapt(snapshot, *, now=NOW, fresh=True, connected=True, absent=False):
    return status_facts_from_snapshot(
        snapshot, _CONSUMERS, now=now, connected=connected, absent=absent, fresh=fresh
    )


def test_adapter_reads_ev_and_heat_columns_by_consumer_kind():
    snap = {"simulation_rows": [_row(0, **{"Auto (kW)": 11.0, "Haus Wärme (kW)": 2.0, "Pool (kW)": 3.0})]}
    facts = _adapt(snap)
    assert facts.no_plan is None
    assert facts.slots[0].ev_kw == 11.0
    assert facts.slots[0].heat_kw == 2.0


def test_adapter_starts_at_the_slot_that_contains_now():
    snap = {"simulation_rows": [_row(i) for i in range(-2, 4)]}
    facts = _adapt(snap, now=START + timedelta(minutes=20))
    assert facts.slots[0].start == START + timedelta(minutes=15)
    assert len(facts.slots) == 3


def test_adapter_passes_no_plan_reason():
    assert _adapt({"no_plan": NO_PLAN_AUTOMATIK, "simulation_rows": []}).no_plan == NO_PLAN_AUTOMATIK


@pytest.mark.parametrize(
    "snapshot, fresh",
    [
        (None, True),
        ({"simulation_rows": [_row(0)]}, False),
        ({"simulation_rows": []}, True),
        ({"simulation_rows": [_row(8)]}, True),
    ],
)
def test_adapter_missing_plan(snapshot, fresh):
    facts = _adapt(snapshot, fresh=fresh)
    assert facts.no_plan == NO_PLAN_MISSING
    assert cockpit_status(facts).rule == "plan_missing"


def test_adapter_needs_aware_now():
    with pytest.raises(ValueError):
        _adapt({"simulation_rows": [_row(0)]}, now=NOW.replace(tzinfo=None))


def test_adapter_end_to_end_battery_from_sun():
    rows = [_row(0, **{"PV-Prognose (kW)": 5.0, "Geplante Batterie-Aktion (kW)": 3.0, "Netzbezug (kW)": 0.0})]
    rows += [_row(i) for i in range(1, 16)]
    rows.append(_row(16, **{"Strompreis (Cent/kWh)": 34.0}))
    status = cockpit_status(_adapt({"simulation_rows": rows}))
    assert status.rule == "battery_pv"
    assert status.reason == "Den Strom nutzt Earnie ab 17 Uhr, wenn er 34 ct kostet."
