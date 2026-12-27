"""Laufzeit-Konfiguration und Session-Cache für die Streamlit-UI."""
from __future__ import annotations

import config
from ui.frontend import st


def reload_runtime_config() -> None:
    """config.json vor UI-Aktualisierung neu laden (Änderungen aus main.py / Editor)."""
    config.reload_config()


def simulation_settings_fingerprint() -> str:
    """Stabile Kennung aller Laufzeitparameter, die die 24h-Simulation beeinflussen."""
    runtime = config.get_runtime_settings()
    battery = config.get_battery_params()
    tokens = [f"{key}={runtime[key]!r}" for key in sorted(runtime)]
    tokens.extend(f"b.{key}={battery[key]!r}" for key in sorted(battery))
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        outputs = consumer.get("loxone_outputs") or {}
        sched = consumer.get("charging_schedule") or {}
        lox = sched.get("loxone") or {}
        tokens.append(
            "fc.{id}={enable}|{setpoint}|{pv_follow}|{min_kw}|{immediate}".format(
                id=consumer["id"],
                enable=outputs.get("enable_name", ""),
                setpoint=outputs.get("power_setpoint_name", ""),
                pv_follow=outputs.get("pv_follow_name", ""),
                min_kw=consumer.get("min_power_kw", ""),
                immediate=lox.get("charge_immediate_name", ""),
            )
        )
    return ";".join(tokens)


def invalidate_live_optimization_cache() -> None:
    """Erzwingt das Neuladen der Monitor-Anzeige (Snapshot oder opt-in Simulation)."""
    for key in (
        "live_optimization_cache_key",
        "live_opt_in_cache_key",
        "live_display_snapshot_cache_key",
        "live_optimization_df",
        "live_savings_info",
        "live_optimization_matrix",
        "live_planning_window",
        "live_display_bundle",
        "live_opt_in_simulation_confirmed",
    ):
        st.session_state.pop(key, None)


