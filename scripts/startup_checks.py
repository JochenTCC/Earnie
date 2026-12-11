"""Startup-Prüfungen nach Bootstrap (z. B. Loxone-Smoke-Test, Tarif-Plausibilität)."""
from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable

from house_config.components_store import load_components_document, normalize_components_document
from house_config.pv_power_plausibility import pv_power_warnings
from house_config.tariff_plausibility import (
    collect_tariff_plausibility_errors,
    format_tariff_plausibility_errors,
)
from integrations.loxone_connectivity import loxone_env_configured, verify_loxone_setup
from runtime_store.env_vars import read_env
from runtime_store.persist_paths import (
    resolve_backtesting_scenarios_json_path,
    resolve_components_json_path,
    resolve_grid_fees_json_path,
    resolve_house_profiles_json_path,
    resolve_tariffs_json_path,
    resolve_tariffs_schema_template_path,
)

logger = logging.getLogger(__name__)

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _env_flag(suffix: str, *, default: bool = False) -> bool:
    raw = read_env(suffix)
    if not raw:
        return default
    return raw.lower() in _TRUTHY


def prepare_loxone_push_inbox_for_startup(
    *,
    start_http_fn: Callable[[], None] | None = None,
    wait_for_link: bool | None = None,
) -> None:
    """Hydrate push inbox, optionally start VO HTTP, then wait for link.

    Call before ``run_loxone_verify_on_startup`` so last-known (≤5 min) and a
    fresh VO cycle can populate the inbox. ``wait_for_link`` defaults to True
    when ``EARNIE_PUSH_TOKEN`` (or legacy ``EARNIE_PILOT_PUSH_TOKEN``) is set.
    """
    from integrations.ehal_request_http import push_token
    from runtime_store.ehal_push_inbox import (
        hydrate_memory_from_disk,
        wait_for_push_link,
    )

    hydrate_memory_from_disk()
    if start_http_fn is not None:
        start_http_fn()
    if wait_for_link is None:
        wait_for_link = bool(push_token())
    if wait_for_link:
        wait_for_push_link()


def run_loxone_verify_on_startup() -> None:
    """
    Liest alle konfigurierten Loxone push/Live-IOs (ohne Merker-Roundtrip).

    Call after ``prepare_loxone_push_inbox_for_startup`` so the inbox is hydrated
    and (when tokenized) the push link has been waited for. Missing VO values are
    warnings; strict mode still aborts only on non-warning failures.

    EARNIE_SKIP_LOXONE_VERIFY=1 → überspringen
    EARNIE_VERIFY_LOXONE_ON_START=0 → überspringen
    EARNIE_STRICT_LOXONE_VERIFY=1 → bei Fehler mit Exit-Code 1 abbrechen
    """
    from runtime_store.shadow.mode import is_shadow_mode

    if is_shadow_mode():
        logger.info("Shadow Mode: Loxone-Verify beim Start übersprungen")
        return
    if _env_flag("SKIP_LOXONE_VERIFY"):
        logger.info(
            "Loxone-Startup-Prüfung übersprungen (EARNIE_SKIP_LOXONE_VERIFY)."
        )
        return
    if not _env_flag("VERIFY_LOXONE_ON_START", default=True):
        logger.info(
            "Loxone-Startup-Prüfung übersprungen "
            "(EARNIE_VERIFY_LOXONE_ON_START=0)."
        )
        return
    if not loxone_env_configured():
        logger.info(
            "Loxone-Startup-Prüfung übersprungen (LOXONE_* in .env nicht vollständig)."
        )
        return

    from integrations.loxone_connectivity import probe_current_loxone_credentials
    from runtime_store.loxone_auth_error import (
        clear_loxone_auth_error,
        persist_loxone_auth_error,
    )

    ok, detail = probe_current_loxone_credentials()
    if ok:
        # Credentials fixed in .env outside the UI: drop the stale banner.
        clear_loxone_auth_error()
    if not ok:
        if detail.startswith("Loxone auth failed"):
            code = 401 if "HTTP 401" in detail else 403
            persist_loxone_auth_error(
                message=detail,
                http_status=code,
                source="startup_checks",
            )
            logger.error(
                "Loxone-Startup-Prüfung: %s Marker-Prüfung übersprungen.",
                detail,
            )
            if _env_flag("STRICT_LOXONE_VERIFY"):
                raise SystemExit(1)
            return
        logger.warning(
            "Loxone-Startup-Prüfung: Miniserver nicht erreichbar (%s). "
            "Marker-Prüfung wird trotzdem versucht.",
            detail,
        )

    try:
        ok, results = verify_loxone_setup()
    except (FileNotFoundError, ValueError, KeyError) as exc:
        logger.error("Loxone-Startup-Prüfung: ungültige Konfiguration: %s", exc)
        if _env_flag("STRICT_LOXONE_VERIFY"):
            raise SystemExit(1) from exc
        return

    failed = 0
    for item in results:
        target = f" ({item.io_name})" if item.io_name else ""
        if item.passed:
            logger.info("[loxone-verify] OK %s%s: %s", item.label, target, item.detail)
        elif item.severity == "warning":
            logger.warning(
                "[loxone-verify] WARNUNG %s%s: %s", item.label, target, item.detail
            )
        else:
            failed += 1
            logger.error(
                "[loxone-verify] FEHLER %s%s: %s", item.label, target, item.detail
            )

    if ok:
        logger.info(
            "Loxone-Startup-Prüfung: alle %s Prüfungen erfolgreich.", len(results)
        )
        return

    message = (
        f"Loxone-Startup-Prüfung: {failed} von {len(results)} Prüfungen fehlgeschlagen."
    )
    if _env_flag("STRICT_LOXONE_VERIFY"):
        logger.error("%s Abbruch (EARNIE_STRICT_LOXONE_VERIFY).", message)
        raise SystemExit(1)
    logger.error("%s Optimierung startet trotzdem.", message)


def run_live_scenario_entity_check_on_startup() -> None:
    """Prüft, dass das Ist-Szenario Entitäts-IDs enthält (kein Bootstrap-Minimalstand)."""
    from house_config.scenario_resolution import find_scenario_settings, get_live_scenario_id
    from runtime_store.config_load import load_config_or_exit

    config = load_config_or_exit()
    raw = getattr(config, "_raw_config", None)
    if not isinstance(raw, dict):
        return
    scenario_id = get_live_scenario_id(raw)
    try:
        settings = find_scenario_settings(
            resolve_backtesting_scenarios_json_path(),
            scenario_id,
        )
    except ValueError as exc:
        logger.error(
            "Ist-Szenario-Startup-Prüfung: %s "
            "Bitte backtesting_scenarios.json mit dem Ist-Szenario deployen.",
            exc,
        )
        if _env_flag("STRICT_TARIFF_VALIDATE"):
            raise SystemExit(1) from exc
        return

    missing = []
    bat_ids = settings.get("battery_ids")
    has_bat = isinstance(bat_ids, list) and any(str(x or "").strip() for x in bat_ids)
    if not has_bat and str(settings.get("battery_id", "") or "").strip():
        has_bat = True  # legacy singular; bootstrap migrates to battery_ids[]
    if not has_bat:
        missing.append("battery_ids")
    pv_ids = settings.get("pv_system_ids")
    has_pv = isinstance(pv_ids, list) and any(str(x or "").strip() for x in pv_ids)
    if not has_pv:
        missing.append("pv_system_ids")
    for key in ("import_tariff_id", "export_tariff_id", "house_profile_id"):
        if not str(settings.get(key, "") or "").strip():
            missing.append(key)
    if not missing:
        logger.info(
            "Ist-Szenario-Startup-Prüfung: '%s' mit Entitäts-IDs vorhanden.",
            scenario_id,
        )
        run_live_topology_check_on_startup()
        return

    message = (
        f"Ist-Szenario '{scenario_id}' unvollständig (Bootstrap-Minimalstand?): "
        f"fehlende IDs: {', '.join(missing)}. "
        "Bitte backtesting_scenarios.json und Komponenten-Sidecars prüfen."
    )
    if _env_flag("STRICT_TARIFF_VALIDATE"):
        logger.error("%s Abbruch (EARNIE_STRICT_TARIFF_VALIDATE).", message)
        raise SystemExit(1)
    logger.error("%s Optimierung startet trotzdem.", message)


def run_live_topology_check_on_startup() -> None:
    """Refuse daemon start when Topology P1 live rules fail (always strict)."""
    from house_config.topology_live import validate_live_topology_from_config_dir

    try:
        validate_live_topology_from_config_dir()
    except ValueError as exc:
        logger.error("Live-Topology-Startup-Prüfung: %s Abbruch.", exc)
        raise SystemExit(1) from exc
    logger.info("Live-Topology-Startup-Prüfung: OK.")


def run_tariff_plausibility_on_startup() -> None:
    """
    Validiert tariffs.json und Szenario-Referenzen beim Worker-Start.

    EARNIE_SKIP_TARIFF_VALIDATE=1 → überspringen
    EARNIE_STRICT_TARIFF_VALIDATE=1 → bei Fehler mit Exit-Code 1 abbrechen
    """
    if _env_flag("SKIP_TARIFF_VALIDATE"):
        logger.info(
            "Tarif-Startup-Prüfung übersprungen (EARNIE_SKIP_TARIFF_VALIDATE)."
        )
        return

    errors = collect_tariff_plausibility_errors(
        tariffs_path=resolve_tariffs_json_path(),
        scenarios_path=resolve_backtesting_scenarios_json_path(),
        schema_path=resolve_tariffs_schema_template_path(),
        with_tared=True,
        grid_fees_path=resolve_grid_fees_json_path(),
        house_profiles_path=resolve_house_profiles_json_path(),
    )
    if not errors:
        logger.info("Tarif-Startup-Prüfung: tariffs.json plausibel.")
        return

    message = format_tariff_plausibility_errors(errors)
    if _env_flag("STRICT_TARIFF_VALIDATE"):
        logger.error(
            "%s Abbruch (EARNIE_STRICT_TARIFF_VALIDATE).", message
        )
        raise SystemExit(1)
    logger.error("%s Optimierung startet trotzdem.", message)


def run_pv_power_plausibility_on_startup() -> None:
    """Log a warning per implausible PV power in components.json (likely Wp entered as kWp).

    Warning only (decided 2026-12-11): the values stay as entered and the optimization starts.
    """
    # The stored document says ``kwp``; the check reads the normalized ``pv_kwp``.
    components = normalize_components_document(load_components_document(resolve_components_json_path()))
    for message in pv_power_warnings(components["pv_systems"], components["inverters"]):
        logger.warning("PV-Startup-Prüfung: %s", message)


def main() -> int:
    """CLI-Einstieg (gleiche Logik wie beim Worker-Start)."""
    import config as cfg
    import logger_config
    from runtime_store.persist_paths import log_file

    cfg.reinit_config()
    logger_config.setup_logging(log_file=log_file(), level=logging.INFO)
    run_tariff_plausibility_on_startup()
    run_pv_power_plausibility_on_startup()
    run_live_scenario_entity_check_on_startup()
    run_loxone_verify_on_startup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
