"""Backtesting-UI: cons_data.csv anzeigen, prüfen und generieren."""
from __future__ import annotations

import requests
import streamlit as st

from data import cons_data_store
from opendata.http import ApiUnreachableError
from ui.cons_data_refresh import (
    progress_bar_report,
    regenerate_consumption_baseline,
    render_baseload_floor_notice,
)
from ui.backtesting_results_helpers import cons_data_has_flex_energy
from ui.backtesting_time_ranges import cons_data_section_caption, render_time_range_help
from ui.consumption_display import ConsumptionDisplayMode, render_consumption_display

import config
from house_config.scenario_resolution import DEFAULT_LIVE_SCENARIO_ID

_ARCHIVE_UNREACHABLE = (
    "Verbrauchsdiagramm nicht verfügbar: Die modellierte PV braucht Klimadaten aus dem "
    "Open-Meteo-Archiv, das gerade nicht nutzbar ist ({reason}). Lade die Seite später neu."
)
_MATCH_OK = "Passt zur aktuellen Konfiguration (Verbraucher-IDs und Synthese-Parameter)."
_MATCH_MISSING_META = (
    "Prüfung nicht möglich (keine Meta-Datei) — bitte Verbrauchsdaten neu generieren."
)
_MATCH_ID_MISMATCH = (
    "Verbraucher-IDs in den gespeicherten Daten weichen von der aktuellen "
    "Konfiguration ab — bitte neu generieren."
)
_MATCH_PROFILE_MISMATCH = (
    "Synthese-Parameter (Hausprofil/PV) wurden seit der letzten Generierung geändert — "
    "bitte Verbrauchsdaten neu generieren."
)


def cons_data_ready() -> bool:
    """True nur wenn CSV befüllt und Meta zur aktuellen Synthese passt."""
    if not cons_data_store.is_cons_data_populated():
        return False
    return cons_data_store.cons_data_consumer_match_reason() is None


def _format_match_status(reason: str | None) -> tuple[str, str]:
    if reason is None:
        return "success", _MATCH_OK
    if reason == "missing_meta":
        return "warning", _MATCH_MISSING_META
    if reason == "profile_mismatch":
        return "warning", _MATCH_PROFILE_MISMATCH
    return "warning", _MATCH_ID_MISMATCH


def _render_cons_data_status(path: str) -> bool:
    """Zeitraum + Konfigurations-Abgleich; True wenn die CSV befüllt ist."""
    if not cons_data_store.is_cons_data_populated():
        st.warning(
            "Keine gültigen Verbrauchsdaten vorhanden. "
            "Generiere die Datei aus der Hauskonfiguration, bevor du Szenario-Explorer startest."
        )
        return False
    df = cons_data_store.load_cons_data(path)
    ts_min, ts_max = df.index.min(), df.index.max()
    st.caption(
        f"Zeitraum: {ts_min.strftime('%Y-%m-%d %H:%M')} – "
        f"{ts_max.strftime('%Y-%m-%d %H:%M')} · {len(df)} Stunden"
    )
    match_reason = cons_data_store.cons_data_consumer_match_reason(path)
    level, message = _format_match_status(match_reason)
    if level == "success":
        st.success(message)
        render_baseload_floor_notice()
        _render_cons_data_balance(df)
    else:
        st.warning(message)
    return True


def _render_cons_data_balance(df) -> None:
    """Warn when Σ cons_data in the SE window misses the profile's Jahresverbrauch."""
    from data.cons_data_balance import cons_data_window_balance
    from data.cons_data_house_profile import resolve_runtime_house_profile

    profile = resolve_runtime_house_profile()
    if not profile:
        return
    try:
        balance = cons_data_window_balance(df, profile)
    except (ValueError, RuntimeError, OSError) as exc:
        st.error(f"Verbrauchsbilanz nicht prüfbar: {exc}")
        return
    if balance["status"] != "ok":
        st.warning(balance["message"])


def _render_cons_data_generate_button(*, run_active: bool) -> None:
    clicked = st.button(
        "Verbrauchsdaten generieren (synthetisch, Messwerte bleiben)",
        key="backtesting_cons_data_generate_btn",
        disabled=run_active,
    )
    if run_active:
        # The running SE subprocess reads cons_data.csv; a new file would mix into its result.
        st.caption("Gesperrt, solange der Szenario-Explorer rechnet.")
        return
    if not clicked:
        return
    with st.status("Generiere Verbrauchsdaten…", expanded=True) as status:
        try:
            regenerate_consumption_baseline(progress_bar_report())
        except Exception as exc:
            status.update(label="Generierung fehlgeschlagen", state="error")
            st.error(f"Generierung fehlgeschlagen: {exc}")
        else:
            status.update(label="Verbrauchsdaten generiert", state="complete")
            st.rerun()


def generate_for_first_result() -> bool:
    """Generate the cons data for „Jetzt rechnen“ of the setup assistant; False on an error
    (shown, and the request is dropped so the page does not try again on every rerun)."""
    from ui.setup_assistant_run import clear_first_result_request

    with st.status("Verbrauchsdaten für das erste Ergebnis …", expanded=True) as status:
        try:
            regenerate_consumption_baseline(progress_bar_report())
        except Exception as exc:
            status.update(label="Generierung fehlgeschlagen", state="error")
            st.error(f"Generierung fehlgeschlagen: {exc}")
            clear_first_result_request()
            return False
        status.update(label="Verbrauchsdaten generiert", state="complete")
    return cons_data_ready()


def _pv_scenario_context() -> tuple[list | None, str | None]:
    """Szenarien + Live-ID für die PV-Overlays; (None, None) mit Hinweis, wenn nicht auflösbar."""
    try:
        return (
            config.get_backtesting_scenarios(),
            config.get_live_scenario_id() or DEFAULT_LIVE_SCENARIO_ID,
        )
    except ValueError:
        st.caption(
            "PV-Vergleich ausgeblendet: Die Szenarien sind nicht auflösbar "
            "(Fehler unter „Konfigurierte Szenarien“)."
        )
        return None, None


def _render_cons_data_charts(path: str) -> None:
    df = cons_data_store.load_cons_data(path)
    if not cons_data_has_flex_energy(df):
        st.warning(
            "Flexible Verbraucher haben in `cons_data.csv` keine "
            "messbaren Werte (nur Basislast). Bitte Daten neu generieren."
        )
    scenarios_for_pv, live_id = _pv_scenario_context()
    try:
        render_consumption_display(
            ConsumptionDisplayMode.CONS_DATA,
            key_prefix="backtesting_cons_data",
            cons_data=df,
            reset_token=str(df.index.max()),
            scenarios_for_pv=scenarios_for_pv,
            live_scenario_id=live_id,
        )
    except ValueError as exc:
        st.error(f"Verbrauchsdaten konnten nicht visualisiert werden: {exc}")
    except (ApiUnreachableError, requests.RequestException) as exc:
        # Scoped: only the chart needs the archive; status, scenarios and run buttons still render.
        st.error(_ARCHIVE_UNREACHABLE.format(reason=exc))


def render_cons_data_section(*, run_active: bool = False) -> bool:
    """Zeigt Verbrauchsdaten-Abschnitt; gibt True zurück wenn Backtesting starten kann.

    ``run_active``: an SE run of this session is going, so generating is locked.
    """
    path = cons_data_store.get_output_path()
    st.subheader("Verbrauchsdaten (`cons_data.csv`)")
    st.caption(f"Pfad: `{path}`")
    st.caption(cons_data_section_caption())
    render_time_range_help(key="backtesting_time_ranges_cons_data")

    populated = _render_cons_data_status(path)
    _render_cons_data_generate_button(run_active=run_active)
    if populated:
        _render_cons_data_charts(path)

    return cons_data_ready()
