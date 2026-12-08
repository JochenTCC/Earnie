"""The autouse fixture ``_isolated_runtime_dir`` gives every test a runtime dir of its own.

Regression: ``_restore_default_test_config_after_test`` ran after it and set
``EARNIE_RUNTIME_PATH`` back to the one import-time dir of the process, so all tests of a
worker shared it. A push inbox flushed by one test was loaded by the next one
(``test_the_inbox_tracks_when_a_repeated_value_changed_and_how_often`` got the change
interval of the slow-counter test before it, 119.99 instead of 120 s).
"""
from __future__ import annotations

from pathlib import Path

from runtime_store import ehal_push_inbox
from runtime_store.persist_paths import runtime_dir

_ID = "grid.meter.sens_grid_energy_import"


def test_a_test_runs_in_a_runtime_dir_of_its_own(tmp_path_factory):
    assert Path(runtime_dir()).is_relative_to(tmp_path_factory.getbasetemp())


def test_one_test_flushes_its_push_inbox_to_disk():
    ehal_push_inbox.record_push(_ID, "100.000")
    ehal_push_inbox.flush_inbox_now()

    assert _ID in ehal_push_inbox.load_inbox()


def test_the_next_test_does_not_find_that_inbox():
    assert ehal_push_inbox.load_inbox() == {}
