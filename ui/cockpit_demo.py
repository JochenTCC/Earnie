"""Demo mode of the Cockpit page (epic Cockpit, phases P7 and P7b).

For talks with households that have no Earnie: with ``EARNIE_COCKPIT_DEMO=1`` the Cockpit
(``page_home``) shows the made-up house of
``ui/cockpit_demo_house.py`` instead of the plant. Nothing is read from a backend, the live
snapshot, the savings ledger or the house profile.

Time lapse: the house lives through 24 hours, 7:00 to 7:00. The clock stands at 17:30 at
first (the car has just come home); the controls in the sidebar play the day, stop at every
scene or jump to one. ``tick`` moves the clock once per page run, everything else reads it
from the session, so all cards of a run show the same moment.

Inputs (P3) and the weekly plan (P4) work as on a real install but live only in this browser
session (``st.session_state``); ``runtime/cockpit_inputs.json`` and the house profile are
never written. When the wish for the car differs from the planned one (an input, an expired
exception, a changed weekly plan), ``tick`` plans the rest of the day again with Earnie's
optimizer. The absence changes the status sentence only. Going back in time starts the day
over without inputs.
"""
from __future__ import annotations

import copy
import os
import time as clock_time
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from runtime_store import cockpit_inputs as store
from ui.frontend import st
from ui import cockpit_demo_house as house
from ui.cockpit_status import PlanSlot, StatusFacts

ENV = "EARNIE_COCKPIT_DEMO"
BANNER = (
    "🏠 **Beispielhaus** – alle Werte sind ausgedacht, es ist {clock} Uhr. "
    "Earnie plant nach deinen Eingaben neu; gespeichert wird nichts."
)
SECONDS_PER_SLOT = 2.0  # one hour of the story in 8 seconds
START_INDEX = house.ARRIVAL_INDEX
# The titles name the time only: what Earnie does is for the household to find out.
SCENES = (
    (0, "7:00 Morgen"),
    (8, "9:00 Vormittag"),
    (20, "12:00 Mittag"),
    (house.ARRIVAL_INDEX, "17:30 Das Auto kommt heim"),
    (72, "1:00 Nacht"),
    (80, "3:00 Tiefe Nacht"),
    (house.LAST_INDEX, "7:00 Nächster Morgen"),
)
SAVINGS_EURO = 312.0
SAVINGS_SINCE_DAYS = 280

_EV = {
    "id": house.EV_ID,
    "type": "ev",
    "name": "Familienauto",
    "charging_schedule": {
        "target_soc_percent": house.DEFAULT_WISH.target_soc,
        "weekday": {
            "car_available_from_hour": 17,
            "ready_by_hour": 7,
            "daily_rest_soc": house.EV_SOC_ARRIVAL,
        },
        "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 40.0},
    },
}

_INPUTS_KEY = "cockpit_demo::inputs"
_EVS_KEY = "cockpit_demo::evs"
_CLOCK_KEY = "cockpit_demo::clock"
_RUN_KEY = "cockpit_demo::run"
_STOPS_KEY = "cockpit_demo::stops"
_STOPS_WIDGET_KEY = "cockpit_demo::stops_toggle"
_DEMO_PROFILE = "beispielhaus"


def active() -> bool:
    """Demo mode on? ``1`` on, unset / empty / ``0`` off, anything else is an error."""
    raw = os.environ.get(ENV, "").strip()
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(f"{ENV}: 1 oder 0 erwartet (erhalten: {raw!r}).")


# --- clock ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Clock:
    """The story's clock: at ``index``, or running since ``since`` (monotonic seconds)."""

    index: int
    since: float | None = None

    @property
    def playing(self) -> bool:
        return self.since is not None


def advanced(clock: Clock, seconds: float, *, stops: bool) -> Clock:
    """The clock at monotonic time ``seconds``; it halts at the next scene or at the end."""
    if clock.since is None:
        return clock
    halts = [i for i, _title in SCENES if i > clock.index] if stops else [house.LAST_INDEX]
    halt = min(halts, default=house.LAST_INDEX)
    steps = int((seconds - clock.since) / SECONDS_PER_SLOT)
    if clock.index + steps >= halt:
        return Clock(halt)
    return Clock(clock.index + steps, clock.since + steps * SECONDS_PER_SLOT)


def clock() -> Clock:
    return st.session_state.setdefault(_CLOCK_KEY, Clock(START_INDEX))


def _play() -> None:
    st.session_state[_CLOCK_KEY] = Clock(clock().index, clock_time.monotonic())


def _pause() -> None:
    st.session_state[_CLOCK_KEY] = Clock(clock().index)


def _go_to(index: int) -> None:
    """Jump to a slot; back in time the day starts over without inputs."""
    if index < clock().index:
        _forget_inputs()
    st.session_state[_CLOCK_KEY] = Clock(index)


def _on_stops() -> None:
    st.session_state[_STOPS_KEY] = bool(st.session_state[_STOPS_WIDGET_KEY])


def _start_over() -> None:
    _forget_inputs()
    st.session_state[_CLOCK_KEY] = Clock(START_INDEX)


def _forget_inputs() -> None:
    for key in (_INPUTS_KEY, _EVS_KEY, _RUN_KEY):
        st.session_state.pop(key, None)


# --- the day --------------------------------------------------------------------------------


@dataclass(frozen=True)
class EvLive:
    plugged: bool
    soc_percent: float
    capacity_kwh: float


@dataclass(frozen=True)
class DemoDay:
    now: datetime
    planned_at: datetime
    power: dict[str, float]
    battery_soc: float
    has_heat: bool
    ev_live: dict[str, EvLive]
    savings_euro: float
    savings_since: datetime
    slots: tuple[PlanSlot, ...]
    cloud_pct: float

    def facts(self, *, absent: bool) -> StatusFacts:
        return StatusFacts(
            now=self.now, connected=True, absent=absent, no_plan=None, slots=self.slots,
            cloud_pct=self.cloud_pct,
        )


def story_date(today: date, tz: ZoneInfo) -> date:
    """The day the story starts: the last one up to ``today`` with a working day after it
    and without a clock change until the end of the plan."""

    def fits(day: date) -> bool:
        ends = (datetime.combine(d, time(), tzinfo=tz) for d in (day, day + timedelta(days=2)))
        return day.weekday() <= 3 and len({end.utcoffset() for end in ends}) == 1

    return next(d for d in (today - timedelta(days=i) for i in range(14)) if fits(d))


def _moment(index: int, first_day: date, tz: ZoneInfo) -> datetime:
    day_offset, clock_at = house.slot_clock(index)
    return datetime.combine(first_day + timedelta(days=day_offset), clock_at, tzinfo=tz)


def _plan_slot(slot: house.HouseSlot, start: datetime) -> PlanSlot:
    return PlanSlot(
        start=start,
        price_ct=slot.price_ct,
        feed_in_ct=house.FEED_IN_CT,
        pv_kw=slot.pv_kw,
        load_kw=slot.load_kw,
        battery_kw=slot.battery_kw,
        grid_kw=slot.grid_kw,
        battery_command=slot.battery_command,
        ev_kw=slot.ev_kw,
        heat_kw=slot.heat_kw,
    )


def build_day(
    slots: tuple[house.HouseSlot, ...], index: int, first_day: date, tz: ZoneInfo
) -> DemoDay:
    """The house at slot ``index`` with the plan from there on."""
    now_slot, now = slots[index], _moment(index, first_day, tz)
    return DemoDay(
        now=now,
        planned_at=now,
        power={
            "pv": now_slot.pv_kw,
            "house": round(now_slot.load_kw + now_slot.heat_kw + now_slot.ev_kw, 2),
            "battery": -now_slot.battery_kw,  # live readings: > 0 discharges
            "grid": now_slot.grid_kw,
        },
        battery_soc=now_slot.battery_soc,
        has_heat=True,
        ev_live={
            house.EV_ID: EvLive(
                plugged=index >= house.ARRIVAL_INDEX,
                soc_percent=now_slot.ev_soc,
                capacity_kwh=house.EV_CAPACITY_KWH,
            )
        },
        savings_euro=SAVINGS_EURO,
        savings_since=_moment(0, first_day, tz) - timedelta(days=SAVINGS_SINCE_DAYS),
        slots=tuple(
            _plan_slot(slot, _moment(i, first_day, tz))
            for i, slot in enumerate(slots[index:], start=index)
        ),
        cloud_pct=house.CLOUD_PCT[min(house.slot_clock(index)[0], 1)],
    )


@dataclass(frozen=True)
class Run:
    """The day of this session: its slots, the wish they were planned for, the last failure."""

    first_day: date
    tz: ZoneInfo
    slots: tuple[house.HouseSlot, ...]
    wish: house.CarWish
    lived_to: int  # slot of the last page run
    error: str | None = None


def _run() -> Run:
    if _RUN_KEY not in st.session_state:
        import config

        tz = ZoneInfo(config.get_planning_timezone())
        st.session_state[_RUN_KEY] = Run(
            first_day=story_date(datetime.now(tz).date(), tz),
            tz=tz,
            slots=house.plan((), house.DEFAULT_WISH),
            wish=house.DEFAULT_WISH,
            lived_to=clock().index,
        )
    return st.session_state[_RUN_KEY]


def day() -> DemoDay:
    """The example house at the clock of this page run."""
    run = _run()
    return build_day(run.slots, clock().index, run.first_day, run.tz)


def _wish(run: Run, index: int) -> house.CarWish:
    """What the household wants from the car now: its inputs, else its weekly plan.

    The weekly plan's ``daily_rest_soc`` is left out: the live service uses it only to forecast
    a car that is away, for a plugged-in one it plans from the measured SoC.
    """
    from ui import cockpit_inputs_panel as panel

    now = _moment(index, run.first_day, run.tz)
    arrival = _moment(house.ARRIVAL_INDEX, run.first_day, run.tz)
    state, ev = inputs_state(), evs()[0]
    ready, _origin = panel.active_input(state, ev, store.KIND_READY_BY, now)
    if isinstance(ready, datetime) and ready <= arrival:  # the car is not home before that
        ready = panel._default(ev, store.KIND_READY_BY, arrival)
    limit, _origin = panel.active_input(state, ev, store.KIND_LIMIT_SOC, now)
    floor, _origin = panel.active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
    ready_index = None
    if isinstance(ready, datetime):
        ready_index = house.slot_index((ready.date() - run.first_day).days, ready.time())
        ready_index = min(ready_index, house.SLOT_COUNT)
    return house.CarWish(ready_index, float(limit), charge_now=bool(floor) and float(floor) > 0)


def _replanned(run: Run, index: int) -> Run:
    """The run with the rest of the day planned for the current wish (unchanged: as it is)."""
    wish = _wish(run, index)
    if wish == run.wish:
        return run
    if index >= house.LAST_INDEX:  # the story is over, nothing left to plan for
        return run
    try:
        slots = house.plan(run.slots[:index], wish)
    except ValueError as exc:
        return replace(run, wish=wish, error=str(exc))
    return replace(run, slots=slots, wish=wish, error=None)


def tick() -> None:
    """Move the clock and plan again if needed; once per page run, before anything is read.

    The slots passed since the last run are lived through one by one, so a jump ends like the
    played day: an exception that expires on the way gives way to the weekly plan there.
    """
    moved = advanced(
        clock(), clock_time.monotonic(), stops=st.session_state.get(_STOPS_KEY, True)
    )
    st.session_state[_CLOCK_KEY] = moved
    run = _run()
    for index in range(min(run.lived_to, moved.index), moved.index + 1):
        run = _replanned(run, index)
    st.session_state[_RUN_KEY] = replace(run, lived_to=moved.index)


# --- session state: inputs and weekly plan --------------------------------------------------


def inputs_state() -> dict:
    """Cockpit inputs of this session (same layout as ``runtime/cockpit_inputs.json``)."""
    if _INPUTS_KEY not in st.session_state:
        st.session_state[_INPUTS_KEY] = store.empty_state()
    return copy.deepcopy(st.session_state[_INPUTS_KEY])


def save_inputs_state(state: dict) -> None:
    st.session_state[_INPUTS_KEY] = store.validate_state(copy.deepcopy(state))


def evs() -> list[dict]:
    """EVs of the example house with this session's weekly plan."""
    if _EVS_KEY not in st.session_state:
        st.session_state[_EVS_KEY] = [copy.deepcopy(_EV)]
    return copy.deepcopy(st.session_state[_EVS_KEY])


def ev_live(ev_id: str) -> EvLive:
    return day().ev_live[ev_id]


def _profile_doc(cars: list[dict]) -> dict[str, Any]:
    """The session EVs as a house profile document, for ``house_config.ev_week_plan``."""
    return {"profiles": [{"id": _DEMO_PROFILE, "consumers": cars}]}


def week_day_plan(ev_id: str, day_key: str) -> dict | None:
    from house_config import ev_week_plan as plan

    return plan.day_plan(_profile_doc(evs()), _DEMO_PROFILE, ev_id, day_key)


def save_week_day_plan(ev_id: str, day_key: str, **change) -> None:
    """Change one day type of a session EV; same validation as the house profile write."""
    from house_config import ev_week_plan as plan

    doc = plan.with_day_plan(_profile_doc(evs()), _DEMO_PROFILE, ev_id, day_key, **change)
    st.session_state[_EVS_KEY] = doc["profiles"][0]["consumers"]


def absent(now: datetime) -> bool:
    return store.absence_until(inputs_state(), now) is not None


# --- rendering ------------------------------------------------------------------------------


def _render_controls() -> None:
    """Time lapse controls in the sidebar, out of the way of what the household looks at."""
    now = clock()
    with st.sidebar:
        st.markdown("**🎬 Zeitraffer**")
        if now.playing:
            st.button("⏸ Anhalten", key="cockpit_demo::pause", on_click=_pause, width="stretch")
        else:
            st.button(
                "▶ Abspielen",
                key="cockpit_demo::play",
                on_click=_play,
                disabled=now.index >= house.LAST_INDEX,
                width="stretch",
            )
        # The setting has its own key: Streamlit drops a widget's value on a page change.
        st.session_state[_STOPS_WIDGET_KEY] = st.session_state.get(_STOPS_KEY, True)
        st.toggle("Bei jeder Szene anhalten", key=_STOPS_WIDGET_KEY, on_change=_on_stops)
        for index, title in SCENES:
            st.button(
                title,
                key=f"cockpit_demo::scene::{index}",
                on_click=_go_to,
                args=(index,),
                type="primary" if index == now.index else "secondary",
                width="stretch",
            )
        st.button(
            "Neue Testperson",
            key="cockpit_demo::start_over",
            on_click=_start_over,
            width="stretch",
            help="Löscht alle Eingaben und stellt die Uhr auf 17:30.",
        )


def render_playing(body: Callable[[], None]) -> None:
    """Draw ``body`` at the demo clock and keep drawing it while the time lapse plays.

    ``body`` runs as a fragment: while playing only the page content is drawn again, not the
    sidebar. When the clock halts by itself a full run removes the timer.
    """
    tick()
    playing = clock().playing
    _render_controls()

    def _frame() -> None:
        tick()
        if playing and not clock().playing:
            st.rerun()
        body()

    st.fragment(_frame, run_every=SECONDS_PER_SLOT if playing else None)()


def render_banner(now: datetime) -> None:
    run, index = _run(), clock().index
    st.info(BANNER.format(clock=f"{now.hour}:{now:%M}"))
    if run.error:
        st.error(f"{run.error} Der Plan zeigt noch den Stand vor deiner Eingabe.")
    if index >= house.LAST_INDEX:
        _render_day_result(run)


def _render_day_result(run: Run) -> None:
    from ui.saving_text import euro_amount

    end = house.LAST_INDEX
    other = house.without_earnie(run.slots, run.slots[end].ev_soc)
    full, other_full = run.slots[end].battery_soc, other[end].battery_soc
    st.success(
        f"**Stromkosten dieser 24 Stunden: {euro_amount(house.cost_euro(run.slots, end))}.** "
        f"Dasselbe Haus ohne Earnie: {euro_amount(house.cost_euro(other, end))}. "
        f"Die Batterie ist dabei noch zu {full:.0f} % voll, ohne Earnie zu {other_full:.0f} %. "
        "Ein einzelner Beispieltag, kein Durchschnitt."
    )


def render_savings(demo: DemoDay) -> None:
    from ui.saving_text import euro_amount

    st.metric("Mit Earnie gespart", euro_amount(demo.savings_euro))
    st.caption(f"seit {demo.savings_since:%d.%m.%Y} (Beispielwert)")
