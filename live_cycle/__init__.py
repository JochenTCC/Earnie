"""Phases of the daemon's optimization cycle (``main._main_cycle``).

``main.py`` keeps the orchestrator, the daemon loop and the closed-interval state; the
phase helpers live here, one module per group of phases (``docs/dev/done/main-cycle-split.md``).
They log under the ``main`` logger, as the cycle always did.
"""
