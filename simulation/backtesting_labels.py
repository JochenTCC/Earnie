"""Scenario Explorer constants shared by the run script and the Streamlit UI.

They live here, not in ``scripts/run_backtesting.py``, because that script loads the config
(with the migration gate) at import; the UI must not run that just to read a label.
"""
from __future__ import annotations

HISTORICAL_REFERENCE_LABEL = "Historisch (ohne Optimierung, ohne PV/Batterie)"
# Fallback when cons_data has no bounds yet (tests / empty site).
BACKTESTING_YEAR = 2026
