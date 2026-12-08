"""Tests for earnie_env defaults, config packs, and auto-persist fingerprints."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from runtime_store.config_pack import (
    MANIFEST_NAME,
    build_config_pack_bytes,
    import_config_pack_bytes,
)
from runtime_store.data_model import (
    CURRENT_DATA_MODEL,
    DATA_MODEL_KEY,
    DataModelError,
    ensure_compatible,
)
from runtime_store.persist_paths import (
    config_dir,
    env_root,
    resolve_config_json_path,
    resolve_config_prefixed_path,
    resolve_tariffs_json_path,
    resolve_uploads_dir,
    runtime_dir,
)
from ui.auto_persist import payload_fingerprint

_RUNTIME_ENV_KEYS = (
    "EARNIE_RUNTIME_PATH",
)

# conftest pins these to tests/fixtures/backtesting/ — clear for pack tests so
# export/import never read/write the shared fixture tree (xdist races on Windows).
_SIDECAR_ENV_KEYS = (
    "EARNIE_TARIFFS_PATH",
    "EARNIE_GRID_FEES_PATH",
    "EARNIE_HOUSE_PROFILES_PATH",
    "EARNIE_BACKTESTING_SCENARIOS_PATH",
    "EARNIE_COMPONENTS_PATH",
    "EARNIE_DEVIATION_RULES_PATH",
)


def _clear_runtime_overrides(monkeypatch) -> None:
    """Drop PATH overrides so runtime_dir() uses env_root()."""
    for key in _RUNTIME_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _clear_sidecar_path_overrides(monkeypatch) -> None:
    for key in _SIDECAR_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.usefixtures("relative_default_env_root")
def test_defaults_resolve_under_earnie_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EARNIE_ENV_PATH", raising=False)
    monkeypatch.delenv("EARNIE_CONFIG_PATH", raising=False)
    _clear_runtime_overrides(monkeypatch)
    cfg = tmp_path / "earnie_env" / "config"
    rt = tmp_path / "earnie_env" / "runtime"
    cfg.mkdir(parents=True)
    rt.mkdir(parents=True)
    (cfg / "config.json").write_text("{}", encoding="utf-8")
    assert env_root().replace("\\", "/") == "earnie_env"
    assert config_dir().replace("\\", "/") == "earnie_env/config"
    assert resolve_config_json_path().replace("\\", "/") == "earnie_env/config/config.json"
    assert runtime_dir().replace("\\", "/") == "earnie_env/runtime"


def test_env_path_derives_config_and_runtime(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    stack = tmp_path / "custom_env"
    (stack / "config").mkdir(parents=True)
    (stack / "runtime").mkdir(parents=True)
    (stack / "config" / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EARNIE_ENV_PATH", str(stack))
    monkeypatch.delenv("EARNIE_CONFIG_PATH", raising=False)
    _clear_runtime_overrides(monkeypatch)
    assert Path(env_root()).resolve() == stack.resolve()
    assert Path(config_dir()).resolve() == (stack / "config").resolve()
    assert Path(resolve_config_json_path()).resolve() == (
        stack / "config" / "config.json"
    ).resolve()
    assert Path(runtime_dir()).resolve() == (stack / "runtime").resolve()


def test_config_path_env_is_directory(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "stack" / "config"
    cfg.mkdir(parents=True)
    (cfg / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    assert Path(config_dir()).resolve() == cfg.resolve()
    assert Path(resolve_config_json_path()).resolve() == (cfg / "config.json").resolve()


def test_config_path_outside_env_root_ignored(monkeypatch, tmp_path: Path) -> None:
    """Stale CONFIG_PATH outside ENV_PATH must not win (NAS leftover .env case)."""
    monkeypatch.chdir(tmp_path)
    stack = tmp_path / "earnie_env"
    (stack / "config").mkdir(parents=True)
    (stack / "runtime").mkdir(parents=True)
    (stack / "config" / "config.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "addon_config"
    outside.mkdir()
    (outside / "config.json").write_text('{"outside": true}', encoding="utf-8")
    monkeypatch.setenv("EARNIE_ENV_PATH", str(stack))
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(outside))
    monkeypatch.delenv("EARNIE_INSTALL_CONTEXT", raising=False)
    _clear_runtime_overrides(monkeypatch)
    assert Path(config_dir()).resolve() == (stack / "config").resolve()
    assert Path(resolve_config_json_path()).resolve() == (
        stack / "config" / "config.json"
    ).resolve()


def test_ha_addon_config_path_outside_env_root_honored(
    monkeypatch, tmp_path: Path
) -> None:
    """HA add-on: /config (addon_config) + runtime under /data/earnie_env."""
    monkeypatch.chdir(tmp_path)
    stack = tmp_path / "data" / "earnie_env"
    (stack / "runtime").mkdir(parents=True)
    addon_cfg = tmp_path / "config"
    addon_cfg.mkdir()
    (addon_cfg / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EARNIE_ENV_PATH", str(stack))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(stack / "runtime"))
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(addon_cfg))
    monkeypatch.setenv("EARNIE_INSTALL_CONTEXT", "homeassistant_addon")
    assert Path(config_dir()).resolve() == addon_cfg.resolve()
    assert Path(resolve_config_json_path()).resolve() == (
        addon_cfg / "config.json"
    ).resolve()
    assert Path(runtime_dir()).resolve() == (stack / "runtime").resolve()


def test_ha_addon_tariffs_ignore_stale_data_volume_copy(
    monkeypatch, tmp_path: Path
) -> None:
    """Issue #24: missing addon tariffs.json must not read the old data-volume catalog."""
    monkeypatch.chdir(tmp_path)
    stack = tmp_path / "data" / "earnie_env"
    data_cfg = stack / "config"
    data_cfg.mkdir(parents=True)
    (stack / "runtime").mkdir(parents=True)
    (data_cfg / "tariffs.json").write_text('{"k_push_cent": 8.04}', encoding="utf-8")
    addon_cfg = tmp_path / "config"
    addon_cfg.mkdir()
    (addon_cfg / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EARNIE_ENV_PATH", str(stack))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(stack / "runtime"))
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(addon_cfg))
    monkeypatch.setenv("EARNIE_INSTALL_CONTEXT", "homeassistant_addon")
    monkeypatch.delenv("EARNIE_TARIFFS_PATH", raising=False)
    assert Path(resolve_tariffs_json_path()).resolve() == (
        addon_cfg / "tariffs.json"
    ).resolve()


def test_config_prefixed_uploads_co_located(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(tmp_path / "stack" / "config"))
    uploads = tmp_path / "stack" / "config" / "uploads"
    uploads.mkdir(parents=True)
    target = uploads / "a.csv"
    target.write_text("timestamp;power_kw\n", encoding="utf-8")
    resolved = resolve_config_prefixed_path("config/uploads/a.csv")
    assert Path(resolved).resolve() == target.resolve()
    assert Path(resolve_uploads_dir()).resolve() == uploads.resolve()


def test_ensure_compatible_rejects_v1() -> None:
    with pytest.raises(DataModelError, match="nicht kompatibel"):
        ensure_compatible({DATA_MODEL_KEY: 1}, label="x.json")
    doc_v3 = {DATA_MODEL_KEY: CURRENT_DATA_MODEL}
    assert ensure_compatible(doc_v3, label="x.json") == CURRENT_DATA_MODEL


def test_ensure_compatible_rejects_missing_tag() -> None:
    with pytest.raises(DataModelError, match="fehlt"):
        ensure_compatible({"live_scenario_id": "live"}, label="config.json")


def test_ensure_compatible_rejects_unknown_version() -> None:
    with pytest.raises(DataModelError):
        ensure_compatible({DATA_MODEL_KEY: 99}, label="x.json")


@pytest.mark.usefixtures("relative_default_env_root")
def test_config_pack_round_trip(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EARNIE_ENV_PATH", raising=False)
    monkeypatch.delenv("EARNIE_CONFIG_PATH", raising=False)
    _clear_runtime_overrides(monkeypatch)
    _clear_sidecar_path_overrides(monkeypatch)
    cfg = tmp_path / "earnie_env" / "config"
    cfg.mkdir(parents=True)
    (tmp_path / "earnie_env" / "runtime").mkdir(parents=True)
    docs = {
        "config.json": {DATA_MODEL_KEY: CURRENT_DATA_MODEL, "live_scenario_id": "live"},
        "backtesting_scenarios.json": {
            DATA_MODEL_KEY: CURRENT_DATA_MODEL,
            "scenarios": [],
        },
        "components.json": {
            DATA_MODEL_KEY: CURRENT_DATA_MODEL,
            "batteries": [],
            "pv_systems": [],
        },
        "deviation_rules.json": {
            DATA_MODEL_KEY: CURRENT_DATA_MODEL,
            "version": 1,
            "rules": [],
        },
        "grid_fees.json": {
            "rule_sets": {},
            "areas": [],
        },
        "house_profiles.json": {DATA_MODEL_KEY: CURRENT_DATA_MODEL, "profiles": []},
        "tariffs.json": {
            DATA_MODEL_KEY: CURRENT_DATA_MODEL,
            "import_tariffs": [],
            "export_tariffs": [],
        },
    }
    for name, doc in docs.items():
        (cfg / name).write_text(json.dumps(doc), encoding="utf-8")
    uploads = cfg / "uploads"
    uploads.mkdir()
    (uploads / "sample.csv").write_text("timestamp;power_kw\n", encoding="utf-8")

    monkeypatch.delenv("EARNIE_CONFIG_PATH", raising=False)

    payload = build_config_pack_bytes()
    with zipfile.ZipFile(__import__("io").BytesIO(payload)) as zf:
        assert MANIFEST_NAME in zf.namelist()
        assert "uploads/sample.csv" in zf.namelist()
        manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        assert manifest[DATA_MODEL_KEY] == CURRENT_DATA_MODEL
        exported = json.loads(zf.read("tariffs.json").decode("utf-8"))
        assert exported[DATA_MODEL_KEY] == CURRENT_DATA_MODEL
        grid_fees = json.loads(zf.read("grid_fees.json").decode("utf-8"))
        assert DATA_MODEL_KEY not in grid_fees
        assert grid_fees["areas"] == []

    # Import into a second stack via ENV (directory semantics)
    other = tmp_path / "other" / "config"
    other.mkdir(parents=True)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(other))
    for name, doc in docs.items():
        # empty targets so import has somewhere to write
        (other / name).write_text("{}", encoding="utf-8")
    # This test covers pack mechanics only; the minimal docs are not a loadable
    # config. Load validation: tests/test_config_pack_load_validation.py.
    from runtime_store import config_pack

    monkeypatch.setattr(config_pack, "_reload_live_config", lambda: None)
    written = import_config_pack_bytes(payload)
    assert "config.json" in written
    assert "grid_fees.json" in written
    assert any(w.startswith("uploads/") for w in written)
    loaded = json.loads((other / "config.json").read_text(encoding="utf-8"))
    assert loaded["live_scenario_id"] == "live"
    assert loaded[DATA_MODEL_KEY] == CURRENT_DATA_MODEL
    assert CURRENT_DATA_MODEL == 6
    assert (other / "uploads" / "sample.csv").is_file()
    imported_fees = json.loads((other / "grid_fees.json").read_text(encoding="utf-8"))
    assert imported_fees["areas"] == []
    assert DATA_MODEL_KEY not in imported_fees


def test_config_pack_rejects_v1_manifest(monkeypatch, tmp_path: Path) -> None:
    import io

    monkeypatch.chdir(tmp_path)
    _clear_sidecar_path_overrides(monkeypatch)
    cfg = tmp_path / "earnie_env" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    (cfg / "config.json").write_text("{}", encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            MANIFEST_NAME,
            json.dumps({DATA_MODEL_KEY: 1, "files": ["config.json"]}),
        )
        zf.writestr(
            "config.json",
            json.dumps({DATA_MODEL_KEY: 1, "live_scenario_id": "live"}),
        )
    with pytest.raises(DataModelError, match="nicht kompatibel"):
        import_config_pack_bytes(buf.getvalue())


@pytest.mark.parametrize(
    "member",
    [
        "uploads/../../escaped.txt",
        "uploads/sub/../../../escaped.txt",
        "uploads/..\\..\\escaped.txt",
        "uploads//escaped.txt",
        "uploads/C:/escaped.txt",
    ],
)
def test_config_pack_rejects_upload_member_that_leaves_uploads(
    monkeypatch, tmp_path: Path, member: str
) -> None:
    """An ``uploads/`` member with ``..`` or an absolute part is refused before any write."""
    import io

    from runtime_store.data_model import CURRENT_DATA_MODEL

    monkeypatch.chdir(tmp_path)
    _clear_sidecar_path_overrides(monkeypatch)
    cfg = tmp_path / "earnie_env" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    before = '{"untouched": true}'
    (cfg / "config.json").write_text(before, encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(MANIFEST_NAME, json.dumps({DATA_MODEL_KEY: CURRENT_DATA_MODEL, "files": []}))
        zf.writestr(member, "evil")

    with pytest.raises(ValueError, match="unter uploads/ ist nicht erlaubt"):
        import_config_pack_bytes(buf.getvalue())

    assert not list(tmp_path.rglob("escaped.txt"))
    assert (cfg / "config.json").read_text(encoding="utf-8") == before


def test_config_pack_rejects_v2_member_with_v4_manifest(
    monkeypatch, tmp_path: Path
) -> None:
    """Regression: incompatible members must fail; never stamp-before-ensure."""
    import io

    monkeypatch.chdir(tmp_path)
    _clear_sidecar_path_overrides(monkeypatch)
    cfg = tmp_path / "earnie_env" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    (cfg / "config.json").write_text("{}", encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            MANIFEST_NAME,
            json.dumps(
                {DATA_MODEL_KEY: CURRENT_DATA_MODEL, "files": ["config.json"]}
            ),
        )
        zf.writestr(
            "config.json",
            json.dumps({DATA_MODEL_KEY: 2, "live_scenario_id": "live"}),
        )
    with pytest.raises(DataModelError, match=r"config\.json.*zu alt"):
        import_config_pack_bytes(buf.getvalue())


def test_migrate_and_validate_ensures_before_stamp(monkeypatch) -> None:
    """Defense: ensure_compatible must see the original member version, then stamp."""
    from runtime_store import config_pack as cp
    from runtime_store.data_model import ensure_compatible as real_ensure
    from runtime_store.data_model import stamp_data_model as real_stamp
    from runtime_store.migration import chain as chain_mod
    from runtime_store.migration import validate as validate_mod
    from runtime_store.migration.types import ChainResult

    order: list[str] = []

    def tracking_ensure(doc, *, label: str):
        order.append(f"ensure:{doc.get(DATA_MODEL_KEY)}")
        return real_ensure(doc, label=label)

    def tracking_stamp(doc):
        order.append(f"stamp:{doc.get(DATA_MODEL_KEY)}")
        return real_stamp(doc)

    monkeypatch.setattr(cp, "ensure_compatible", tracking_ensure)
    monkeypatch.setattr(cp, "stamp_data_model", tracking_stamp)
    monkeypatch.setattr(
        chain_mod,
        "apply_chain",
        lambda docs, answers, steps, *, stop_on_blocker=True: ChainResult(
            docs=docs,
            applied_step_ids=(),
            blockers=(),
            manual_todos=(),
            questions=(),
        ),
    )
    monkeypatch.setattr(validate_mod, "validate_migrated_docs", lambda docs: None)

    docs = {
        "config.json": {
            DATA_MODEL_KEY: CURRENT_DATA_MODEL,
            "live_scenario_id": "live",
        },
        "grid_fees.json": {"areas": []},
    }
    out = cp._migrate_and_validate_pack_docs(docs)
    assert order == [
        f"ensure:{CURRENT_DATA_MODEL}",
        f"stamp:{CURRENT_DATA_MODEL}",
    ]
    assert DATA_MODEL_KEY not in out["grid_fees.json"]


def test_config_pack_rejects_bad_model(monkeypatch, tmp_path: Path) -> None:
    import io

    monkeypatch.chdir(tmp_path)
    _clear_sidecar_path_overrides(monkeypatch)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            MANIFEST_NAME,
            json.dumps({DATA_MODEL_KEY: 99, "files": []}),
        )
    with pytest.raises(DataModelError):
        import_config_pack_bytes(buf.getvalue())


def test_payload_fingerprint_stable() -> None:
    a = payload_fingerprint({"b": 1, "a": 2})
    b = payload_fingerprint({"a": 2, "b": 1})
    assert a == b
    assert a != payload_fingerprint({"a": 3, "b": 1})
