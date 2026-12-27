"""SE reference flows shared per physical setup and booked per tariff."""
from __future__ import annotations

import json
from typing import NamedTuple

import pandas as pd

import config
from data import feed_in_prices
from data.backtesting_prices import market_for_prices
from data.tared_slot_prices import TARED_PRICING_KEY
from data.market_prices import epex_prices_for_slots

# scenario keys that only price energy
PRICE_PARAM_KEYS = frozenset(
    {
        TARED_PRICING_KEY,
        "_import_tariff_spec",
        "_export_tariff_spec",
        "k_push_cent",
        "market_zone",
    }
)


def physical_setup_key(scenario_params: dict | None) -> str | None:
    """Sharing key of a reference's flows without price keys; ``None`` without params."""
    if scenario_params is None:
        return None
    physical = {k: v for k, v in scenario_params.items() if k not in PRICE_PARAM_KEYS}
    return json.dumps(physical, sort_keys=True, default=str)


class SharedReferencePlan(NamedTuple):
    """``computed``: result ids to compute. ``rebooked``: result id → computed source id."""

    computed: list[str]
    rebooked: dict[str, str]


def share_by_physical_setup(specs: list[tuple[str, dict | None]]) -> SharedReferencePlan:
    """The first result id of each physical setup is computed, the others are rebooked."""
    computed: list[str] = []
    rebooked: dict[str, str] = {}
    owner_by_key: dict[str, str] = {}
    for ref_id, params in specs:
        key = physical_setup_key(params)
        if key is None or key not in owner_by_key:
            computed.append(ref_id)
            if key is not None:
                owner_by_key[key] = ref_id
            continue
        rebooked[ref_id] = owner_by_key[key]
    return SharedReferencePlan(computed, rebooked)


def rebook_reference_frame(
    frame: pd.DataFrame,
    prices_df: pd.DataFrame,
    scenario_params: dict,
) -> pd.DataFrame:
    """Copy of ``frame`` with its energy flows booked at the tariff of ``scenario_params``."""
    from simulation.engine import _brutto_prices_for_slots

    slots = [pd.Timestamp(ts).to_pydatetime() for ts in frame.index]
    buy_cent = _brutto_prices_for_slots(prices_df, slots, scenario_params=scenario_params)
    sell_cent = feed_in_prices.export_cents_for_slots(
        slots,
        epex_prices_for_slots(prices_df, slots),
        config.get_backtesting_feed_in_settings(runtime_override=scenario_params),
        market_for=market_for_prices(prices_df, None),
    )
    out = frame.copy()
    out["k_act"] = [float(value) for value in buy_cent]
    out["k_push_act"] = [float(value) for value in sell_cent]
    out["import_cost_eur"] = out["import_kwh"] * out["k_act"] / 100.0
    out["export_earn_eur"] = out["export_kwh"] * out["k_push_act"] / 100.0
    out["sim_cost"] = out["import_cost_eur"] - out["export_earn_eur"]
    return out


def fill_rebooked_results(
    results: dict[str, pd.DataFrame],
    plan: SharedReferencePlan,
    params_by_ref_id: dict[str, dict],
    prices_df: pd.DataFrame,
) -> None:
    """Add every rebooked result id to ``results`` from its computed source."""
    for ref_id, source_id in plan.rebooked.items():
        if source_id not in results:
            raise KeyError(f"Referenz '{source_id}' fehlt, '{ref_id}' teilt ihre Energieflüsse.")
        results[ref_id] = rebook_reference_frame(
            results[source_id], prices_df, params_by_ref_id[ref_id]
        )
