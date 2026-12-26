"""Live-Modus: Sunset-Horizont-Anzeige aus main.py-Persistenz (opt-in UI-Simulation)."""
from __future__ import annotations

from datetime import datetime, timedelta

import streamlit as st
import pandas as pd

import config
from data import consumer_targets, live_consumption, profile_manager
from data.tared_live_market import fetch_live_day_ahead_prices
from runtime_store import (
    main_daemon,
    power_interval_sampler,
    run_state,
    savings_ledger_store,
)
from runtime_store.live_optimization_debug import (
    NO_PLAN_AUTOMATIK,
    NO_PLAN_FORECAST_FAILED,
    NO_PLAN_FORECAST_FAILED_LABEL,
    NO_PLAN_LABEL,
    snapshot_no_plan,
)
from runtime_store.live_display_loader import (
    load_live_display_snapshot,
    snapshot_completed_at,
)
from optimizer import schedule as optimization_schedule
import optimizer
from ui.chart_context import build_live_chart_context, live_now
from ui.fragment_refresh import CHARTS_FRAGMENT_RUN_EVERY, main_sync_poll_interval_sec
from ui.history_navigation import (
    get_s2_cycle_offset,
    get_s2_segment_index,
    get_s2_span,
    render_s2_nav_buttons,
)
from ui.help_hint import render_status_with_help
from ui.ledger_kpi import render_ledger_kpi
from ui.main_py_sync import MAIN_PY_SYNC_HELP, main_py_sync_status_message
from ui.runtime_config import reload_runtime_config, simulation_settings_fingerprint
from ui.sankey import render_live_power_flow
from ui.support_package import remember_live_soc
from ui.simulation_results import (
    SESSION_LIVE_DISPLAY_BUNDLE,
    build_optimization_display_bundle,
    build_optimization_display_bundle_from_snapshot,
    render_optimization_chart1,
    render_optimization_chart2,
)

SESSION_OPT_IN_SIMULATION = "live_opt_in_simulation_confirmed"
SESSION_SNAPSHOT_CACHE_KEY = "live_display_snapshot_cache_key"
# Reason (``NO_PLAN_*``) while the last main.py cycle has no chart plan: Chart 1 says so.
SESSION_LIVE_NO_PLAN = "live_display_no_plan"
NO_PLAN_NOTICE = (
    f"Chart 1: **{NO_PLAN_LABEL}** — der letzte main.py-Lauf fand keinen optimalen Plan "
    "und hat die Batterie auf Automatik gestellt. Es gibt für diesen Lauf keinen Plan "
    "und keine Ersparnis-Prognose."
)
NO_PLAN_FORECAST_FAILED_NOTICE = (
    f"Chart 1: **{NO_PLAN_FORECAST_FAILED_LABEL}** — der letzte main.py-Lauf hat einen "
    "Plan berechnet, aber Chart 1 und die Ersparnis-Prognose dazu konnten nicht erstellt "
    "werden (Ursache im Log: „Einsparungs-Prognose konnte nicht berechnet werden“ oder "
    "„Snapshot konnte nicht gespeichert werden“). Der Plan des vorherigen Laufs wird nicht "
    "angezeigt."
)


def _no_plan_notice(reason: str) -> str:
    if reason == NO_PLAN_FORECAST_FAILED:
        return NO_PLAN_FORECAST_FAILED_NOTICE
    if reason == NO_PLAN_AUTOMATIK:
        return NO_PLAN_NOTICE
    # A reason this page does not know: name it instead of guessing a cause.
    return (
        f"Chart 1: **kein Plan** — der letzte main.py-Lauf meldet den unbekannten Grund "
        f"„{reason}“. Es gibt für diesen Lauf keinen Plan und keine Ersparnis-Prognose."
    )


def _render_main_py_sync_notice(
    retry_sec: int,
    sync_wait_sec: int,
    reason: str,
    *,
    key: str,
    prominent: bool,
) -> None:
    render_status_with_help(
        main_py_sync_status_message(retry_sec, sync_wait_sec, reason),
        MAIN_PY_SYNC_HELP,
        key=key,
        prominent=prominent,
    )


def _snapshot_cache_key(
    current_slot: str,
    snapshot: dict | None,
    cycle_offset: int,
    segment_index: int,
    span: str,
) -> str:
    completed = snapshot_completed_at(snapshot) or ""
    # main.py writes the display snapshot before it books the ledger slot; without the
    # ledger's last booked slot in the key, Chart 2 lags one slot until the next run.
    ledger_state = savings_ledger_store.peek_state().state
    ledger_last = (
        ledger_state.last_slot_start.isoformat()
        if ledger_state is not None and ledger_state.last_slot_start is not None
        else ""
    )
    return (
        f"{current_slot}|{completed}|{simulation_settings_fingerprint()}"
        f"|s2:{cycle_offset}:{segment_index}:{span}|ledger:{ledger_last}"
    )


def _store_bundle_from_snapshot(snapshot: dict) -> bool:
    no_plan = snapshot_no_plan(snapshot)
    if no_plan:
        st.session_state.pop(SESSION_LIVE_DISPLAY_BUNDLE, None)
        st.session_state[SESSION_LIVE_NO_PLAN] = no_plan
        return True
    st.session_state.pop(SESSION_LIVE_NO_PLAN, None)
    bundle = build_optimization_display_bundle_from_snapshot(
        snapshot,
        cycle_offset=get_s2_cycle_offset(),
        segment_index=get_s2_segment_index(),
        now=live_now(),
        span=get_s2_span(),
    )
    if bundle is None:
        st.session_state.pop(SESSION_LIVE_DISPLAY_BUNDLE, None)
        return False
    st.session_state[SESSION_LIVE_DISPLAY_BUNDLE] = bundle
    return True


def _refresh_snapshot_bundle(snapshot: dict | None, cache_key: str) -> None:
    if snapshot is None:
        st.session_state.pop(SESSION_LIVE_DISPLAY_BUNDLE, None)
        st.session_state.pop(SESSION_LIVE_NO_PLAN, None)
        return
    if st.session_state.get(SESSION_SNAPSHOT_CACHE_KEY) == cache_key:
        return
    if _store_bundle_from_snapshot(snapshot):
        st.session_state[SESSION_SNAPSHOT_CACHE_KEY] = cache_key


def _render_main_down_notice(snapshot: dict | None, *, persisted_fresh: bool) -> None:
    completed = snapshot_completed_at(snapshot)
    if not completed:
        return
    label = completed[:16].replace("T", " ")
    if persisted_fresh:
        st.info(
            f"main.py nicht aktiv — Anzeige basiert auf letztem Lauf um **{label}**."
        )
    else:
        st.warning(
            f"Daten veraltet (>1 h) — main.py seit **{label}** nicht aktiv."
        )


def _render_pv_source_notice(main_state: dict | None) -> None:
    """Warn when the last main.py cycle planned a PV system with the substitute source."""
    from house_config.pv_forecast_source import (
        PV_FORECAST_SOURCE_LABELS,
        PV_SOURCE_FORECAST_SOLAR,
        substitute_source,
    )

    state = main_state or {}
    sources = state.get("pv_forecast_sources") or {}
    # Runs before plant.pv_forecast_source existed carry no primary: they planned with
    # forecast.solar first, the only order there was.
    primary = state.get("pv_forecast_primary") or PV_SOURCE_FORECAST_SOLAR
    substitute = substitute_source(primary)
    substituted = sorted(sid for sid, src in sources.items() if src == substitute)
    if not substituted:
        return
    primary_label = PV_FORECAST_SOURCE_LABELS[primary]
    st.warning(
        f"PV-Prognose ohne {primary_label}: Für **"
        + ", ".join(substituted)
        + f"** hat main.py mit {PV_FORECAST_SOURCE_LABELS[substitute]} geplant "
        f"({primary_label} lieferte keine Daten)."
    )


def _uses_quarter_hour_prices() -> bool:
    """Import or export tariff of the live scenario is settled per quarter-hour exchange price."""
    settings = config.get_resolved_runtime_settings() or {}
    specs = (settings.get("_import_tariff_spec"), settings.get("_export_tariff_spec"))
    return any(
        spec and spec.get("type") == "spot_hourly" and spec.get("settlement_mtu") != "60min"
        for spec in specs
    )


def _render_market_price_notice() -> None:
    """Warn when the exchange prices are missing or only hourly (source outage)."""
    from runtime_store import market_price_status as mps

    status = mps.load_status()
    problem = mps.current_problem(status, live_now())
    if problem == mps.PROBLEM_UNAVAILABLE:
        st.error(
            "**Keine Börsenstrompreise:** ENTSO-E, Energy-Charts und aWATTar liefern keine Preise. "
            "Earnie kann gerade nicht neu planen."
        )
    elif problem == mps.PROBLEM_MISSING:
        since = datetime.fromisoformat(status["missing_from"])
        st.warning(
            f"**Börsenstrompreise unvollständig:** Ab {since:%d.%m. %H:%M} Uhr fehlen die Preise. "
            "Earnie plant dort mit geschätzten Preisen und fragt weiter nach."
        )
    elif problem == mps.PROBLEM_HOURLY and _uses_quarter_hour_prices():
        until = datetime.fromisoformat(status["hourly_last"]) + timedelta(minutes=15)
        st.warning(
            f"**Nur Stundenpreise bis {until:%d.%m. %H:%M} Uhr:** ENTSO-E und Energy-Charts liefern "
            "nicht alle Viertelstundenpreise. Earnie rechnet ersatzweise mit den Stundenpreisen von "
            "aWATTar und fragt weiter nach."
        )


_ECHO_LIMIT_LABELS = {
    "charge": "max. Ladeleistung (`get_ess_max_charge_power`)",
    "discharge": "max. Entladeleistung (`get_ess_max_discharge_power`)",
}


def _render_ess_limit_echo_notice(main_state: dict | None) -> None:
    """Warn when the battery's live limit is Earnie's own setpoint read back."""
    found = (main_state or {}).get("ess_limit_echo") or []
    if not found:
        return
    st.warning(
        "**Batteriegrenze wird zurückgelesen:** Der Lesewert "
        + " und ".join(_ECHO_LIMIT_LABELS[direction] for direction in found)
        + " folgt dem Wert, den Earnie selbst schreibt. Earnie plant dann mit seinem eigenen "
        "Sollwert als Gerätegrenze. Bitte die feste Grenze des Geräts verbinden oder "
        "„Grenzwerte im Live-Betrieb vom Wechselrichter / Speicher übernehmen“ abschalten."
    )


def _render_opt_in_simulation_prompt() -> None:
    st.caption(
        "Ohne aktuellen main.py-Lauf kann eine **einmalige** UI-Simulation "
        "gestartet werden (forecast.solar, keine EHAL-Setpoints)."
    )
    if st.button("Einmalige Simulation starten", key="live_opt_in_simulation_btn"):
        st.session_state[SESSION_OPT_IN_SIMULATION] = True
        st.rerun()


SAVINGS_SECTION_TITLE = "Earnie-Effekt"


def render_optimization_savings_and_chart(current_soc: float) -> None:
    """Cockpit-Charts aus main.py-Persistenz (opt-in UI-Simulation bei Ausfall).

    The savings section (ledger tile + Chart 2) is followed by the capacity-charge block,
    which belongs to the cost view.
    """
    from ui.capacity_charge_panel import render_capacity_charge_panel

    from ui.cons_data_refresh import render_baseload_floor_notice, render_stale_baseline_notice

    reload_runtime_config()
    render_stale_baseline_notice()
    render_baseload_floor_notice()
    _live_optimization_prepare_fragment(current_soc)
    _live_optimization_chart1_fragment(current_soc)
    render_s2_nav_buttons(now=live_now())
    render_live_power_flow()
    st.subheader(SAVINGS_SECTION_TITLE)
    _live_optimization_chart2_fragment()
    render_capacity_charge_panel()


def _opt_in_cache_key(current_slot: str, main_state: dict | None) -> str:
    completed = (main_state or {}).get("completed_at", "")
    return f"opt_in|{current_slot}|{completed}|{simulation_settings_fingerprint()}"


def _opt_in_cache_valid(cache_key: str) -> bool:
    return (
        st.session_state.get("live_opt_in_cache_key") == cache_key
        and st.session_state.get("live_optimization_df") is not None
        and st.session_state.get("live_savings_info") is not None
        and not st.session_state["live_optimization_df"].empty
    )


def _store_opt_in_display_bundle(
    savings_info: dict,
    optimized_df: pd.DataFrame,
    baseline_df: pd.DataFrame,
    matched_baseline_df: pd.DataFrame | None,
    matrix: list,
    planning_window,
) -> None:
    chart_context = build_live_chart_context(
        get_s2_cycle_offset(),
        get_s2_segment_index(),
        now=live_now(),
        planning_window=planning_window,
        sim_rows=optimized_df.to_dict("records"),
        span=get_s2_span(),
    )
    st.session_state[SESSION_LIVE_DISPLAY_BUNDLE] = build_optimization_display_bundle(
        savings_info,
        optimized_df,
        baseline_df,
        matched_baseline_df,
        chart_context=chart_context,
        optimization_matrix=matrix,
        show_soc_plausibility=True,
    )


def _restore_cached_opt_in_bundle() -> None:
    cached_savings = st.session_state["live_savings_info"]
    cached_df = st.session_state["live_optimization_df"]
    _store_opt_in_display_bundle(
        cached_savings,
        cached_df,
        pd.DataFrame(cached_savings.get("baseline_rows", [])),
        pd.DataFrame(cached_savings.get("matched_baseline_rows", [])),
        st.session_state.get("live_optimization_matrix", []),
        st.session_state.get("live_planning_window"),
    )


def _opt_in_planning_inputs() -> tuple[object, list] | None:
    """Planungsfenster + Matrix; None ohne Börsenpreise, PV-Prognose oder Verbrauchsprofile."""
    planning_window = profile_manager.compute_live_planning_window()
    market_data = fetch_live_day_ahead_prices(planning_end=planning_window.end)
    if not market_data:
        st.error(
            "🚨 Fehler: Börsenstrompreise (ENTSO-E / Energy-Charts / aWATTar) "
            "konnten nicht geladen werden. Abbruch der Simulation."
        )
        st.session_state.pop(SESSION_LIVE_DISPLAY_BUNDLE, None)
        return None
    from data.pv_forecast import PvForecastUnavailableError

    try:
        matrix = profile_manager.build_live_planning_matrix(market_data, planning_window)
    except (PvForecastUnavailableError, profile_manager.ConsumptionProfileUnavailableError) as exc:
        st.error(f"🚨 Planung nicht möglich: {exc}")
        st.session_state.pop(SESSION_LIVE_DISPLAY_BUNDLE, None)
        return None
    return planning_window, matrix


def _opt_in_consumption_snapshot(main_state: dict | None):
    """Frischen Snapshot des Haupt-Laufs weiterverwenden, sonst live lesen."""
    if main_state and main_state.get("consumption_snapshot"):
        age = run_state.age_seconds(main_state)
        if age is not None and age <= optimization_schedule.QUARTER_HOUR_SECONDS * 1.5:
            return main_state["consumption_snapshot"]
    return live_consumption.fetch_live_consumption_snapshot(main_state)


def _opt_in_initial_soc(main_state: dict | None, current_soc: float) -> float:
    """SOC of the last main run; the live SOC when the run stored none (missing or null)."""
    stored = (main_state or {}).get("soc_percent")
    return float(stored) if stored is not None else float(current_soc)


def _store_opt_in_session_state(
    cache_key: str,
    *,
    optimized_df: pd.DataFrame,
    savings_info: dict,
    matrix: list,
    planning_window,
) -> None:
    st.session_state["live_opt_in_cache_key"] = cache_key
    st.session_state["live_optimization_df"] = optimized_df
    st.session_state["live_savings_info"] = savings_info
    st.session_state["live_optimization_matrix"] = matrix
    st.session_state["live_planning_window"] = planning_window
    st.session_state.pop(SESSION_OPT_IN_SIMULATION, None)


def _run_opt_in_live_simulation(
    current_soc: float,
    main_state: dict | None,
    current_slot: str,
) -> None:
    """Einmalige UI-Simulation — nur nach expliziter Nutzerbestätigung.

    Only for this session: the live snapshot stays the daemon's, else every page would show the
    result as a plan of the running service.
    """
    cache_key = _opt_in_cache_key(current_slot, main_state)
    if _opt_in_cache_valid(cache_key):
        _restore_cached_opt_in_bundle()
        return

    inputs = _opt_in_planning_inputs()
    if inputs is None:
        return
    planning_window, matrix = inputs

    from data.planning_window import sunrise_anchor_slot_index

    sunrise_soc_min_index = sunrise_anchor_slot_index(planning_window)

    snapshot = _opt_in_consumption_snapshot(main_state)
    if snapshot and live_consumption.reject_live_matrix_snapshot_reason(snapshot) is None:
        matrix = live_consumption.apply_live_snapshot_to_matrix(
            matrix,
            snapshot,
            hour_index=0,
            baseload_kw=live_consumption.steady_baseload_kw(
                snapshot,
                power_interval_sampler.recent_samples(
                    live_consumption.STEADY_BASELOAD_WINDOW_SEC
                ),
            ),
        )

    sim_soc = _opt_in_initial_soc(main_state, current_soc)
    targets = consumer_targets.resolve_consumer_daily_targets(matrix=matrix)
    savings_info = optimizer.calculate_optimization_savings(
        matrix,
        sim_soc,
        consumer_daily_targets_kwh=targets,
        sunrise_soc_min_index=sunrise_soc_min_index,
        baseline_initial_soc=savings_ledger_store.current_shadow_soc(),
    )

    optimized_df = pd.DataFrame(savings_info["optimized_rows"])
    baseline_df = pd.DataFrame(savings_info["baseline_rows"])
    matched_baseline_df = pd.DataFrame(savings_info.get("matched_baseline_rows", []))
    if main_state:
        rows = optimizer.overlay_main_run_on_rows(optimized_df.to_dict("records"), main_state)
        optimized_df = pd.DataFrame(rows)

    _store_opt_in_session_state(
        cache_key,
        optimized_df=optimized_df,
        savings_info=savings_info,
        matrix=matrix,
        planning_window=planning_window,
    )

    _store_opt_in_display_bundle(
        savings_info,
        optimized_df,
        baseline_df,
        matched_baseline_df,
        matrix,
        planning_window,
    )


@st.fragment(run_every=CHARTS_FRAGMENT_RUN_EVERY)
def _live_optimization_prepare_fragment(current_soc: float) -> None:
    """Cockpit-Daten aus Persistenz laden (ohne Standard-Live-MILP)."""
    reload_runtime_config()
    current_slot = optimization_schedule.quarter_hour_slot_key()
    main_state = run_state.load_run_state()
    _render_market_price_notice()
    _render_pv_source_notice(main_state)
    _render_ess_limit_echo_notice(main_state)
    snapshot = load_live_display_snapshot()
    persisted_at = snapshot_completed_at(snapshot)
    poll_sec = main_sync_poll_interval_sec()
    _ready, reason, retry_sec, sync_wait_sec, persisted_fresh = (
        optimization_schedule.live_simulation_readiness(
            (main_state or {}).get("completed_at"),
            poll_sec=poll_sec,
            persisted_completed_at=persisted_at,
            daemon_alive=main_daemon.status().state == "running",
        )
    )
    cache_key = _snapshot_cache_key(
        current_slot,
        snapshot,
        get_s2_cycle_offset(),
        get_s2_segment_index(),
        get_s2_span(),
    )

    if reason == "wait_main":
        _render_main_py_sync_notice(
            retry_sec,
            sync_wait_sec,
            reason,
            key="main_py_sync_pending",
            prominent=True,
        )
        _refresh_snapshot_bundle(snapshot, cache_key)
        return

    if reason == "main_synced":
        if snapshot is None:
            # Drops the bundle and a stale "kein Plan" of an earlier snapshot.
            _refresh_snapshot_bundle(None, cache_key)
            st.caption("Warte auf ersten main.py-Durchlauf für diesen Slot …")
            return
        _refresh_snapshot_bundle(snapshot, cache_key)
        return

    # main_down
    if persisted_fresh and snapshot:
        _render_main_down_notice(snapshot, persisted_fresh=True)
        _refresh_snapshot_bundle(snapshot, cache_key)
        return

    _render_main_down_notice(snapshot, persisted_fresh=False)
    if st.session_state.get(SESSION_OPT_IN_SIMULATION):
        _run_opt_in_live_simulation(current_soc, main_state, current_slot)
        return
    # The opt-in flag is popped after the run; keep showing its result on later
    # fragment ticks for the same slot instead of dropping the charts again.
    if _opt_in_cache_valid(_opt_in_cache_key(current_slot, main_state)):
        _restore_cached_opt_in_bundle()
        st.caption(
            "Angezeigt: einmalige UI-Simulation für diesen Viertelstunden-Slot "
            "(kein main.py-Lauf)."
        )
        return

    if snapshot:
        _refresh_snapshot_bundle(snapshot, cache_key)
    else:
        # Drops the bundle and a stale "kein Plan" of an earlier snapshot.
        _refresh_snapshot_bundle(None, cache_key)
        st.warning("Warte auf ersten main.py-Durchlauf.")
    _render_opt_in_simulation_prompt()


@st.fragment(run_every=CHARTS_FRAGMENT_RUN_EVERY)
def _live_optimization_chart1_fragment(current_soc: float) -> None:
    bundle = st.session_state.get(SESSION_LIVE_DISPLAY_BUNDLE)
    no_plan = st.session_state.get(SESSION_LIVE_NO_PLAN)
    if bundle is None and no_plan:
        st.info(_no_plan_notice(str(no_plan)))
    if bundle is not None:
        render_optimization_chart1(bundle)
        remember_live_soc(current_soc)


@st.fragment(run_every=CHARTS_FRAGMENT_RUN_EVERY)
def _live_optimization_chart2_fragment() -> None:
    bundle = st.session_state.get(SESSION_LIVE_DISPLAY_BUNDLE)
    # The running day's figures are the ones Chart 2 draws below.
    render_ledger_kpi(
        live_now(), bundle.savings_view.get("ledger_savings") if bundle is not None else None
    )
    if bundle is not None:
        render_optimization_chart2(bundle)


def render_savings_chart(*, chart_key: str) -> None:
    """Savings tile and Chart 2 for the Cockpit: the current window of the last daemon run.

    Independent of the Monitor's session state: that may show an earlier window.
    """
    now = live_now()
    snapshot = load_live_display_snapshot()
    bundle = None
    if snapshot is not None and not snapshot_no_plan(snapshot):
        bundle = build_optimization_display_bundle_from_snapshot(
            snapshot, cycle_offset=0, segment_index=0, now=now, span=get_s2_span()
        )
    render_ledger_kpi(now, bundle.savings_view.get("ledger_savings") if bundle is not None else None)
    if bundle is None:
        st.caption("Ohne aktuellen Plan gibt es hier keinen Chart.")
        return
    render_optimization_chart2(bundle, chart_key=chart_key)
