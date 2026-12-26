"""Signal thread: gapless sampling beside the cycle (internal doc signal-thread)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from runtime_store import ehal_push_inbox as inbox
from runtime_store import power_interval_sampler as sampler
from runtime_store import push_read_replay
from runtime_store.planning_clock import anchored_tick, planning_anchor
from runtime_store.signal_thread import SignalThread

WAIT_SEC = 5.0


def _wait_until(condition, timeout: float = WAIT_SEC) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def _plant(pv: float = 1.0) -> dict[str, float]:
    return {"pv": pv, "house": 2.0, "grid": 0.5, "battery": -0.5}


def _tick(state: Path, *, now: datetime | None = None, read_plant=None) -> bool:
    return sampler.tick(
        now=now,
        force=True,
        state_path=str(state),
        read_plant=read_plant or _plant,
        read_soc=lambda: 50.0,
        read_flex_chart=lambda: {},
        read_energy=lambda: None,
        read_soc_by_id=lambda: {},
    )


def _snapshot() -> dict:
    return {
        "pv_kw": 1.0,
        "grid_kw": 0.5,
        "battery_kw": -0.5,
        "house_kw": 2.0,
        "baseload_kw": 2.0,
        "flex_sum_kw": 0.0,
        "flex_kw": {},
    }


def _sample_count(state: Path) -> int:
    with sampler._state_lock:
        return len(sampler._load_state(str(state)).get("samples") or [])


@pytest.fixture(autouse=True)
def _runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path / "runtime"))
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()


@pytest.fixture
def started():
    threads: list[SignalThread] = []

    def start(thread: SignalThread) -> SignalThread:
        threads.append(thread)
        thread.start()
        return thread

    yield start
    for thread in threads:
        thread.stop(timeout=WAIT_SEC)


# -- the sampler beside a cycle -----------------------------------------------------------


def test_samples_go_on_while_the_main_thread_is_busy(tmp_path: Path, started) -> None:
    """The gap is gone: the main thread runs no wait poll, the samples still come."""
    state = tmp_path / "sampler.json"
    thread = started(
        SignalThread(
            sample=partial(_tick, state),
            heartbeat=lambda: None,
            sample_interval_sec=0.01,
        )
    )
    thread.resume_sampling()
    # Stands for a cycle: the main thread never returns to the wait loop here.
    assert _wait_until(lambda: _sample_count(state) >= 5)


def test_ticks_and_decision_samples_of_two_threads_lose_nothing(tmp_path: Path) -> None:
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 10, 12, 0)
    rounds = 40
    errors: list[BaseException] = []
    gate = threading.Barrier(2)

    def signal_side() -> None:
        try:
            gate.wait()
            for i in range(rounds):
                assert _tick(state, now=start + timedelta(seconds=10 + i))
        except BaseException as exc:  # noqa: BLE001 — reported by the test
            errors.append(exc)

    def cycle_side() -> None:
        try:
            gate.wait()
            for i in range(rounds):
                sampler.note_decision_sample(
                    _snapshot(),
                    soc_percent=50.0,
                    now=start + timedelta(seconds=100 + i),
                    state_path=str(state),
                )
        except BaseException as exc:  # noqa: BLE001 — reported by the test
            errors.append(exc)

    workers = [threading.Thread(target=signal_side), threading.Thread(target=cycle_side)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(WAIT_SEC * 4)
    assert not errors
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=lambda: None, now=start + timedelta(minutes=15)
    )
    assert closed is not None
    assert closed["sample_count"] == 2 * rounds


def test_a_slot_closed_during_the_live_read_stays_closed(tmp_path: Path) -> None:
    """The cycle closes a slot while a tick reads: the tick must not save the old samples back."""
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 12, 10, 12, 0)
    for i in range(3):
        assert _tick(state, now=slot + timedelta(minutes=13, seconds=30 * i))
    closed: list[dict | None] = []

    def read_while_the_cycle_closes() -> dict[str, float]:
        closed.append(
            sampler.finalize_closed_interval(
                slot,
                state_path=str(state),
                read_energy=lambda: None,
                now=slot + timedelta(minutes=15, seconds=5),
            )
        )
        return _plant(pv=3.0)

    assert _tick(
        state, now=slot + timedelta(minutes=15, seconds=10), read_plant=read_while_the_cycle_closes
    )
    assert closed[0] is not None and closed[0]["sample_count"] == 3
    assert (
        sampler.finalize_closed_interval(slot, state_path=str(state), read_energy=lambda: None)
        is None
    )
    following = sampler.finalize_closed_interval(
        slot + timedelta(minutes=15), state_path=str(state), read_energy=lambda: None
    )
    assert following is not None
    assert following["sample_count"] == 1
    assert following["pv_kw"] == pytest.approx(3.0)


def test_a_tick_stored_after_the_decision_sample_keeps_the_time_order(tmp_path: Path) -> None:
    """Review 2026-12-10: the tick reads at T, the cycle adds its decision sample at T+2 s, the
    tick stores after it. Start SoC and the newest sample must still follow the time."""
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 12, 10, 12, 0)
    read_at = slot + timedelta(minutes=1)

    def read_while_the_cycle_adds_its_sample() -> dict[str, float]:
        sampler.note_decision_sample(
            _snapshot(), soc_percent=60.0, now=read_at + timedelta(seconds=2), state_path=str(state)
        )
        return _plant()

    assert sampler.tick(
        now=read_at,
        force=True,
        state_path=str(state),
        read_plant=read_while_the_cycle_adds_its_sample,
        read_soc=lambda: 40.0,
        read_flex_chart=lambda: {},
        read_energy=lambda: None,
        read_soc_by_id=lambda: {},
    )
    assert sampler.latest_sample(state_path=str(state))["soc_percent"] == 60.0
    closed = sampler.finalize_closed_interval(
        slot, state_path=str(state), read_energy=lambda: None, now=slot + timedelta(minutes=15)
    )
    assert closed["soc_start_percent"] == 40.0
    assert closed["soc_end_percent"] == 60.0


# -- recorder and planning context ---------------------------------------------------------


def test_signal_thread_reads_stay_out_of_the_cycle_capture(started) -> None:
    eid = "sens_pv_production_active"
    assert inbox.record_push(eid, "1500") in ("new", "ok")
    seen: dict = {}
    done = threading.Event()
    anchor = datetime(2026, 12, 10, 12, 15)

    def sample() -> bool:
        if not done.is_set():
            seen["value"] = inbox.read_push_value(eid)[0]
            seen["anchor"] = anchored_tick()
            done.set()
        return False

    bucket = push_read_replay.open_push_read_capture()
    try:
        with planning_anchor(anchor):
            thread = started(
                SignalThread(sample=sample, heartbeat=lambda: None, sample_interval_sec=0.01)
            )
            thread.resume_sampling()
            assert done.wait(WAIT_SEC)
            assert anchored_tick() == anchor
    finally:
        push_read_replay.close_push_read_capture()
    assert seen["value"] == pytest.approx(1500.0)
    assert eid not in bucket[push_read_replay.KIND_VALUE]
    # The thread does not run on the cycle's planning anchor either.
    assert seen["anchor"] is None


# -- concurrent reads ----------------------------------------------------------------------


def test_push_reads_beside_pushes_and_other_reads_are_safe() -> None:
    power = "sens_pv_production_active"
    counter = "consumer.waschmaschine.sens_energy_total"
    inbox.record_push(power, "100")
    inbox.record_push(counter, "1000")
    readers = 3
    rounds = 200
    stop = threading.Event()
    errors: list[BaseException] = []
    seen_power: set[float] = set()
    seen_counter: set[float] = set()
    reads_done = threading.Semaphore(0)

    def push() -> None:
        # Pushes until every reader finished its rounds, so reads and pushes overlap.
        try:
            i = 0
            while not stop.is_set():
                i = (i + 1) % 300
                inbox.record_push(power, str(100 + i))
                inbox.record_push(counter, str(1000 + i))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def read() -> None:
        try:
            for _ in range(rounds):
                value, _state = inbox.read_push_value(power)
                if value is not None:
                    seen_power.add(value)
                total = inbox.read_push_counter(counter)
                if total is not None:
                    seen_counter.add(total)
                inbox.push_last_ts(power)
                inbox.push_change_info(counter)
                inbox.memory_snapshot()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            reads_done.release()

    pusher = threading.Thread(target=push)
    pusher.start()
    workers = [threading.Thread(target=read) for _ in range(readers)]
    for worker in workers:
        worker.start()
    for _ in range(readers):
        assert reads_done.acquire(timeout=WAIT_SEC * 4)
    stop.set()
    pusher.join(WAIT_SEC)
    for worker in workers:
        worker.join(WAIT_SEC)
    assert not errors
    assert seen_power and seen_power <= {float(100 + i) for i in range(300)}
    assert seen_counter and seen_counter <= {float(1000 + i) for i in range(300)}


def test_a_min_soc_save_waits_for_a_read_of_the_other_thread(monkeypatch) -> None:
    """Review 2026-12-10: the signal thread reads ess_min_soc_state.json (held min SoC) while
    the cycle saves it; on Windows the replace fails while the file is open for reading."""
    from runtime_store import ess_min_soc_state

    ess_min_soc_state.save_min_soc_entry("bat", {"last_written_pct": 10.0})
    reading = threading.Event()
    release = threading.Event()
    real_load = ess_min_soc_state.json.load

    def slow_load(handle):
        if threading.current_thread().name == "reader":
            reading.set()
            release.wait(WAIT_SEC)
        return real_load(handle)

    monkeypatch.setattr(ess_min_soc_state.json, "load", slow_load)
    reader = threading.Thread(target=ess_min_soc_state.load_min_soc_states, name="reader")
    reader.start()
    assert reading.wait(WAIT_SEC)
    saved = threading.Event()
    saver = threading.Thread(
        target=lambda: (
            ess_min_soc_state.save_min_soc_entry("bat", {"last_written_pct": 12.0}),
            saved.set(),
        )
    )
    saver.start()
    assert not saved.wait(0.2)
    release.set()
    assert saved.wait(WAIT_SEC)
    reader.join(WAIT_SEC)
    saver.join(WAIT_SEC)
    assert ess_min_soc_state.load_min_soc_entry("bat")["last_written_pct"] == 12.0


def test_both_threads_get_the_same_cached_adapter() -> None:
    """Without the factory lock both threads build an adapter and the cycle may lose its own."""
    from integrations import ehal_live
    from integrations import ehal_live_adapters as adapters

    built: list[object] = []

    class SlowAdapter:
        def __init__(self, cfg) -> None:
            time.sleep(0.05)
            self.cfg = cfg
            built.append(self)

    settings = {"EHAL_OPENEMS_BASE_URL": "http://openems.test", "EHAL_BACKEND": "openems"}
    got: list[object] = []
    gate = threading.Barrier(2)

    def fetch() -> None:
        gate.wait()
        got.append(adapters.get_openems_adapter())

    ehal_live.reset_adapter_cache()
    try:
        with patch.object(adapters, "OpenemsAdapter", SlowAdapter), patch.object(
            ehal_live.config, "get", side_effect=lambda key, default=None: settings.get(key, default)
        ), patch.object(adapters, "ev_charger_openems_channels", return_value=()):
            workers = [threading.Thread(target=fetch) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(WAIT_SEC)
    finally:
        ehal_live.reset_adapter_cache()
    assert len(built) == 1
    assert got[0] is got[1]


# -- the thread itself ---------------------------------------------------------------------


def test_heartbeat_runs_while_sampling_is_paused(started) -> None:
    beats = threading.Semaphore(0)
    samples: list[int] = []
    started(
        SignalThread(
            sample=lambda: samples.append(1) or True,
            heartbeat=beats.release,
            sample_interval_sec=0.01,
            heartbeat_interval_sec=0.01,
        )
    )
    for _ in range(3):
        assert beats.acquire(timeout=WAIT_SEC)
    assert samples == []


def test_after_sample_tasks_run_only_after_a_stored_sample(started) -> None:
    results = iter([False, True, False, True])
    after: list[str] = []
    finished = threading.Event()

    def sample() -> bool:
        try:
            return next(results)
        except StopIteration:
            finished.set()
            return False

    thread = started(
        SignalThread(
            sample=sample,
            after_sample=(lambda: after.append("flush"), lambda: after.append("learn")),
            heartbeat=lambda: None,
            sample_interval_sec=0.01,
        )
    )
    thread.resume_sampling()
    assert finished.wait(WAIT_SEC)
    assert after == ["flush", "learn", "flush", "learn"]


def test_pause_waits_for_a_running_sample(started) -> None:
    entered = threading.Event()
    release = threading.Event()
    calls: list[int] = []

    def sample() -> bool:
        calls.append(1)
        entered.set()
        release.wait(WAIT_SEC)
        return False

    thread = started(SignalThread(sample=sample, heartbeat=lambda: None, sample_interval_sec=0.01))
    thread.resume_sampling()
    assert entered.wait(WAIT_SEC)
    paused = threading.Event()
    pauser = threading.Thread(target=lambda: (thread.pause_sampling(), paused.set()))
    pauser.start()
    assert not paused.wait(0.1)
    release.set()
    assert paused.wait(WAIT_SEC)
    pauser.join(WAIT_SEC)
    count = len(calls)
    time.sleep(0.1)
    assert len(calls) == count
    assert thread.sampling is False


def test_a_failing_task_is_logged_once_and_the_thread_goes_on(
    started, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[int] = []

    def sample() -> bool:
        calls.append(1)
        raise OSError("inbox gone")

    caplog.set_level(logging.DEBUG, logger="runtime_store.signal_thread")
    thread = started(SignalThread(sample=sample, heartbeat=lambda: None, sample_interval_sec=0.01))
    thread.resume_sampling()
    assert _wait_until(lambda: len(calls) >= 4)
    assert thread.is_alive()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "sampler failed" in errors[0].getMessage()


# The thread ends on purpose here; pytest reports the uncaught SystemExit of that thread.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_ensure_running_starts_a_thread_that_ended(started) -> None:
    ended = threading.Event()

    def sample() -> bool:
        ended.set()
        raise SystemExit  # not an Exception: ends the thread

    thread = started(SignalThread(sample=sample, heartbeat=lambda: None, sample_interval_sec=0.01))
    thread.resume_sampling()
    assert ended.wait(WAIT_SEC)
    assert _wait_until(lambda: not thread.is_alive())
    thread.pause_sampling()
    assert thread.ensure_running() is True
    assert thread.is_alive()
    assert thread.ensure_running() is False


def test_a_stopped_thread_is_not_started_again(started) -> None:
    thread = started(SignalThread(sample=lambda: False, heartbeat=lambda: None, sample_interval_sec=1))
    thread.stop(timeout=WAIT_SEC)
    assert not thread.is_alive()
    assert thread.ensure_running() is False


# -- main.py wiring ------------------------------------------------------------------------


def test_the_wait_poll_no_longer_samples_or_beats() -> None:
    import main as main_module

    with patch.object(main_module.power_interval_sampler, "tick") as tick, patch(
        "runtime_store.daemon_heartbeat.touch_daemon_heartbeat"
    ) as beat, patch.object(main_module.ev_assignment_live, "poll") as ev_poll, patch(
        "runtime_store.usage_ping.spawn_maybe_send_ping"
    ):
        main_module._daemon_wait_poll()
    tick.assert_not_called()
    beat.assert_not_called()
    ev_poll.assert_called_once()


def test_the_daemon_signal_thread_samples_on_its_own_clock() -> None:
    import main as main_module

    thread = main_module._make_signal_thread()
    assert thread._sample_interval == sampler.SAMPLE_INTERVAL_SEC
    with patch.object(main_module.power_interval_sampler, "tick", return_value=True) as tick:
        assert main_module._sampler_tick() is True
    tick.assert_called_once_with(force=True)
