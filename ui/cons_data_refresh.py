"""Regenerate the consumption baseline (cons_data + profiles) after a house-profile change."""
from __future__ import annotations

from collections.abc import Callable

from data import cons_data_store
from ui.frontend import st

_STALE_REASONS = {
    "profile_mismatch": "Die Hauskonfiguration wurde seit der letzten Erzeugung geändert",
    "id_mismatch": "Die Verbraucher der Hauskonfiguration haben sich geändert",
    "missing_meta": "Zu den Verbrauchsdaten fehlt die Meta-Datei",
}


# [s]
GENERATION_FETCH_BUDGET_S = 120.0
_SYNTHESIS_SHARE = 0.9

# (done share 0…1, German text for the user)
ProgressReport = Callable[[float, str], None]


def regenerate_consumption_baseline(report: ProgressReport | None = None) -> None:
    """Rewrite the synthetic cons_data rows (measured hours stay) and the consumption profiles."""
    from data import profile_manager
    from opendata import fetch_budget
    from scripts.generate_cons_data import generate

    def synthesis(fraction: float, slot) -> None:
        if report is not None:
            report(
                _SYNTHESIS_SHARE * fraction,
                f"Verbrauch berechnen: {slot:%m/%Y} ({fraction:.0%}) — "
                "Klimadaten werden je Kalenderjahr von Open-Meteo geladen",
            )

    if report is not None:
        report(0.0, "Starte Generierung …")
    with fetch_budget(GENERATION_FETCH_BUDGET_S):
        generate(source="synthetic", progress=synthesis)
    if report is not None:
        report(_SYNTHESIS_SHARE, "Verbrauchsprofile berechnen …")
    profile_manager.generate_consumption_profile()
    if report is not None:
        report(1.0, "Fertig")


def progress_bar_report() -> ProgressReport:
    """A Streamlit progress bar at the current position as a ``report`` callback."""
    bar = st.progress(0.0, text="Starte Generierung …")

    def report(fraction: float, text: str) -> None:
        bar.progress(min(max(fraction, 0.0), 1.0), text=text)

    return report


def stale_baseline_reason() -> str | None:
    """Why the stored consumption baseline no longer fits the live house profile, or None."""
    if not cons_data_store.is_cons_data_populated():
        return None
    return cons_data_store.cons_data_consumer_match_reason()


def baseload_floor_text() -> str | None:
    """Warning when the synthetic hours carry almost no base load, else ``None``."""
    if not cons_data_store.is_cons_data_populated() or stale_baseline_reason() is not None:
        return None
    message = (cons_data_store.load_cons_data_meta() or {}).get("baseload_floor_message")
    if not message:
        return None
    return (
        f"**Kaum Grundlast in der Verbrauchs-Baseline:** {message} Für Stunden ohne "
        "Messwerte plant Earnie sonst mit zu wenig Verbrauch. Nach der Änderung im "
        "Hauskonfigurator die Baseline neu erzeugen."
    )


def render_baseload_floor_notice() -> None:
    text = baseload_floor_text()
    if text is not None:
        st.warning(text)


def stale_baseline_text(reason: str) -> str:
    cause = _STALE_REASONS.get(reason, f"Abgleich fehlgeschlagen ({reason})")
    return (
        f"**Verbrauchs-Baseline veraltet:** {cause}. Die synthetischen Verbrauchsdaten "
        "und die daraus berechneten Profile (Planung, SoC BL Ziel) passen nicht mehr dazu. "
        "Beim Neu-Erzeugen bleiben alle gemessenen Stunden erhalten."
    )


def render_stale_baseline_notice() -> None:
    """Live monitor: warn about a stale baseline and offer to regenerate it."""
    reason = stale_baseline_reason()
    if reason is None:
        return
    st.warning(stale_baseline_text(reason))
    if not st.button("Baseline neu erzeugen", key="live_cons_data_regenerate_btn"):
        return
    with st.status("Erzeuge Verbrauchs-Baseline…", expanded=True) as status:
        try:
            regenerate_consumption_baseline(progress_bar_report())
        except Exception as exc:
            status.update(label="Erzeugung fehlgeschlagen", state="error")
            st.error(f"Erzeugung fehlgeschlagen: {exc}")
        else:
            status.update(label="Verbrauchs-Baseline erneuert", state="complete")
            st.rerun()
