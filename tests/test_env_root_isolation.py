"""Tests never resolve a pack file into the developer's ``earnie_env``."""
from __future__ import annotations

import os
from pathlib import Path

from runtime_store import persist_paths

_REPO_ENV = os.path.abspath(Path(__file__).parents[1] / "earnie_env")


def test_pack_paths_of_an_empty_config_dir_stay_out_of_the_repo_env(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    for name in ("EARNIE_ENV_PATH", "EARNIE_COMPONENTS_PATH", "EARNIE_TARIFFS_PATH"):
        monkeypatch.delenv(name, raising=False)
    persist_paths.clear_sidecar_path_cache()

    for resolve in (persist_paths.resolve_components_json_path, persist_paths.resolve_tariffs_json_path):
        resolved = os.path.abspath(resolve())
        assert not resolved.startswith(_REPO_ENV + os.sep), resolved
