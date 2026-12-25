"""Runs the scheduler loop of ``main.py`` on a virtual clock and prints one JSON line per cycle.

Only the body of a cycle is replaced: it takes ``plan_sec`` to plan, then uses the real hold. The
loop is the code of the ``__main__`` block, so the test sees the real choice of the slot.

Usage: ``python -m tests.main_loop_runner <start ISO> <end ISO> <plan_sec> <runtime dir> [abort HH:MM:SS]``
with ``TZ`` set in the environment.
"""
from __future__ import annotations

import ast
import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

VIENNA = ZoneInfo("Europe/Vienna")


class _Finished(BaseException):
    pass


def _loop_code(main_file: str):
    tree = ast.parse(Path(main_file).read_text(encoding="utf-8"))
    block = tree.body[-1]
    first = next(
        i
        for i, node in enumerate(block.body)
        if isinstance(node, ast.AnnAssign) and node.target.id == "_setup_gate_state"
    )
    return compile(ast.Module(block.body[first:], []), main_file, "exec")


def main() -> None:
    start, end = (datetime.fromisoformat(arg) for arg in sys.argv[1:3])
    plan_sec, abort_at = float(sys.argv[3]), sys.argv[5:]
    from tests import early_start_runner

    early_start_runner._configure_env(Path(sys.argv[4]))
    early_start_runner._block_network()
    import time_machine

    clock = time_machine.travel(start, tick=False).start()
    elapsed = [0.0]

    def advance(seconds: float) -> None:
        elapsed[0] += seconds
        clock.shift(timedelta(seconds=seconds))
        if datetime.now(timezone.utc) > end:
            raise _Finished

    time.sleep = advance
    time.monotonic = lambda: elapsed[0]
    import main as daemon
    from optimizer.schedule import quarter_hour_slot_start
    from runtime_store.planning_clock import planning_now

    def cycle(_trigger, _timing, tick=None) -> bool:
        started = datetime.now(VIENNA)
        planned = quarter_hour_slot_start(planning_now(VIENNA))
        if started.strftime("%H:%M:%S") in abort_at:
            return False
        advance(plan_sec)
        if tick is not None:
            daemon._hold_until_tick(tick, on_poll=None, sleep_fn=advance, clock_fn=lambda: elapsed[0])
        written = datetime.now(timezone.utc)
        row = {"planned": planned.astimezone(timezone.utc), "written": written}
        print(json.dumps({key: value.isoformat() for key, value in row.items()}), flush=True)
        return True

    daemon._main_cycle = cycle
    daemon._setup_gates_open = lambda *_a: True
    daemon._make_signal_thread = lambda: SimpleNamespace(start=lambda: None, resume_sampling=lambda: None)
    daemon._prefetch_for_next_cycle = daemon._measure_solver_index = lambda *_a: None
    daemon.wait_until_next_run = lambda total_wait_sec, **_kw: advance(max(0.0, total_wait_sec))
    import runtime_store.shadow.hooks as hooks
    import runtime_store.usage_ping as usage_ping

    hooks.after_prod_cycle = usage_ping.spawn_maybe_send_ping = lambda *_a, **_kw: None
    logging.disable(logging.CRITICAL)
    try:
        exec(_loop_code(daemon.__file__), daemon.__dict__)
    except _Finished:
        pass


if __name__ == "__main__":
    main()
