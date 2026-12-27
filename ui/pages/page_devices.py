"""Manuelle Geräte: Empfehlungsmodus (günstigste Startzeit im Empfehlungshorizont), rein beratend."""
from __future__ import annotations

from datetime import timedelta

import config
from config import reinit_config
from optimizer import schedule as optimization_schedule
from optimizer.appliance_recommendation import (
    STAR_MAX,
    DEFAULT_HORIZON_H,
    ApplianceRecommendation,
    StarThresholdSettings,
    drop_ended_slots,
    recommend_start_times,
)
from runtime_store import appliance_schedules
from runtime_store.live_display_loader import (
    is_persisted_display_fresh,
    load_live_display_snapshot,
    planning_matrix_from_snapshot,
    snapshot_age_seconds,
    snapshot_completed_at,
)
from runtime_store.planning_clock import planning_now
from ui.chart_colors import COLOR_COST_SAVINGS, COLOR_COST_SAVINGS_NEGATIVE
from ui.frontend import st
from ui.help_hint import render_page_title_with_help
from ui.number_format import format_decimal, format_euro, format_general
from ui.runtime_config import invalidate_live_optimization_cache

DEVICES_HELP = (
    "Manuelle Geräte: je Gerät entweder **Start-Empfehlung** (Sterne im "
    "Empfehlungshorizont) oder **Energiereserve** (Powerstation, 2.7.g) — "
    "Wahl im Hauskonfigurator. Empfehlung: günstigste Startstunde nach "
    "Opportunitätskosten (PV-Überschuss / Bezugspreis). Reserve: Status und "
    "manueller Trigger, wenn kein Leistungsmerker vorhanden."
)
_DEFAULT_RUNTIME_H = 2.0
_DELTA_COLUMN = "Delta"
_DELTA_EPS = 0.005
PAGE_TITLE = "🔌 Manuelle Geräte"
# Texts of this page and of the web page (``ui/web/devices.py``).
NO_DEVICES = (
    "Keine manuellen Geräte konfiguriert — type:generic mit "
    "earnie_role: manual im Hausprofil oder Legacy-Block "
    "'appliances' in config.json (siehe config.example.json)."
)
INTRO = (
    "Unterstützung je Gerät im Hauskonfigurator · "
    "Nennleistung/Laufzeit dort pflegen · "
    "Häkchen bei Start-Empfehlung = Optimierungsplan."
)
NO_POWER = "Keine gültige Leistung im Hausprofil — Empfehlung nicht möglich."
PLAN_HINT = (
    "Häkchen vor der Startzeit = sofort in die nächste Optimierung; "
    "entfernen löscht den Plan."
)
STAR_HELP = (
    "5 Sterne wenn kein Slot des Laufs mehr als die absolute Marge "
    "(fiktiver ct/kWh-Preis) über dem günstigsten Horizont-Preis liegt; "
    "sonst prozentuale Mehrkosten."
)
# key, label, minimum, step
STAR_FIELDS = (
    ("abs_margin_cent", "Absolute Marge (Cent/kWh)", 0.0, 0.01),
    ("pct_stars_4", "Bis 4 Sterne (%) Mehrkosten", 0.1, 0.5),
    ("pct_stars_1", "Ab 1 Stern (%) Mehrkosten", 0.1, 0.5),
)
STARS_SAVED = "Sterne-Schwellen gespeichert."
NO_POWERSTATION = (
    "Keine Powerstation verknüpft — im Hauskonfigurator "
    "`powerstation_id` setzen."
)
TRIGGER_ON, TRIGGER_OFF = "Gerät läuft jetzt (Trigger)", "Trigger zurücksetzen"
TRIGGER_OFF_HELP = "Löscht den Vorrat und startet das Nachladen neu (manueller Reset)."
TRIGGER_OFF_LOCKED_HELP = (
    "Nur möglich, solange die Reserve freigegeben ist (Status discharging). "
    "Eine volle oder ladende Reserve bleibt erhalten."
)
_RESERVE_REFILL = (
    "Nachladen preisoptimal vor dem nächsten Zeitraum, in dem sich die Reserve lohnt "
    "(Strom aus der Batterie billiger als aus dem Netz). Ohne solchen Zeitraum im "
    "Planungshorizont wird nicht nachgeladen."
)
_RESERVE_TRIGGERS = (
    "Trigger (ODER): digitales `consumer.<id>.sens_consumer_active` "
    "(Gerät läuft), Leistungs-Schwelle auf `sens_power_act`, "
    "physische PS-Ausgangsleistung, oder manuell unten."
)


def appliance_power_kw(appliance: dict) -> float:
    return float(appliance.get("default_power_kw") or 0.0)


def appliance_runtime_h(appliance: dict) -> float:
    return float(appliance.get("default_runtime_h") or _DEFAULT_RUNTIME_H)


def _appliance_loxone_power_name(appliance: dict) -> str:
    inputs = appliance.get("loxone_inputs")
    if isinstance(inputs, dict):
        name = str(inputs.get("power_name", "")).strip()
        if name:
            return name
    return str(appliance.get("loxone_power_name", "")).strip()


def delta_to_best_eur(cost_eur: float, best_cost_eur: float) -> float:
    return cost_eur - best_cost_eur


def delta_color(delta_eur: float) -> str | None:
    if delta_eur > _DELTA_EPS:
        return COLOR_COST_SAVINGS_NEGATIVE
    return COLOR_COST_SAVINGS if delta_eur < -_DELTA_EPS else None


def _delta_cell_color(delta_eur: float) -> str:
    return f"color: {delta_color(delta_eur) or 'inherit'}"


def split_by_mode(appliances: list[dict]) -> tuple[list[dict], list[dict]]:
    """Devices with a start recommendation, devices with an energy reserve."""
    from house_config.powerstation import MODE_ADVICE, MODE_RESERVE

    return (
        [a for a in appliances if str(a.get("mode") or MODE_ADVICE) == MODE_ADVICE],
        [a for a in appliances if str(a.get("mode") or "") == MODE_RESERVE],
    )


def render() -> None:
    render_page_title_with_help(
        PAGE_TITLE,
        DEVICES_HELP,
        key="devices_scope_help",
        page_docs_key="devices",
    )
    appliances = config.get_appliances()
    if not appliances:
        st.info(NO_DEVICES)
        return
    advice, reserve = split_by_mode(appliances)
    st.caption(INTRO)
    if advice:
        matrix = _load_planning_matrix()
        if matrix:
            _render_star_threshold_settings()
            st.subheader("Start-Empfehlung")
            for appliance in advice:
                _render_appliance(appliance, matrix)
                st.divider()
        elif not reserve:
            return
    if reserve:
        st.subheader("Energiereserve")
        for appliance in reserve:
            _render_reserve_appliance(appliance)
            st.divider()


def planning_data(snapshot: dict | None) -> tuple[list | None, str, str]:
    """Matrix of the last run, and what to say about it as kind (info/warning/caption) and text."""
    if snapshot is None:
        return None, "info", "Warte auf ersten main.py-Durchlauf — keine Planungsdaten verfügbar."
    completed = snapshot_completed_at(snapshot)
    matrix = planning_matrix_from_snapshot(snapshot)
    if not matrix:
        return None, "warning", "Persistierter Snapshot enthält keine Planungsmatrix."

    upcoming = drop_ended_slots(
        matrix,
        now=planning_now().astimezone(),
        timezone_name=config.get_planning_timezone(),
    )
    if not upcoming:
        return None, "warning", (
            "Der letzte Plan ist vollständig abgelaufen — keine Start-Empfehlung möglich, "
            "bis main.py wieder läuft."
        )
    age_sec = snapshot_age_seconds(completed)
    label = completed[:16].replace("T", " ") if completed else "unbekannt"
    if is_persisted_display_fresh(completed):
        age = f", vor {int(age_sec // 60)} min" if age_sec is not None else ""
        return upcoming, "caption", f"Planungsdaten vom letzten main.py-Lauf (**{label}**{age})."
    return upcoming, "warning", (
        f"Daten veraltet — main.py seit **{label}** nicht aktiv "
        f"(>{optimization_schedule.PERSISTED_DISPLAY_MAX_AGE_SECONDS // 3600} h). "
        "Empfehlungen basieren auf dem letzten bekannten Plan."
    )


def _load_planning_matrix() -> list | None:
    matrix, kind, text = planning_data(load_live_display_snapshot())
    getattr(st, kind)(text)
    return matrix


def _star_threshold_settings() -> StarThresholdSettings:
    return star_thresholds(config.get_appliance_recommendation_settings())


def star_thresholds(raw: dict) -> StarThresholdSettings:
    return StarThresholdSettings(
        abs_margin_cent=float(raw["abs_margin_cent"]),
        pct_stars_4=float(raw["pct_stars_4"]),
        pct_stars_1=float(raw["pct_stars_1"]),
    )


def _render_star_threshold_settings() -> None:
    settings = config.get_appliance_recommendation_settings()
    with st.expander("Sterne-Schwellen", expanded=False):
        st.caption(STAR_HELP)
        with st.form(key="appliance_star_thresholds_form"):
            values = {
                key: st.number_input(
                    label,
                    key=f"devices_star_{key}",
                    min_value=minimum,
                    value=float(settings[key]),
                    step=step,
                    format="%.2f" if step < 0.1 else "%.1f",
                )
                for key, label, minimum, step in STAR_FIELDS
            }
            save = st.form_submit_button(
                "Schwellen in config.json speichern", key="devices_star_save"
            )
        if save:
            try:
                config.update_appliance_recommendation_settings(values)
                reinit_config()
                st.success(STARS_SAVED)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Speichern fehlgeschlagen: {exc}")


def appliance_captions(appliance: dict) -> list[str]:
    lines = [
        f"Nennleistung: **{format_decimal(appliance_power_kw(appliance))} kW** · "
        f"Laufzeit: **{format_decimal(appliance_runtime_h(appliance))} h** · "
        f"Empfehlungshorizont: **{_recommendation_horizon_h(appliance)} h** (Hausprofil)"
    ]
    merker = _appliance_loxone_power_name(appliance)
    if appliance.get("power_source") == "loxone" and merker:
        lines.append(
            f"Loxone-Merker: `{merker}` (für künftige Live-Adaption; "
            "Empfehlung nutzt Nennleistung aus dem Profil)"
        )
    return lines


def recommendation(
    appliance: dict, matrix: list, settings: StarThresholdSettings
) -> ApplianceRecommendation:
    """Start times of one device; ``ValueError`` says why there are none."""
    power_kw = appliance_power_kw(appliance)
    if power_kw <= 0:
        raise ValueError(NO_POWER)
    return recommend_start_times(
        matrix,
        power_kw,
        appliance_runtime_h(appliance),
        horizon_h=_recommendation_horizon_h(appliance),
        star_settings=settings,
    )


def _render_appliance(appliance: dict, matrix: list) -> None:
    st.markdown(f"#### {appliance['name']}")
    for line in appliance_captions(appliance):
        st.caption(line)
    try:
        rec = recommendation(appliance, matrix, _star_threshold_settings())
    except ValueError as exc:
        st.warning(str(exc))
        return
    _render_cheapest_caption(rec)
    _render_recommendation_table(
        appliance["id"], rec, appliance_power_kw(appliance), appliance_runtime_h(appliance)
    )
    if rec.skipped_start_slots:
        st.caption(skipped_text(rec))


def skipped_text(rec: ApplianceRecommendation) -> str:
    return (
        f"{rec.skipped_start_slots} spätere Startstunde(n) entfallen — "
        "Planungsdaten reichen nicht für die volle Laufzeit."
    )


def _render_reserve_trigger_buttons(appliance: dict, ps_id: str, released: bool) -> None:
    from runtime_store.powerstation_reserves import set_trigger

    col_a, col_b = st.columns(2)
    with col_a:
        if st.button(
            TRIGGER_ON,
            key=f"reserve_trigger_on_{appliance['id']}",
        ):
            set_trigger(ps_id, active=True)
            invalidate_live_optimization_cache()
            st.rerun()
    with col_b:
        if st.button(
            TRIGGER_OFF,
            key=f"reserve_trigger_off_{appliance['id']}",
            disabled=not released,
            help=TRIGGER_OFF_HELP if released else TRIGGER_OFF_LOCKED_HELP,
        ):
            set_trigger(ps_id, active=False)
            invalidate_live_optimization_cache()
            st.rerun()


def powerstation_of(appliance: dict) -> str:
    return str(appliance.get("powerstation_id") or "").strip()


def _reserve_entry(appliance: dict) -> tuple[dict, float]:
    from optimizer.powerstation_reserve import reserve_target_kwh
    from runtime_store.powerstation_reserves import (
        get_or_init_state,
        load_reserve_states,
    )

    target = reserve_target_kwh(
        default_power_kw=appliance_power_kw(appliance),
        default_runtime_h=appliance_runtime_h(appliance),
    )
    entry = get_or_init_state(load_reserve_states(), powerstation_of(appliance), target_kwh=target)
    return entry, target


def reserve_released(appliance: dict) -> bool:
    """True while the reserve may be reset."""
    from runtime_store.powerstation_reserves import STATE_DISCHARGING

    return str(_reserve_entry(appliance)[0].get("state") or "") == STATE_DISCHARGING


def reserve_lines(appliance: dict) -> list[str]:
    """State of the reserve and what triggers it; the device needs a powerstation."""
    entry, target = _reserve_entry(appliance)
    ps_id = powerstation_of(appliance)
    state = str(entry.get("state") or "empty")
    stored = float(entry.get("stored_kwh") or 0.0)
    merker = _appliance_loxone_power_name(appliance)
    return [
        f"Powerstation: `{ps_id}` · Ziel: **{format_decimal(target)} kWh** · "
        f"Vorrat: **{format_decimal(stored)} kWh** · Status: **{state}**",
        *([_RESERVE_REFILL] if state in ("empty", "charging") else []),
        _RESERVE_TRIGGERS,
        *([f"Leistungsmerker: `{merker}`."] if merker else []),
    ]


def _render_reserve_appliance(appliance: dict) -> None:
    st.markdown(f"#### {appliance['name']}")
    ps_id = powerstation_of(appliance)
    if not ps_id:
        st.error(NO_POWERSTATION)
        return
    for line in reserve_lines(appliance):
        st.caption(line)
    _render_reserve_trigger_buttons(appliance, ps_id, reserve_released(appliance))


def _recommendation_horizon_h(appliance: dict) -> int:
    horizon = appliance.get("recommendation_horizon_h")
    if horizon is not None:
        return max(1, int(horizon))
    return DEFAULT_HORIZON_H


def schedule_matches_option(schedule: dict, option_start) -> bool:
    from datetime import datetime

    from data.planning_window import align_to_planning_timezone

    start_raw = schedule.get("start_at")
    if not start_raw:
        return False
    scheduled = align_to_planning_timezone(
        datetime.fromisoformat(str(start_raw)), config.get_planning_timezone()
    )
    option = align_to_planning_timezone(option_start, config.get_planning_timezone())
    return scheduled == option


_PLAN_CHECKBOX_PREFIX = "appliance_plan_"
_REC_TABLE_COL_WIDTHS = [1, 1, 1, 1]
# Spaltenbreiten [rem]: Plan, Start, Güte, Delta
_REC_TABLE_COL_REM = (1.55, 5.0, 6.0, 5.0)


_REC_TABLE_LAYOUT_CSS = """[class*="st-key-appliance_rec_table_"] {
    width: fit-content !important;
    max-width: 100%;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stVerticalBlock"] {
    gap: 0.4rem !important;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stHorizontalBlock"] {
    width: fit-content !important;
    max-width: 100%;
    flex-wrap: nowrap !important;
    align-items: center !important;
    gap: 0.2rem !important;
    min-height: 0.8em;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stHorizontalBlock"]:first-child {
    padding-bottom: 1.3rem; 
    margin-bottom: 0.0rem;
    border-bottom: 1px solid rgba(49, 51, 63, 0.18);
}
[class*="st-key-appliance_rec_table_"] [data-testid="stColumn"] {
    flex: 0 0 auto !important;
    flex-grow: 0 !important;
    min-width: 0 !important;
    padding-left: 0 !important;
    padding-right: 0 !important;
}"""

_REC_TABLE_CELL_CSS = """[class*="st-key-appliance_rec_table_"] [data-testid="stMarkdown"] p {
    margin-top: 0;
    margin-bottom: 0;
    line-height: 0.8;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stCheckbox"] label {
    min-height: 0;
    padding: 0;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stCheckbox"] {
    padding: 0;
    margin: 0;
}
[class*="st-key-appliance_rec_table_"] [data-testid="stColumn"]:nth-child(1) [data-testid="stVerticalBlock"] {
    justify-content: center;
}
@media (max-width: 768px) {
    [class*="st-key-appliance_rec_table_"] [data-testid="stHorizontalBlock"] {
        overflow-x: auto;
    }
}
.stApp[data-theme="dark"] [class*="st-key-appliance_rec_table_"] [data-testid="stHorizontalBlock"]:first-child {
    border-bottom-color: rgba(250, 250, 250, 0.15);
}"""


def _rec_table_col_rules() -> str:
    return "\n".join(
        f"""[class*="st-key-appliance_rec_table_"] [data-testid="stColumn"]:nth-child({index}) {{
    width: {width_rem}rem !important;
    flex-basis: {width_rem}rem !important;
    max-width: {width_rem}rem;
}}"""
        for index, width_rem in enumerate(_REC_TABLE_COL_REM, start=1)
    )


def _recommendation_table_css() -> str:
    col_rules = _rec_table_col_rules()
    return f"""
<style>
{_REC_TABLE_LAYOUT_CSS}
{col_rules}
{_REC_TABLE_CELL_CSS}
</style>
"""


def _plan_checkbox_key(appliance_id: str, index: int) -> str:
    return f"{_PLAN_CHECKBOX_PREFIX}{appliance_id}_{index}"


def _sync_plan_checkbox_state(
    appliance_id: str,
    rec: ApplianceRecommendation,
    active: dict | None,
) -> None:
    for index, option in enumerate(rec.options):
        st.session_state[_plan_checkbox_key(appliance_id, index)] = bool(
            active and schedule_matches_option(active, option.start_datetime)
        )


def _on_plan_checkbox_change(
    appliance_id: str,
    index: int,
    rec: ApplianceRecommendation,
    power_kw: float,
    runtime_h: float,
) -> None:
    key = _plan_checkbox_key(appliance_id, index)
    try:
        if st.session_state.get(key):
            run_end = rec.options[index].start_datetime + timedelta(hours=runtime_h)
            if run_end.timestamp() <= planning_now().timestamp():
                st.session_state[key] = False
                st.warning("Diese Startzeit ist bereits vorbei. Bitte eine neue wählen.")
                return
            for other_index in range(len(rec.options)):
                if other_index != index:
                    st.session_state[_plan_checkbox_key(appliance_id, other_index)] = False
            appliance_schedules.save_schedule(
                appliance_id,
                start_at=rec.options[index].start_datetime,
                power_kw=power_kw,
                runtime_h=runtime_h,
            )
            invalidate_live_optimization_cache()
            return
        active = appliance_schedules.active_schedule_for(appliance_id)
        option = rec.options[index]
        if active and schedule_matches_option(active, option.start_datetime):
            appliance_schedules.remove_schedule(appliance_id)
            invalidate_live_optimization_cache()
    except OSError as exc:
        st.session_state[key] = not bool(st.session_state.get(key))
        st.error(f"Plan konnte nicht gespeichert werden: {exc}")


def _inject_recommendation_table_css() -> None:
    st.markdown(_recommendation_table_css(), unsafe_allow_html=True)


def plan_text(active: dict) -> str:
    return (
        f"Aktiver Optimierungsplan bis **{active['expires_at'][:16].replace('T', ' ')}** "
        f"({format_general(active['power_kw'])} kW × {format_general(active['runtime_h'])} h)."
    )


def _render_recommendation_table(
    appliance_id: str,
    rec: ApplianceRecommendation,
    power_kw: float,
    runtime_h: float,
) -> None:
    active = appliance_schedules.active_schedule_for(appliance_id)
    _sync_plan_checkbox_state(appliance_id, rec, active)
    if active:
        st.caption(plan_text(active))
    st.caption(PLAN_HINT)
    _inject_recommendation_table_css()
    best_cost = rec.cheapest.cost_eur
    with st.container(key=f"appliance_rec_table_{appliance_id}", width="content"):
        header = st.columns(
            _REC_TABLE_COL_WIDTHS, gap="xxsmall", vertical_alignment="center"
        )
        header[0].markdown("")
        header[1].markdown("**Startzeit**")
        header[2].markdown("**Ranking**")
        header[3].markdown(f"**{_DELTA_COLUMN}**")
        for index, option in enumerate(rec.options):
            delta = delta_to_best_eur(option.cost_eur, best_cost)
            row = st.columns(
                _REC_TABLE_COL_WIDTHS, gap="xxsmall", vertical_alignment="center"
            )
            row[0].checkbox(
                "Planen",
                label_visibility="collapsed",
                key=_plan_checkbox_key(appliance_id, index),
                on_change=_on_plan_checkbox_change,
                args=(appliance_id, index, rec, power_kw, runtime_h),
            )
            row[1].markdown(f"**{option.start_datetime:%H:%M}**")
            row[2].markdown(stars_text(option.stars))
            row[3].markdown(
                f'<span style="{_delta_cell_color(delta)}">{format_decimal(delta, signed=True)}</span>',
                unsafe_allow_html=True,
            )


def _render_cheapest_caption(rec: ApplianceRecommendation) -> None:
    best = rec.cheapest
    delta = delta_to_best_eur(rec.immediate.cost_eur, best.cost_eur)
    color = _delta_cell_color(delta)
    st.markdown(
        f"Günstigste Startzeit: **{best.start_datetime:%H:%M} Uhr** · "
        f"{format_euro(best.cost_eur)} · Delta (sofort): "
        f'<span style="{color}">{format_euro(delta, signed=True)}</span>',
        unsafe_allow_html=True,
    )


def stars_text(stars: int) -> str:
    return "★" * stars + "☆" * (STAR_MAX - stars)
