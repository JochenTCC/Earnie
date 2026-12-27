"""When to fetch a stored forecast again. Design: internal doc ``open-meteo-fetch-plan``."""
from __future__ import annotations

from dataclasses import dataclass

REASON_EMPTY = "empty"
REASON_MAX_AGE = "max_age"
REASON_NEW_RUN = "new_run"


@dataclass(frozen=True)
class RefreshPolicy:
    """Age limits and waits after a failure [s]; ``max_fallback_age_s`` = 0: stored data never stands in."""

    max_age_s: float
    max_fallback_age_s: float
    retry_ahead_s: float
    retry_in_use_s: float

    def usable_after_failure(self, fetched_at: float, now: float) -> bool:
        return now - fetched_at < self.max_fallback_age_s

    def retry_pending(self, failed_at: float | None, now: float, *, ahead: bool) -> bool:
        """True while the wait after a failed request is running; ``ahead``: loading before the use."""
        wait_s = self.retry_ahead_s if ahead else self.retry_in_use_s
        return failed_at is not None and now - failed_at < wait_s


def refresh_due(
    fetched_at: float | None,
    now: float,
    policy: RefreshPolicy,
    *,
    needed_until: float | None = None,
    run_usable_at: float | None = None,
) -> str | None:
    """Reason for a fetch (``REASON_*``) or None; all times in epoch seconds."""
    if fetched_at is None:
        return REASON_EMPTY
    reference = now if needed_until is None else max(now, needed_until)
    if reference - fetched_at >= policy.max_age_s:
        return REASON_MAX_AGE
    if run_usable_at is not None and fetched_at < run_usable_at <= now:
        return REASON_NEW_RUN
    return None
