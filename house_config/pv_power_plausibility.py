"""Plausibility of the PV power in ``components.json`` (warnings only, never a correction).

Two cases, both typical for Wp entered as kWp:

- one PV array above ``PV_ARRAY_KWP_WARN_ABOVE``;
- the kWp sum of the arrays on one inverter above ``PV_SUM_TO_INVERTER_INPUT_WARN_FACTOR``
  times its ``max_pv_input_kw`` (only when that limit is set).

The values stay as entered; the caller shows or logs the messages (decided 2026-12-11:
warning, not an error, so large plants and running daemons are not stopped).
"""
from __future__ import annotations

PV_ARRAY_KWP_WARN_ABOVE = 100.0
PV_SUM_TO_INVERTER_INPUT_WARN_FACTOR = 2.0

_WP_HINT = "Wurde die Leistung in Wp statt kWp eingetragen (z. B. 7140 statt 7,14)?"


def _de(value: float) -> str:
    """German decimal comma, no trailing zeros (messages are shown to the user)."""
    return f"{float(value):g}".replace(".", ",")


def _name(entry: dict) -> str:
    return str(entry.get("label") or entry.get("id") or "").strip() or "(ohne Bezeichnung)"


def pv_array_kwp_warning(kwp: float, *, label: str) -> str | None:
    """Warning text for one array above the plausible upper bound, else ``None``."""
    if float(kwp) <= PV_ARRAY_KWP_WARN_ABOVE:
        return None
    return (
        f"PV-Feld „{label}“: {_de(kwp)} kWp liegt über {_de(PV_ARRAY_KWP_WARN_ABOVE)} kWp. "
        f"{_WP_HINT}"
    )


def _inverter_sum_warnings(pv_systems: list[dict], inverters: list[dict]) -> list[str]:
    kwp_by_inverter: dict[str, float] = {}
    for pv in pv_systems:
        inverter_id = str(pv.get("inverter_id") or "").strip()
        if inverter_id:
            kwp_by_inverter[inverter_id] = kwp_by_inverter.get(inverter_id, 0.0) + float(pv["pv_kwp"])
    messages: list[str] = []
    for inverter in inverters:
        max_pv_raw = inverter.get("max_pv_input_kw")
        kwp_sum = kwp_by_inverter.get(str(inverter.get("id") or "").strip())
        if max_pv_raw is None or kwp_sum is None:
            continue
        max_pv = float(max_pv_raw)
        if kwp_sum <= PV_SUM_TO_INVERTER_INPUT_WARN_FACTOR * max_pv:
            continue
        messages.append(
            f"Wechselrichter „{_name(inverter)}“: die PV-Felder haben zusammen {_de(kwp_sum)} kWp, "
            f"das ist mehr als das {_de(PV_SUM_TO_INVERTER_INPUT_WARN_FACTOR)}-Fache der "
            f"max. PV-Eingangsleistung ({_de(max_pv)} kW). {_WP_HINT}"
        )
    return messages


def pv_power_warnings(pv_systems: list[dict], inverters: list[dict]) -> list[str]:
    """All warnings for the given ``pv_systems[]`` / ``inverters[]`` (entries of ``normalize_components_document``, with ``pv_kwp``)."""
    messages = [
        message
        for pv in pv_systems
        if (message := pv_array_kwp_warning(float(pv["pv_kwp"]), label=_name(pv))) is not None
    ]
    return messages + _inverter_sum_warnings(pv_systems, inverters)
