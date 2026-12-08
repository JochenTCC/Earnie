"""Produktiv-Durchlauf-Kontext für das Live-Sankey (main.py → App)."""
from __future__ import annotations

from optimizer import steuerbefehl_for_mode
from runtime_store import run_state
from runtime_store.ehal_setup import active_ehal_backend, backend_label
from ui.number_format import format_decimal
from ui.chart_colors import (
    SANKEY_DEFAULT_LINK_COLOR,
    SANKEY_FLEX_MISMATCH_COLOR,
    SANKEY_SOLL_PLACEHOLDER_LINK_COLOR,
)

PRODUKTIV_RUN_FRESH_SEC = 120
KW_TOLERANCE = 0.02
MIN_REAL_FLOW_KW = 0.01
SOLL_PLACEHOLDER_FRACTION = 0.05
FLEX_MISMATCH_COLOR = SANKEY_FLEX_MISMATCH_COLOR
_DEFAULT_LINK_COLOR = SANKEY_DEFAULT_LINK_COLOR
_SOLL_PLACEHOLDER_LINK_COLOR = SANKEY_SOLL_PLACEHOLDER_LINK_COLOR


def soll_placeholder_flow_kw(sink_sum_kw: float) -> float | None:
    """Placeholder link width: 5% of real sink sum; None if not drawable."""
    placeholder = float(sink_sum_kw) * SOLL_PLACEHOLDER_FRACTION
    if placeholder <= MIN_REAL_FLOW_KW:
        return None
    return placeholder


def mode_label(mode: int) -> str:
    return {
        0: "Normal",
        1: "Zwangs-Laden",
        2: "Halten",
        3: "Zwangs-Entladen",
    }.get(int(mode), str(mode))


def kw_match(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) <= KW_TOLERANCE


def has_produktiv_run(state: dict | None) -> bool:
    """Letzter erfolgreicher main.py-Lauf — Soll-Werte im Sankey anzeigen."""
    return bool(state and state.get("success"))


def produktiv_run_fresh(state: dict | None) -> bool:
    """Durchlauf jünger als PRODUKTIV_RUN_FRESH_SEC (z. B. für Live-Snapshot)."""
    if not has_produktiv_run(state):
        return False
    age = run_state.age_seconds(state)
    return age is not None and age <= PRODUKTIV_RUN_FRESH_SEC


def _format_age_text(age_sec: float | None) -> str:
    if age_sec is None:
        return "?"
    if age_sec < 120:
        return f"{int(age_sec)} s"
    return f"{int(age_sec // 60)} min"


_MISSING = "—"


def _mode_text(state: dict) -> str:
    mode = state.get("mode")
    return _MISSING if mode is None else mode_label(int(mode))


def _target_power_text(state: dict) -> str:
    power = state.get("target_power_kw")
    return _MISSING if power is None else format_decimal(float(power))


def _target_soc_text(state: dict) -> str:
    soc = state.get("target_soc_percent")
    return _MISSING if soc is None else f"{float(soc):.0f}"


def produktiv_caption(state: dict | None) -> str:
    if not has_produktiv_run(state):
        label = backend_label(active_ehal_backend())
        return (
            "Noch kein Produktiv-Durchlauf von **main.py** — "
            f"Anzeige nur mit Live-Daten aus {label}."
        )
    completed = state.get("completed_at", "?")
    age_txt = _format_age_text(run_state.age_seconds(state))
    # A value the run did not report shows as "—", not as 0 / Normal.
    caption = (
        f"Letzter Produktiv-Durchlauf: **{completed}** · vor **{age_txt}** · "
        f"Modus: **{_mode_text(state)}** · "
        f"Ziel: **{_target_power_text(state)} kW** / **{_target_soc_text(state)} % SoC**"
    )
    if not produktiv_run_fresh(state):
        caption += " · _Soll-Werte aus diesem Lauf, Live kann abweichen._"
    return caption


def _soll_flex_kw(state: dict, consumer_id: str) -> float:
    return float((state.get("consumer_powers_kw") or {}).get(consumer_id, 0.0) or 0.0)


def battery_node_label(
    current_soc: float | None, battery_kw: float, state: dict
) -> str:
    if battery_kw >= 0:
        live_txt = f"live Entladen {format_decimal(battery_kw)} kW"
    else:
        live_txt = f"live Laden {format_decimal(abs(battery_kw))} kW"
    mode = state.get("mode")
    target_power = state.get("target_power_kw")
    if mode is None:
        cmd = _MISSING
    else:
        # A forced mode without reported power names it as "—", not as 0 kW.
        cmd = steuerbefehl_for_mode(
            int(mode), float(target_power) if target_power is not None else _MISSING
        )
    soc_txt = f"{format_decimal(float(current_soc), 1)} %" if current_soc is not None else "SoC —"
    return (
        f"🔋 Batterie ({soc_txt} · {live_txt} · "
        f"Soll: {cmd} → {_target_soc_text(state)} % SoC)"
    )


def ev_soc_label_suffix(ev_soc_percent: float | None) -> str:
    if ev_soc_percent is None:
        return ""
    return f" · {format_decimal(float(ev_soc_percent), 1)} % SoC"


def flex_node_label(
    name: str,
    live_kw: float,
    consumer_id: str,
    state: dict,
    ev_soc_percent: float | None = None,
) -> str:
    soll_kw = _soll_flex_kw(state, consumer_id)
    return (
        f"⚡ {name} (live {format_decimal(live_kw)} kW · Soll {format_decimal(soll_kw)} kW"
        f"{ev_soc_label_suffix(ev_soc_percent)})"
    )


def flex_node_color(
    palette_color: str,
    live_kw: float,
    consumer_id: str,
    state: dict,
) -> str:
    if not kw_match(live_kw, _soll_flex_kw(state, consumer_id)):
        return FLEX_MISMATCH_COLOR
    return palette_color


def flex_sankey_link(
    live_kw: float,
    consumer_id: str,
    state: dict | None,
    sink_sum_kw: float,
) -> tuple[float | None, bool]:
    """
    Sankey-Link für einen Flex-Verbraucher.

    Gibt (link_kw, is_soll_placeholder) zurück. link_kw=None → kein sichtbarer Link.
    Platzhalter-Band (5% der realen Sink-Summe) nur zur Knoten-Sichtbarkeit
    wenn live≈0, Soll>0.
    """
    live = float(live_kw or 0.0)
    if live > MIN_REAL_FLOW_KW:
        return live, False
    if not has_produktiv_run(state):
        return None, False
    soll = _soll_flex_kw(state, consumer_id)
    if soll > MIN_REAL_FLOW_KW:
        placeholder = soll_placeholder_flow_kw(sink_sum_kw)
        if placeholder is None:
            return None, False
        return placeholder, True
    return None, False


def flex_link_hover(
    live_kw: float,
    consumer_id: str,
    state: dict,
    is_placeholder: bool,
) -> str:
    if is_placeholder:
        soll = _soll_flex_kw(state, consumer_id)
        return f"Geplant (inaktiv)<br>Soll: {format_decimal(soll)} kW<br>Ist: {format_decimal(0.0)} kW"
    return f"Ist: {format_decimal(float(live_kw or 0.0))} kW"
