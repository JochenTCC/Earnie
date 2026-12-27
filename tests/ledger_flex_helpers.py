"""Shared test helper for the savings ledger day close."""
from __future__ import annotations

from runtime_store import savings_ledger as sl
from runtime_store import savings_ledger_flex as slf


def no_flex(_state: sl.LedgerState) -> slf.FlexDayInputs:
    """``day_flex`` without any consumers."""
    return slf.FlexDayInputs(consumers=[], profiles_kw={}, windows={})
