"""EarlyStart: a cycle started before its tick writes what a cycle at the tick writes."""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tests.early_start_equivalence import diff, run_from_seed, seed_runtime, shift, strip_volatile

pytest.importorskip("time_machine", exc_type=ImportError)

TZ = ZoneInfo("Europe/Vienna")
LEADS_SEC = (15, 90)

TICKS = {
    "quarter": datetime(2026, 10, 15, 12, 45, tzinfo=TZ),
    "hour": datetime(2026, 10, 15, 13, 0, tzinfo=TZ),
    "day_ahead_publish_hour": datetime(2026, 10, 15, 12, 0, tzinfo=TZ),
    "midnight": datetime(2026, 10, 16, 0, 0, tzinfo=TZ),
    "month": datetime(2026, 11, 1, 0, 0, tzinfo=TZ),
    "new_year": datetime(2027, 1, 1, 0, 0, tzinfo=TZ),
    "dst_spring_forward": datetime(2026, 3, 29, 3, 0, tzinfo=TZ),
    "dst_fall_back": datetime(2026, 10, 25, 3, 0, tzinfo=TZ),
}


# EARNIE_EARLY_START_FULL=1 runs every tick
_FULL = os.environ.get("EARNIE_EARLY_START_FULL") == "1"
_DEFAULT_TICKS = ("day_ahead_publish_hour", "dst_fall_back", "new_year")
_EQUIVALENCE_TICKS = sorted(TICKS) if _FULL else sorted(_DEFAULT_TICKS)


@pytest.mark.slow
@pytest.mark.parametrize("name", _EQUIVALENCE_TICKS)
def test_early_start_plans_and_writes_like_a_cycle_at_the_tick(name, tmp_path):
    tick = TICKS[name]
    seed = seed_runtime(tmp_path, tick)
    at_tick = strip_volatile(run_from_seed(seed, tmp_path, "A", frozen=tick, tick=None))
    assert at_tick["writes"], "baseline cycle wrote no setpoints"
    assert at_tick["milp_calls"], "baseline cycle did not solve"

    for lead in LEADS_SEC:
        early = strip_volatile(
            run_from_seed(seed, tmp_path, f"B{lead}", frozen=shift(tick, -lead), tick=tick)
        )
        differences = diff(at_tick, early)
        assert not differences, (
            f"{name} lead {lead}s: early cycle differs from the cycle at the tick:\n"
            + "\n".join(differences[:30])
        )


# network-fetch events of the prefetch
_PREFETCHED_EVENTS = {"day_ahead_fetch", "price_feature_refresh", "weather_fetch"}


_PREFETCH_TICKS = {
    "afternoon_hour": datetime(2026, 10, 15, 15, 0, tzinfo=TZ),
    "midnight": TICKS["midnight"],
}


_PREFETCH_NAMES = sorted(_PREFETCH_TICKS) if _FULL else ["afternoon_hour"]


@pytest.mark.slow
@pytest.mark.parametrize("name", _PREFETCH_NAMES)
def test_prefetch_keeps_the_plan_and_takes_fetches_off_the_cycle(name, tmp_path):
    """After a prefetch the cycle writes the same and fetches none of the prefetched inputs."""
    tick = _PREFETCH_TICKS[name]
    seed = seed_runtime(tmp_path, tick)
    start = shift(tick, -60)
    plain = run_from_seed(seed, tmp_path, "plain", frozen=start, tick=tick)
    warmed = run_from_seed(
        seed, tmp_path, "warmed", frozen=start, tick=tick, prefetch_at=shift(tick, -14 * 60)
    )
    assert warmed["prefetch"]["errors"] == []
    assert set(plain["cycle_events"]) & _PREFETCHED_EVENTS, "baseline fetched nothing"
    assert not set(warmed["cycle_events"]) & _PREFETCHED_EVENTS, warmed["cycle_events"]
    differences = diff(strip_volatile(plain), strip_volatile(warmed))
    assert not differences, "\n".join(differences[:30])
