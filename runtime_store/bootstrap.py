"""
bootstrap.py – Legt fehlende persistente Dateien an (niemals überschreiben).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from typing import Callable

from runtime_store.file_metadata import (
    CONS_DATA_PENDING_SCHEMA,
    CONSUMER_STATE_SCHEMA,
    stamp_payload,
)
from runtime_store.persist_paths import (
    bundled_backtesting_scenarios_schema_file,
    bundled_components_schema_file,
    bundled_config_schema_file,
    bundled_deviation_rules_schema_file,
    bundled_house_profiles_schema_file,
    bundled_tariffs_schema_file,
    config_dir,
    config_path,
    cons_data_pending_file,
    consumer_state_file,
    consumption_profiles_file,
    default_cons_data_file,
    flexible_consumer_profiles_file,
    log_file,
    resolve_backtesting_scenarios_json_path,
    resolve_backtesting_scenarios_minimal_template_path,
    resolve_backtesting_scenarios_template_path,
    resolve_components_json_path,
    resolve_components_minimal_template_path,
    resolve_components_template_path,
    resolve_house_profiles_json_path,
    resolve_house_profiles_minimal_template_path,
    resolve_house_profiles_template_path,
    resolve_grid_fees_catalog_template_path,
    resolve_grid_fees_json_path,
    resolve_tariffs_catalog_template_path,
    resolve_tariffs_json_path,
    resolve_tariffs_minimal_template_path,
    resolve_tariffs_template_path,
    resolve_config_json_path,
    resolve_config_minimal_template_path,
    resolve_config_template_path,
    resolve_deviation_rules_json_path,
    resolve_deviation_rules_template_path,
    resolve_dotenv_path,
    resolve_dotenv_template_path,
    resolve_local_settings_json_path,
    resolve_local_settings_template_path,
    runtime_dir,
    total_consumption_profiles_file,
)

_LEGACY_DOTENV = ".env"

logger = logging.getLogger(__name__)

_CONS_DATA_HEADER = "timestamp;total_kw;baseload_kw;pv_kw;source\n"
_EMPTY_PROFILE_HEADER = "Month;Weekday;Hour;Consumption\n"


class BootstrapError(RuntimeError):
    pass


def _ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _is_missing_file(path: str) -> bool:
    if os.path.isdir(path):
        raise BootstrapError(
            f"Bootstrap abgebrochen: '{path}' ist ein Verzeichnis, erwartet wird eine Datei. "
            "Bitte den Ordner auf der NAS löschen und Container neu starten."
        )
    return not os.path.isfile(path)


def _create_file_if_missing(path: str, write_content: Callable[[], None]) -> bool:
    if not _is_missing_file(path):
        return False
    _ensure_parent_dir(path)
    write_content()
    logger.info("bootstrap: Datei angelegt: %s", path)
    return True


def _write_text(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def _write_json(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def _ensure_directory(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    logger.info("bootstrap: Verzeichnis bereit: %s", path)


# Live Earnie-track pack files (not the tariff track): stamp CURRENT only when newly created.
_EARNIE_TRACK_LIVE_BASENAMES = frozenset(
    {
        "config.json",
        "backtesting_scenarios.json",
        "components.json",
        "deviation_rules.json",
        "house_profiles.json",
    }
)


def _stamp_new_earnie_track_live_file(path: str) -> None:
    """Stamp earnie_data_model on a just-created live pack file (greenfield only)."""
    from pathlib import Path

    if Path(path).name not in _EARNIE_TRACK_LIVE_BASENAMES:
        return
    from settings.json_io import read_json_dict, write_json_dict

    doc = read_json_dict(path)
    if isinstance(doc, dict):
        write_json_dict(path, doc)


def _copy_template_if_missing(dest_path: str, source_path: str, label: str) -> bool:
    if not _is_missing_file(dest_path):
        return False
    if not os.path.isfile(source_path):
        logger.warning(
            "bootstrap: %s fehlt und Vorlage '%s' ist nicht verfügbar.",
            dest_path,
            source_path,
        )
        return False
    _ensure_parent_dir(dest_path)
    shutil.copyfile(source_path, dest_path)
    _stamp_new_earnie_track_live_file(dest_path)
    logger.info("bootstrap: %s aus %s angelegt.", dest_path, label)
    return True


def _read_schema_data_model_const(schema_doc: dict) -> int | None:
    props = schema_doc.get("properties")
    if not isinstance(props, dict):
        return None
    model = props.get("earnie_data_model")
    if not isinstance(model, dict):
        return None
    const = model.get("const")
    if const is None:
        return None
    try:
        return int(const)
    except (TypeError, ValueError):
        return None


def _copy_schema_if_missing_or_stale(
    dest_path: str,
    bundled_source_path: str,
    label: str,
) -> bool:
    """Create or upgrade site *.schema.json when bundled earnie_data_model const is newer."""
    if not os.path.isfile(bundled_source_path):
        if _is_missing_file(dest_path):
            logger.warning(
                "bootstrap: %s fehlt und Vorlage '%s' ist nicht verfügbar.",
                dest_path,
                bundled_source_path,
            )
        return False

    from settings.json_io import read_json_dict

    bundled = read_json_dict(bundled_source_path)
    bundled_const = _read_schema_data_model_const(bundled)

    if _is_missing_file(dest_path):
        _ensure_parent_dir(dest_path)
        shutil.copyfile(bundled_source_path, dest_path)
        logger.info("bootstrap: %s aus %s angelegt.", dest_path, label)
        return True

    if bundled_const is None:
        return False

    local = read_json_dict(dest_path)
    local_const = _read_schema_data_model_const(local)
    if local_const is not None and local_const >= bundled_const:
        return False

    shutil.copyfile(bundled_source_path, dest_path)
    logger.info(
        "bootstrap: %s aus %s aktualisiert (Schema earnie_data_model %s → %s).",
        dest_path,
        label,
        local_const,
        bundled_const,
    )
    return True


def _bootstrap_config_example() -> bool:
    dest = config_path("config.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_config_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_config_schema() -> bool:
    dest = config_path("config.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_config_schema_file(),
        "share/config/config.schema.json",
    )


def _bootstrap_config_json() -> bool:
    config_path = resolve_config_json_path()
    template_path = resolve_config_minimal_template_path()
    if not _is_missing_file(config_path):
        return False
    if not os.path.isfile(template_path):
        raise BootstrapError(
            f"Bootstrap abgebrochen: '{config_path}' fehlt und Vorlage '{template_path}' "
            "ist nicht vorhanden."
        )
    _ensure_parent_dir(config_path)
    shutil.copyfile(template_path, config_path)
    _stamp_new_earnie_track_live_file(config_path)
    logger.info(
        "bootstrap: %s aus %s erstellt – Hausdaten im Hauskonfigurator und in der Konfiguration anlegen.",
        config_path,
        template_path,
    )
    return True


def _bootstrap_backtesting_scenarios_example() -> bool:
    dest = config_path("backtesting_scenarios.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_backtesting_scenarios_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_backtesting_scenarios_schema() -> bool:
    dest = config_path("backtesting_scenarios.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_backtesting_scenarios_schema_file(),
        "share/config/backtesting_scenarios.schema.json",
    )


def _bootstrap_backtesting_scenarios_json() -> bool:
    scenarios_path = resolve_backtesting_scenarios_json_path()
    template_path = resolve_backtesting_scenarios_minimal_template_path()
    return _copy_template_if_missing(
        scenarios_path,
        template_path,
        "backtesting_scenarios.minimal.json",
    )


def _template_stamp_candidates() -> list[str]:
    """Shipped ``*.example.json`` / ``*.minimal.json`` only (not live pack files)."""
    paths: list[str] = []
    for basename in (
        "config.example.json",
        "config.minimal.json",
        "backtesting_scenarios.example.json",
        "backtesting_scenarios.minimal.json",
        "components.example.json",
        "components.minimal.json",
        "deviation_rules.example.json",
        "house_profiles.example.json",
        "house_profiles.minimal.json",
    ):
        paths.append(config_path(basename))
    return paths


def _stamp_template_jsons_to_current_data_model() -> list[str]:
    """
    Persist CURRENT_DATA_MODEL on shipped example/minimal templates only.

    Live pack files are never stamped here (ConfigMigration P2 — use the
    planner / wizard). Skipped when Shadow shares Prod config (read-only).
    """
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        return []

    from runtime_store.data_model import CURRENT_DATA_MODEL, read_data_model
    from settings.json_io import read_json_dict, write_json_dict

    modified: list[str] = []
    for path in _template_stamp_candidates():
        if not os.path.isfile(path):
            continue
        doc = read_json_dict(path)
        if not isinstance(doc, dict):
            continue
        version = read_data_model(doc)
        if version is not None and version >= CURRENT_DATA_MODEL:
            continue
        # write_json_dict stamps CURRENT_DATA_MODEL
        write_json_dict(path, doc)
        modified.append(path)
    if modified:
        logger.info(
            "bootstrap: stamped earnie_data_model=%s on templates %s",
            CURRENT_DATA_MODEL,
            ", ".join(modified),
        )
    return modified


def _bootstrap_tariffs_example() -> bool:
    dest = config_path("tariffs.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_tariffs_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_tariffs_schema() -> bool:
    dest = config_path("tariffs.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_tariffs_schema_file(),
        "share/config/tariffs.schema.json",
    )


def _bootstrap_tariffs_json() -> bool:
    """Seed site tariffs.json from public catalog, else example, else minimal."""
    dest = resolve_tariffs_json_path()
    catalog = resolve_tariffs_catalog_template_path()
    if os.path.isfile(catalog) and os.path.normpath(catalog) != os.path.normpath(dest):
        return _copy_template_if_missing(dest, catalog, "share/config/tariffs.json")
    example = resolve_tariffs_template_path()
    if os.path.isfile(example) and os.path.normpath(example) != os.path.normpath(dest):
        return _copy_template_if_missing(dest, example, "tariffs.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_tariffs_minimal_template_path(),
        "tariffs.minimal.json",
    )


def _bootstrap_grid_fees_json() -> bool:
    """Seed site grid_fees.json from public catalog (share/config)."""
    dest = resolve_grid_fees_json_path()
    catalog = resolve_grid_fees_catalog_template_path()
    if os.path.normpath(catalog) == os.path.normpath(dest):
        return False
    return _copy_template_if_missing(dest, catalog, "share/config/grid_fees.json")


def _bootstrap_house_profiles_example() -> bool:
    dest = config_path("house_profiles.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_house_profiles_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_house_profiles_schema() -> bool:
    dest = config_path("house_profiles.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_house_profiles_schema_file(),
        "share/config/house_profiles.schema.json",
    )


def _bootstrap_house_profiles_json() -> bool:
    return _copy_template_if_missing(
        resolve_house_profiles_json_path(),
        resolve_house_profiles_minimal_template_path(),
        "house_profiles.minimal.json",
    )


def _bootstrap_components_example() -> bool:
    dest = config_path("components.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_components_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_components_schema() -> bool:
    dest = config_path("components.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_components_schema_file(),
        "share/config/components.schema.json",
    )


def _bootstrap_components_json() -> bool:
    return _copy_template_if_missing(
        resolve_components_json_path(),
        resolve_components_minimal_template_path(),
        "components.minimal.json",
    )


def _bootstrap_deviation_rules_example() -> bool:
    dest = config_path("deviation_rules.example.json")
    return _copy_template_if_missing(
        dest,
        resolve_deviation_rules_template_path(),
        "Image-Vorlage",
    )


def _bootstrap_deviation_rules_schema() -> bool:
    dest = config_path("deviation_rules.schema.json")
    return _copy_schema_if_missing_or_stale(
        dest,
        bundled_deviation_rules_schema_file(),
        "share/config/deviation_rules.schema.json",
    )


def _bootstrap_deviation_rules_json() -> bool:
    rules_path = resolve_deviation_rules_json_path()
    template_path = resolve_deviation_rules_template_path()
    return _copy_template_if_missing(
        rules_path,
        template_path,
        "deviation_rules.example.json",
    )


def _bootstrap_local_settings_json() -> bool:
    settings_path = resolve_local_settings_json_path()
    template_path = resolve_local_settings_template_path()
    if not _is_missing_file(settings_path):
        return False
    if os.path.isfile(template_path):
        _ensure_parent_dir(settings_path)
        shutil.copyfile(template_path, settings_path)
        logger.info(
            "bootstrap: %s aus %s angelegt.",
            settings_path,
            template_path,
        )
        return True
    return _create_file_if_missing(
        settings_path,
        lambda: _write_json(settings_path, {"silent_mode": False}),
    )


def _bootstrap_cons_data_pending() -> bool:
    path = cons_data_pending_file()
    payload = stamp_payload(
        {"samples": [], "last_daily_flush": None},
        schema_version=CONS_DATA_PENDING_SCHEMA,
    )
    return _create_file_if_missing(path, lambda: _write_json(path, payload))


def _bootstrap_consumer_state() -> bool:
    from datetime import date

    state_path = consumer_state_file()
    today = date.today().isoformat()
    payload = stamp_payload(
        {"date": today, "delivered": {}},
        schema_version=CONSUMER_STATE_SCHEMA,
    )
    return _create_file_if_missing(
        state_path,
        lambda: _write_json(state_path, payload),
    )


def _bootstrap_cons_data_csv() -> bool:
    path = default_cons_data_file()
    return _create_file_if_missing(path, lambda: _write_text(path, _CONS_DATA_HEADER))


def _bootstrap_empty_csv(path: str) -> bool:
    return _create_file_if_missing(path, lambda: _write_text(path, _EMPTY_PROFILE_HEADER))


def _bootstrap_log_file() -> bool:
    path = log_file()
    return _create_file_if_missing(path, lambda: _write_text(path, ""))


def _warn_legacy_dotenv_directory() -> None:
    if os.path.isdir(_LEGACY_DOTENV):
        logger.error(
            "bootstrap: './.env' ist ein Verzeichnis (typisch nach fehlgeschlagenem "
            "Docker-Bind-Mount). Bitte auf dem Host löschen: rm -rf .env"
        )


def _bootstrap_dotenv() -> bool:
    _warn_legacy_dotenv_directory()
    canonical = resolve_dotenv_path()
    if not _is_missing_file(canonical):
        return False
    template_path = resolve_dotenv_template_path()
    return _copy_template_if_missing(
        canonical,
        template_path,
        ".env.example",
    )


def _config_pack_steps() -> tuple[tuple[Callable[[], bool], Callable[[], str]], ...]:
    """(bootstrap step, path of its artifact) in creation order, after config.json.

    Built per call: the steps are looked up at call time (tests patch them).
    """

    def example(name: str) -> Callable[[], str]:
        return lambda: config_path(name)

    return (
        (_bootstrap_backtesting_scenarios_example, example("backtesting_scenarios.example.json")),
        (_bootstrap_backtesting_scenarios_schema, example("backtesting_scenarios.schema.json")),
        (_bootstrap_backtesting_scenarios_json, resolve_backtesting_scenarios_json_path),
        (_bootstrap_tariffs_example, example("tariffs.example.json")),
        (_bootstrap_tariffs_schema, example("tariffs.schema.json")),
        (_bootstrap_tariffs_json, resolve_tariffs_json_path),
        (_bootstrap_grid_fees_json, resolve_grid_fees_json_path),
        (_bootstrap_house_profiles_example, example("house_profiles.example.json")),
        (_bootstrap_house_profiles_schema, example("house_profiles.schema.json")),
        (_bootstrap_house_profiles_json, resolve_house_profiles_json_path),
        (_bootstrap_components_example, example("components.example.json")),
        (_bootstrap_components_schema, example("components.schema.json")),
        (_bootstrap_components_json, resolve_components_json_path),
        (_bootstrap_deviation_rules_example, example("deviation_rules.example.json")),
        (_bootstrap_deviation_rules_schema, example("deviation_rules.schema.json")),
        (_bootstrap_deviation_rules_json, resolve_deviation_rules_json_path),
    )


def _bootstrap_config_pack_artifacts() -> tuple[list[str], bool]:
    """Config/scenarios/tariffs/grid_fees/house/components/deviation artifacts.

    Returns ``(created_paths, config_just_created)``.
    """
    created: list[str] = []
    if _bootstrap_config_example():
        created.append(config_path("config.example.json"))
    if _bootstrap_config_schema():
        created.append(config_path("config.schema.json"))
    config_just_created = _bootstrap_config_json()
    if config_just_created:
        created.append(resolve_config_json_path())
    for step, path_of in _config_pack_steps():
        if step():
            created.append(path_of())
    return created, config_just_created


def _bootstrap_runtime_data_artifacts(*, shadow: bool = False) -> list[str]:
    """Local settings, dotenv, cons_data, consumer state, profile CSVs, log."""
    created: list[str] = []
    if not shadow:
        for path in _stamp_template_jsons_to_current_data_model():
            created.append(path)
    if _bootstrap_local_settings_json():
        created.append(resolve_local_settings_json_path())
    if not shadow:
        from runtime_store.addon_dotenv_migrate import migrate_addon_dotenv

        migrate_addon_dotenv()
    if not shadow and _bootstrap_dotenv():
        created.append(resolve_dotenv_path())
    if _bootstrap_cons_data_csv():
        created.append(default_cons_data_file())
    if _bootstrap_cons_data_pending():
        created.append(cons_data_pending_file())
    if _bootstrap_consumer_state():
        created.append(consumer_state_file())
    for path_fn in (
        consumption_profiles_file,
        total_consumption_profiles_file,
        flexible_consumer_profiles_file,
    ):
        if _bootstrap_empty_csv(path_fn()):
            created.append(path_fn())
    if _bootstrap_log_file():
        created.append(log_file())
    return created


def _bootstrap_all_artifacts() -> list[str]:
    """Create missing runtime artifacts; return paths of newly created files."""
    from runtime_store.shadow.mode import is_shadow_config_readonly, is_shadow_mode

    if is_shadow_mode() and is_shadow_config_readonly():
        logger.info(
            "bootstrap: Shadow Mode — skip config pack / .env writes "
            "(shared config read-only)"
        )
        return _bootstrap_runtime_data_artifacts(shadow=True)

    created, config_just_created = _bootstrap_config_pack_artifacts()
    from runtime_store.addon_options import apply_addon_options

    apply_addon_options(config_just_created=config_just_created)
    created.extend(_bootstrap_runtime_data_artifacts(shadow=False))
    return created


def run() -> None:
    """``run_or_raise`` for process entry points: a config error ends the process."""
    try:
        run_or_raise()
    except ValueError as exc:
        from runtime_store.config_load import _abort_config_error

        _abort_config_error(exc)


def run_or_raise() -> None:
    """Fehlende Laufzeitdateien anlegen; bestehende Dateien bleiben unverändert.

    Raises ``ValueError`` when a config file cannot be read (invalid JSON).
    """
    _ensure_directory(runtime_dir())
    _ensure_directory(config_dir())

    from runtime_store.config_write import restore_interrupted_write

    # First: a file that an interrupted migration or import left out is not "missing".
    restore_interrupted_write()
    created = _bootstrap_all_artifacts()

    if created:
        logger.info("bootstrap: %s neue Datei(en) angelegt.", len(created))
    else:
        logger.debug("bootstrap: alle persistenten Dateien vorhanden.")

    from runtime_store.version_track import check_and_record_version

    check_and_record_version()

    from runtime_store.cloud_demo import is_cloud_demo
    from runtime_store.migration.gate import (
        plan_for_active_config,
        should_skip_offline_seed,
    )
    from runtime_store.offline_demo_seed import seed_offline_live_scenario

    if is_cloud_demo():
        logger.debug("bootstrap: cloud demo — skip offline live-scenario seed.")
        return
    # ConfigMigration P2: do not rewrite pack JSONs while a model bump /
    # untagged blocker is open (detect-based dm4 steps alone still allow seed).
    if should_skip_offline_seed(plan_for_active_config()):
        logger.info(
            "bootstrap: skip offline demo seed — config migration pending."
        )
        return
    if seed_offline_live_scenario():
        logger.info("bootstrap: offline demo live-scenario refs seeded.")
