"""One-shot migration of ehal.ha base_url/token from config.json into .env."""
from __future__ import annotations

import copy
import json
import logging
import os

from runtime_store.dotenv_io import read_ha_dotenv_file, upsert_dotenv_keys
from runtime_store.persist_paths import resolve_config_json_path, resolve_dotenv_path

logger = logging.getLogger(__name__)


def _nonempty(value: object) -> str:
    return str(value or "").strip()


def strip_ha_secrets_from_config(config_doc: dict | None) -> tuple[dict, bool]:
    """Remove ``ehal.ha.base_url`` / ``token`` from config (leave sign/entities)."""
    config = copy.deepcopy(config_doc) if isinstance(config_doc, dict) else {}
    ehal = config.get("ehal")
    if not isinstance(ehal, dict):
        return config, False
    ha = ehal.get("ha")
    if not isinstance(ha, dict):
        return config, False
    if "base_url" not in ha and "token" not in ha:
        return config, False
    ha = dict(ha)
    ha.pop("base_url", None)
    ha.pop("token", None)
    ehal = dict(ehal)
    ehal["ha"] = ha
    config["ehal"] = ehal
    return config, True


def migrate_ha_secrets_to_dotenv(
    config_doc: dict | None,
    *,
    write_dotenv: bool = True,
) -> tuple[dict, bool]:
    """Return ``(config without ehal.ha URL/token, changed)``; values go to ``.env``, existing ones win."""
    config = copy.deepcopy(config_doc) if isinstance(config_doc, dict) else {}
    ehal = config.get("ehal") if isinstance(config.get("ehal"), dict) else {}
    ha = ehal.get("ha") if isinstance(ehal.get("ha"), dict) else {}
    json_url = _nonempty(ha.get("base_url"))
    json_token = _nonempty(ha.get("token"))
    changed = False

    if write_dotenv and (json_url or json_token):
        changed = _write_missing_dotenv_secrets(json_url, json_token)

    stripped, stripped_changed = strip_ha_secrets_from_config(config)
    if stripped_changed:
        changed = True
    return stripped, changed


def _read_dotenv_secrets() -> tuple[str, str]:
    path = resolve_dotenv_path()
    try:
        if path and os.path.isfile(path):
            return read_ha_dotenv_file(path)
    except OSError:
        pass
    return ("", "")


def _write_missing_dotenv_secrets(json_url: str, json_token: str) -> bool:
    env_url, env_token = _read_dotenv_secrets()
    updates: dict[str, str] = {}
    if json_url and not _nonempty(env_url):
        updates["EHAL_HA_BASE_URL"] = json_url
    if json_token and not _nonempty(env_token):
        updates["EHAL_HA_TOKEN"] = json_token
    if not updates:
        return False
    try:
        upsert_dotenv_keys(updates)
    except OSError as exc:
        logger.warning(
            "migrate_ha_secrets_to_dotenv: could not write .env: %s",
            exc,
        )
        return False
    logger.info(
        "migrate_ha_secrets_to_dotenv: wrote %s to .env",
        ", ".join(sorted(updates)),
    )
    return True


def apply_ha_secrets_migration_to_disk() -> bool:
    """Apply the migration to config.json and .env; True when written, False with read-only Shadow config."""
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        return False

    from settings.json_io import read_json_dict, write_json_dict

    path = resolve_config_json_path()
    if not os.path.isfile(path):
        return False
    try:
        data = read_json_dict(path)
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    ehal = data.get("ehal") if isinstance(data.get("ehal"), dict) else {}
    ha = ehal.get("ha") if isinstance(ehal.get("ha"), dict) else {}
    if "base_url" not in ha and "token" not in ha:
        return False
    new_data, changed = migrate_ha_secrets_to_dotenv(data)
    if not changed:
        return False
    try:
        write_json_dict(path, new_data)
    except OSError as exc:
        logger.warning("migrate_ha_secrets_to_dotenv: cannot write %s: %s", path, exc)
        return False
    return True
