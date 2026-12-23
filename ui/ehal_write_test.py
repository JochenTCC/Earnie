"""EHAL-Com Schreibtest UI: multi-field table + one-shot batch write/roundtrip."""
from __future__ import annotations

from typing import Any

import streamlit as st

import config
from integrations.ehal_write_test import (
    ACTIVE_POWER_MAX_ABS_W,
    DEFAULT_ROUNDTRIP_WAIT_S,
    FORCE_ESS_ACTIVE_POWER,
    RoundtripStatus,
    WriteTestClampError,
    WriteTestSilentError,
    allowed_probe_fields,
    default_ev_nominal_a,
    looks_like_housesim,
    mapped_write_targets,
    probe_kind,
    probe_value_bounds,
    restore_safe_setpoints,
    roundtrip_batch,
    write_probes,
    writes_allowed,
)
from integrations.ehal_write_test_bounds import (
    FLEX_SET_ENABLE_KIND,
    LIMIT_FIELDS,
    SOFT_RANGE_KINDS,
    SOURCE_SELECT_FIELD,
    limit_power_bound_kw,
)
from integrations.ehal_write_test_soft_fields import (
    KIND_SET_SG_READY_STATE,
    KIND_SET_STORE_TARGET,
    SG_READY_PROBE_LABELS,
    TARGET_SOC_KIND,
    TARGET_SOC_NEUTRAL_PCT,
    not_sendable,
    soft_field_range,
)

_SESSION_PENDING = "ehal_write_test_pending"
_SESSION_RESULT = "ehal_write_test_result"
_SESSION_OPEN = "ehal_write_test_open"
_DEFAULT_FORCE_W = 100.0


def _keep_open() -> None:
    """Remember the user is working in the expander (widget callback, runs before the rerun).

    ``st.expander`` has no state of its own: an element that Streamlit remounts (the page
    above it changed between runs) would come back collapsed. The next run renders it with
    ``expanded=True`` instead (B2).
    """
    st.session_state[_SESSION_OPEN] = True


def _render_write_test_intro() -> None:
    st.caption(
        "Alle gemappten Schreib-Felder (Plant, Batterien entity-scoped, EV, Flex, Wärmepumpe). "
        "**Senden** je Zeile aktivieren, Werte setzen, dann schreiben. "
        "Optional Auto-Roundtrip: Loxone = Publish + Miniserver-Callback "
        "(kein Hub-HTTP-Echo). Ein geschriebener Wert gilt nur, bis der nächste Zyklus "
        "den Plan veröffentlicht (höchstens 15 Minuten)."
    )
    if looks_like_housesim():
        st.info(
            "HouseSim / Lab-Adapter erkannt — ideal zum Testen, "
            "bevor echte Anlagenwerte geschrieben werden."
        )


def _render_force_checkbox(*, disabled: bool) -> bool:
    return bool(
        st.checkbox(
            f"``set_ess_active_power`` schreiben freigeben (±{ACTIVE_POWER_MAX_ABS_W:g} W)",
            value=False,
            key="ehal_write_test_force",
            on_change=_keep_open,
            disabled=disabled,
            help=(
                "Zeilen sind immer sichtbar. Ohne Haken ist Senden für "
                "``set_ess_active_power`` (auch entity-scoped) gesperrt. "
                f"Default-Wert {_DEFAULT_FORCE_W:g} W, hart ±{ACTIVE_POWER_MAX_ABS_W:g} W."
            ),
        )
    )


def _render_wait_input(*, disabled: bool) -> float:
    return float(
        st.number_input(
            "Roundtrip-Wartezeit (s)",
            min_value=0.0,
            max_value=10.0,
            value=float(DEFAULT_ROUNDTRIP_WAIT_S),
            step=0.5,
            key="ehal_write_test_wait",
            on_change=_keep_open,
            disabled=disabled,
        )
    )


def _render_write_test_buttons(
    *,
    selected: dict[str, Any],
    force: bool,
    wait_s: float,
    silent: bool,
) -> None:
    col_manual, col_auto, col_restore = st.columns(3)
    with col_manual:
        if st.button(
            "Alle schreiben",
            key="ehal_write_test_manual_btn",
            on_click=_keep_open,
            disabled=silent or not selected,
            type="primary",
        ):
            _queue_action("manual", values=selected, force=force, wait_s=wait_s)
            st.rerun()
    with col_auto:
        if st.button(
            "Auto-Roundtrip",
            key="ehal_write_test_auto_btn",
            on_click=_keep_open,
            disabled=silent or not selected,
        ):
            _queue_action("roundtrip", values=selected, force=force, wait_s=wait_s)
            st.rerun()
    with col_restore:
        if st.button(
            "Sicher wiederherstellen",
            key="ehal_write_test_restore_btn",
            on_click=_keep_open,
            disabled=silent,
            help=(
                "ESS Automatik + EVCS 0 A (wie Startup-Safe-Push), Freigaben aus, "
                "Wärmepumpe neutral, Ziel-SoC 99 %."
            ),
        ):
            _queue_action("restore", values={}, force=False, wait_s=0.0)
            st.rerun()


def power_limit_unknown_notice() -> str:
    """Why every power value is rejected: the maximum comes from the live scenario."""
    return (
        "Keine Batterie-Maximalleistung bekannt: Die Obergrenze für Leistungs-Sollwerte "
        "kommt aus der Batterie des Ist-Szenarios, und dieses ist unvollständig "
        "(Batterie, Hausprofil und Tarife im **Szenarienkonfigurator** zuordnen). "
        "Bis dahin zeigt das Wertfeld „ungültig“ und Leistungswerte lassen sich nicht senden."
    )


def render_write_test_section() -> None:
    """Expander under Live-Schreiben: table of probes, one send / roundtrip."""
    with st.expander(
        "Schreibtest", expanded=bool(st.session_state.get(_SESSION_OPEN, False))
    ):
        _render_write_test_intro()

        silent = not writes_allowed()
        if silent:
            st.warning(
                "Silent-Modus aktiv — Schreibtest deaktiviert. "
                "Silent auf **Optimierer-Dienst** bzw. in der Statusleiste ausschalten."
            )

        force = _render_force_checkbox(disabled=silent)

        try:
            fields = allowed_probe_fields(force_ess_active=force)
            targets = mapped_write_targets()
        except (ValueError, OSError) as exc:
            st.error(f"Adapter/Mapping nicht verfügbar: {exc}")
            return

        if not fields:
            st.caption(
                "Keine gemappten Schreib-Felder. Bindings auf EHAL-Com setzen."
            )
            return

        max_power_kw = float(config.get_battery_params().get("max_power_kw") or 0.0)
        if max_power_kw <= 0.0:
            st.warning(power_limit_unknown_notice())
        selected = _render_probe_table(
            fields,
            targets=targets,
            max_power_kw=max_power_kw,
            ev_nominal_a=default_ev_nominal_a(),
            force_ess_active=force,
            disabled=silent,
        )

        wait_s = _render_wait_input(disabled=silent)
        _render_write_test_buttons(
            selected=selected,
            force=force,
            wait_s=wait_s,
            silent=silent,
        )

        pending = st.session_state.get(_SESSION_PENDING)
        if isinstance(pending, dict) and pending.get("action"):
            _confirm_write_test_dialog()

        _render_last_result()


def _render_probe_table(
    fields: list[str],
    *,
    targets: dict[str, str],
    max_power_kw: float,
    ev_nominal_a: float | None,
    force_ess_active: bool,
    disabled: bool,
) -> dict[str, Any]:
    """Render include+value rows; return selected field→value map."""
    hdr = st.columns([0.8, 2.4, 2.8, 2.0])
    hdr[0].markdown("**Senden**")
    hdr[1].markdown("**EHAL-Feld**")
    hdr[2].markdown("**Mapping**")
    hdr[3].markdown("**Wert**")

    selected: dict[str, Any] = {}
    for field in fields:
        kind = probe_kind(field)
        force_locked = kind == FORCE_ESS_ACTIVE_POWER and not force_ess_active
        row_disabled = disabled or force_locked or not_sendable(field, kind)
        cols = st.columns([0.8, 2.4, 2.8, 2.0])
        include = cols[0].checkbox(
            "Senden",
            value=False,
            key=f"ehal_write_test_incl_{field}",
            on_change=_keep_open,
            disabled=row_disabled,
            label_visibility="collapsed",
        )
        cols[1].markdown(f"`{field}`")
        unit_note = _unit_note(field, max_power_kw=max_power_kw, kind=kind)
        if unit_note:
            cols[1].caption(unit_note)
        mapping = targets.get(field) or "—"
        if force_locked:
            cols[2].caption(f"{mapping} · Force nötig")
        else:
            cols[2].caption(mapping)
        value = _render_row_value(
            field,
            max_power_kw=max_power_kw,
            ev_nominal_a=ev_nominal_a,
            force_ess_active=force_ess_active,
            disabled=row_disabled or not include,
            container=cols[3],
        )
        if include and not force_locked and value is not None:
            selected[field] = value
    return selected


def _render_row_value(
    field: str,
    *,
    max_power_kw: float,
    ev_nominal_a: float | None,
    force_ess_active: bool,
    disabled: bool,
    container: Any,
) -> Any:
    kind = probe_kind(field)
    lo, hi, unit = probe_value_bounds(
        field,
        max_power_kw=max_power_kw,
        ev_nominal_a=ev_nominal_a,
        force_ess_active=force_ess_active,
    )
    if kind == "set_ess_mode":
        labels = {0: "0 Automatik", 1: "1 Laden", 2: "2 Entladen"}
        return container.selectbox(
            "Wert",
            options=[0, 1, 2],
            format_func=lambda m: labels[m],
            key=f"ehal_write_test_val_{field}",
            on_change=_keep_open,
            disabled=disabled,
            label_visibility="collapsed",
        )
    if kind in (SOURCE_SELECT_FIELD, FLEX_SET_ENABLE_KIND):
        labels = (
            {0: "0 Netz", 1: "1 Batterie"}
            if kind == SOURCE_SELECT_FIELD
            else {0: "0 Aus", 1: "1 Ein"}
        )
        return container.selectbox(
            "Wert",
            options=[0, 1],
            format_func=lambda m: labels[int(m)],
            key=f"ehal_write_test_val_{field}",
            on_change=_keep_open,
            disabled=disabled,
            label_visibility="collapsed",
        )
    if kind == "set_evcs_mode":
        return container.selectbox(
            "Wert",
            options=["off", "pv", "now"],
            key=f"ehal_write_test_val_{field}",
            on_change=_keep_open,
            disabled=disabled,
            label_visibility="collapsed",
        )

    if kind == KIND_SET_SG_READY_STATE:
        return container.selectbox(
            "Wert",
            options=list(SG_READY_PROBE_LABELS),
            format_func=lambda state: SG_READY_PROBE_LABELS[int(state)],
            key=f"ehal_write_test_val_{field}",
            on_change=_keep_open,
            disabled=disabled,
            label_visibility="collapsed",
        )

    if lo is None or hi is None:
        container.caption(unit or "—")
        return None

    default = _default_probe_value(kind, hi=float(hi))
    step = 100.0 if unit == "W" and kind == FORCE_ESS_ACTIVE_POWER else (
        1.0 if unit in ("W", "%") else 0.5
    )
    return container.number_input(
        f"Wert ({unit})",
        min_value=float(lo),
        max_value=float(hi),
        value=float(default),
        step=float(step),
        key=f"ehal_write_test_val_{field}",
        on_change=_keep_open,
        disabled=disabled,
        label_visibility="collapsed",
    )


def _unit_note(field: str, *, max_power_kw: float, kind: str) -> str:
    """Unit of a numeric probe (the value input has no visible label) and, for power
    limits, which entity the upper bound comes from."""
    if kind in LIMIT_FIELDS:
        _bound_kw, source = limit_power_bound_kw(field, max_power_kw)
        return f"W · max aus {source}"
    if kind == FORCE_ESS_ACTIVE_POWER or kind == "set_grid_export_power_limit":
        return "W"
    if kind == "set_evcs_max_current":
        return "A"
    if kind in SOFT_RANGE_KINDS:
        bounds = soft_field_range(field, kind)
        if bounds is None:
            return ""
        low, high, unit, source = bounds
        note = f"{unit} · {low:g} bis {high:g}" + (f", max aus {source}" if source else "")
        return f"{note} · 0 = kein Ziel" if kind == KIND_SET_STORE_TARGET else note
    return ""


def _default_probe_value(kind: str, *, hi: float) -> float:
    if kind == FORCE_ESS_ACTIVE_POWER:
        return min(_DEFAULT_FORCE_W, ACTIVE_POWER_MAX_ABS_W, hi if hi > 0 else _DEFAULT_FORCE_W)
    if "limit" in kind and hi > 0:
        return min(hi, 1000.0) if hi >= 1000 else hi
    if kind == TARGET_SOC_KIND:
        return TARGET_SOC_NEUTRAL_PCT
    return 0.0


def _queue_action(
    action: str,
    *,
    values: dict[str, Any],
    force: bool,
    wait_s: float,
) -> None:
    st.session_state[_SESSION_PENDING] = {
        "action": action,
        "values": dict(values),
        "force": force,
        "wait_s": wait_s,
        "force_confirmed": False,
    }


def _render_restore_confirm() -> None:
    st.markdown(
        "Sichere Sollwerte schreiben (**ESS Automatik**, **EVCS 0 A**, **Freigaben aus**, "
        "**Wärmepumpe neutral**) "
        "auf das **live** Backend?"
    )
    col_yes, col_no = st.columns(2)
    with col_yes:
        if st.button("Ja, wiederherstellen", type="primary", key="ewt_restore_yes"):
            _run_restore()
            st.session_state.pop(_SESSION_PENDING, None)
            st.rerun()
    with col_no:
        if st.button("Abbrechen", key="ewt_restore_no"):
            st.session_state.pop(_SESSION_PENDING, None)
            st.rerun()


def _force_fields(values: dict[str, Any]) -> list[str]:
    return [f for f in values if probe_kind(f) == FORCE_ESS_ACTIVE_POWER]


def _render_force_confirm(pending: dict, values: dict[str, Any]) -> None:
    force_lines = ", ".join(
        f"`{f}={values[f]!r}`" for f in _force_fields(values)
    ) or FORCE_ESS_ACTIVE_POWER
    st.error(
        f"**Zweite Bestätigung:** {force_lines} "
        f"(max ±{ACTIVE_POWER_MAX_ABS_W:g} W) erzwingt Batterieleistung."
    )
    st.caption("Nur wenn Sie bewusst testen — danach wiederherstellen.")
    col_yes, col_no = st.columns(2)
    with col_yes:
        if st.button(
            "Ja, Force bestätigen",
            type="primary",
            key="ewt_force_yes",
        ):
            confirmed = dict(pending)
            confirmed["force_confirmed"] = True
            st.session_state[_SESSION_PENDING] = confirmed
            st.rerun()
    with col_no:
        if st.button("Abbrechen", key="ewt_force_no"):
            st.session_state.pop(_SESSION_PENDING, None)
            st.rerun()


def _render_execute_confirm(
    *,
    action: str,
    values: dict[str, Any],
    has_force: bool,
) -> None:
    verb = "Auto-Roundtrip" if action == "roundtrip" else "Alle schreiben"
    lines = ", ".join(f"`{k}={v!r}`" for k, v in values.items()) or "—"
    st.markdown(
        f"**{verb}:** {lines} — schreibt **live** auf das Smarthome-Backend "
        "(ein Setpoint-Dokument)."
    )
    if has_force:
        st.caption("Force ESS-Leistung ist in der Auswahl enthalten.")
    col_yes, col_no = st.columns(2)
    with col_yes:
        if st.button("Ja, ausführen", type="primary", key="ewt_run_yes"):
            _execute_pending()
            st.session_state.pop(_SESSION_PENDING, None)
            st.rerun()
    with col_no:
        if st.button("Abbrechen", key="ewt_run_no"):
            st.session_state.pop(_SESSION_PENDING, None)
            st.rerun()


def _discard_pending() -> None:
    """Dialog closed with X / Esc / click outside: drop the queued write.

    Without this the pending action survives and the dialog reopens with the old
    values (and an already given force confirmation) on the next rerun.
    """
    st.session_state.pop(_SESSION_PENDING, None)


@st.dialog("Schreibtest bestätigen", on_dismiss=_discard_pending)
def _confirm_write_test_dialog() -> None:
    pending = st.session_state.get(_SESSION_PENDING) or {}
    action = str(pending.get("action") or "")
    values = pending.get("values") if isinstance(pending.get("values"), dict) else {}

    if action == "restore":
        _render_restore_confirm()
        return

    has_force = bool(_force_fields(values))
    if has_force and not pending.get("force_confirmed"):
        _render_force_confirm(pending, values)
        return

    _render_execute_confirm(action=action, values=values, has_force=has_force)


def _run_manual_write(
    values: dict, *, force: bool, max_kw: float, ev_a: Any
) -> None:
    error, clamped = write_probes(
        values,
        force_ess_active=force,
        max_power_kw=max_kw,
        ev_nominal_a=ev_a,
    )
    if error is None:
        from integrations.ehal_write import published_fetched_at

        fetched = published_fetched_at()
        suffix = (
            f"; Miniserver fetched at {fetched}" if fetched else ""
        )
        st.session_state[_SESSION_RESULT] = {
            "kind": "manual_ok",
            "values": clamped,
            "message": (
                "Schreiben OK (published): "
                + ", ".join(f"{k}={v!r}" for k, v in clamped.items())
                + suffix
            ),
        }
    else:
        st.session_state[_SESSION_RESULT] = {
            "kind": "manual_err",
            "values": clamped,
            "message": str(error.get("message") or error),
        }


def _run_roundtrip(
    values: dict, *, force: bool, wait_s: float, max_kw: float, ev_a: Any
) -> None:
    result = roundtrip_batch(
        values,
        force_ess_active=force,
        wait_s=wait_s,
        restore=True,
        max_power_kw=max_kw,
        ev_nominal_a=ev_a,
    )
    st.session_state[_SESSION_RESULT] = {
        "kind": f"roundtrip_{result.status.value}",
        "values": result.written,
        "echoes": result.echoes,
        "message": result.message,
    }


def _execute_pending() -> None:
    pending = st.session_state.get(_SESSION_PENDING) or {}
    action = str(pending.get("action") or "")
    values = pending.get("values") if isinstance(pending.get("values"), dict) else {}
    force = bool(pending.get("force"))
    raw_wait = pending.get("wait_s")
    wait_s = float(DEFAULT_ROUNDTRIP_WAIT_S if raw_wait is None else raw_wait)
    max_kw = float(config.get_battery_params().get("max_power_kw") or 0.0)
    ev_a = default_ev_nominal_a()

    try:
        if action == "manual":
            _run_manual_write(values, force=force, max_kw=max_kw, ev_a=ev_a)
            return

        if action == "roundtrip":
            _run_roundtrip(values, force=force, wait_s=wait_s, max_kw=max_kw, ev_a=ev_a)
    except WriteTestSilentError as exc:
        st.session_state[_SESSION_RESULT] = {"kind": "silent", "message": str(exc)}
    except WriteTestClampError as exc:
        st.session_state[_SESSION_RESULT] = {"kind": "clamp", "message": str(exc)}
    except (ValueError, OSError, TypeError, RuntimeError) as exc:
        # RuntimeError: hub errors (HaHttpError, OpenemsHttpError, LoxoneAdapterError).
        st.session_state[_SESSION_RESULT] = {"kind": "error", "message": str(exc)}


def _run_restore() -> None:
    try:
        if not writes_allowed():
            raise WriteTestSilentError(
                "Silent-Modus aktiv — Wiederherstellen blockiert."
            )
        restore_safe_setpoints()
        st.session_state[_SESSION_RESULT] = {
            "kind": "restore_ok",
            "message": (
                "Sichere Sollwerte gesendet (ESS Automatik, EVCS 0 A, Freigaben aus, "
                "Wärmepumpe neutral)."
            ),
        }
    except WriteTestSilentError as exc:
        st.session_state[_SESSION_RESULT] = {"kind": "silent", "message": str(exc)}
    except (ValueError, OSError, TypeError, RuntimeError) as exc:
        # RuntimeError: hub errors (HaHttpError, OpenemsHttpError, LoxoneAdapterError).
        st.session_state[_SESSION_RESULT] = {"kind": "error", "message": str(exc)}


def _render_last_result() -> None:
    result = st.session_state.get(_SESSION_RESULT)
    if not isinstance(result, dict):
        return
    kind = str(result.get("kind") or "")
    message = str(result.get("message") or "")
    if kind in ("manual_ok", "restore_ok", f"roundtrip_{RoundtripStatus.PASS.value}"):
        st.success(message)
    elif kind == f"roundtrip_{RoundtripStatus.PARTIAL.value}":
        st.warning(message)
    else:
        st.error(message)
    echoes = result.get("echoes")
    if isinstance(echoes, dict) and echoes:
        st.caption(
            "Echo: "
            + ", ".join(f"{k}={v!r}" for k, v in echoes.items())
        )
