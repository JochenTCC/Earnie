"""EHAL-Com warnings for energy counters too coarse or not matching the power."""
from __future__ import annotations

from typing import Any

from integrations.loxone_meter_energy import COUNTER_MAX_STEP_KWH, coarse_channel_label


def coarse_counter_warning_text(
    channels: dict[str, str],
    consumers: list[dict[str, Any]] | None = None,
) -> str | None:
    """Markdown warning for ``{channel: last seen}``; ``None`` when nothing is coarse."""
    if not channels:
        return None
    lines = [
        f"- {coarse_channel_label(channel, consumers)} — zuletzt {seen.replace('T', ' ')}"
        for channel, seen in sorted(channels.items())
    ]
    step = f"{COUNTER_MAX_STEP_KWH:.2f}".replace(".", ",")
    return (
        "**Zählerstände zu grob — bitte handeln.** Diese Zähler melden ihren Stand nur "
        f"in Schritten über {step} kWh (z. B. ganze kWh):\n\n"
        + "\n".join(lines)
        + "\n\nEine Viertelstunde bekäme sonst den ganzen Zählerschritt (1 kWh = 4 kW) und "
        "die übrigen 0. Earnie nimmt für diese Kanäle deshalb den Leistungs-Mittelwert, "
        "nicht den Zähler. **Abhilfe:** den Zählerstand mit 3 Nachkommastellen senden — "
        "Loxone: im Virtual-Output-Befehl `<v.3>` statt `<v>`; kommt der Wert schon als "
        "`…000` an, liefert bereits der Zähler in Loxone nur ganze kWh (Quelle bzw. "
        "Zählerbaustein prüfen). Home Assistant: Energie-Sensor mit Wh-Auflösung. Die "
        "Warnung verschwindet, sobald der Zähler wieder fein genug zählt."
    )


def _kw(value: Any) -> str:
    return f"{float(value):.2f}".replace(".", ",")


def mismatched_counter_warning_text(
    channels: dict[str, dict[str, Any]],
    consumers: list[dict[str, Any]] | None = None,
) -> str | None:
    """Markdown warning for counters whose power does not match the sample mean."""
    if not channels:
        return None
    lines = [
        f"- {coarse_channel_label(channel, consumers)} — zuletzt "
        f"{str(entry.get('seen') or '').replace('T', ' ')}: Zähler {_kw(entry['counter_kw'])} kW, "
        f"Leistung im Mittel {_kw(entry['mean_kw'])} kW"
        for channel, entry in sorted(channels.items())
    ]
    return (
        "**Zähler passt nicht zur Leistung — bitte prüfen.** Für diese Kanäle ergibt der "
        "Zählerstand je Viertelstunde eine ganz andere Leistung als die gemessene Leistung:\n\n"
        + "\n".join(lines)
        + "\n\nMeist hängt am Zähler das falsche Register oder ein Zähler, der mehr zählt, "
        "z. B. der Gesamtertrag eines Hybrid-Wechselrichters (zählt die Batterieentladung "
        "mit) statt des PV-Ertrags. Earnie nimmt für diese Viertelstunden den "
        "Leistungs-Mittelwert, nicht den Zähler. **Abhilfe:** prüfen, welcher Zähler den "
        "Wert liefert (Loxone: Quelle des Virtual Output; Home Assistant: Energie-Sensor), "
        "oder das Energiefeld nicht senden. Die Warnung verschwindet, sobald Zähler und "
        "Leistung wieder zusammenpassen."
    )


def counter_warnings() -> list[str]:
    """Both warnings with the channels the sampler has marked."""
    from integrations.loxone_meter_energy import load_live_profile_consumers
    from runtime_store.power_interval_sampler import (
        coarse_counter_channels,
        mismatched_counter_channels,
    )

    consumers = load_live_profile_consumers()
    texts = (
        coarse_counter_warning_text(coarse_counter_channels(), consumers),
        mismatched_counter_warning_text(mismatched_counter_channels(), consumers),
    )
    return [text for text in texts if text]


def render_coarse_counter_warning() -> None:
    from ui.frontend import st

    for text in counter_warnings():
        st.warning(text)
