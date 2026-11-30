"""Hauskonfigurator: CSV upload naming (resampled from original)."""
from __future__ import annotations

from pathlib import Path

from ui.house_config_io import (
    _resampled_upload_csv_name,
    _stable_upload_csv_name,
    save_profile_consumption_csv,
)


def test_stable_upload_csv_name_per_role_and_consumer():
    assert _stable_upload_csv_name("haus", role="verbrauch") == "haus_verbrauch.csv"
    assert _stable_upload_csv_name("haus", role="pv") == "haus_pv.csv"
    assert _stable_upload_csv_name("haus", consumer_id="ev") == "haus_ev.csv"
    assert _stable_upload_csv_name("haus") == "haus_verbrauch.csv"


def test_resampled_upload_csv_name_from_original():
    assert (
        _resampled_upload_csv_name(
            "BEZUG-2025-22.7.2026.csv",
            fallback="haus_verbrauch.csv",
        )
        == "BEZUG-2025-22.7.2026_resampled.csv"
    )
    assert (
        _resampled_upload_csv_name(
            r"C:\tmp\BEZUG-2025-22.7.2026.csv",
            fallback="haus_verbrauch.csv",
        )
        == "BEZUG-2025-22.7.2026_resampled.csv"
    )
    assert (
        _resampled_upload_csv_name(
            "already_resampled.csv",
            fallback="haus_verbrauch.csv",
        )
        == "already_resampled.csv"
    )
    assert (
        _resampled_upload_csv_name("", fallback="haus_verbrauch.csv")
        == "haus_verbrauch.csv"
    )


def test_save_profile_consumption_csv_uses_resampled_name(
    tmp_path: Path, monkeypatch
):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir))
    monkeypatch.setattr(
        "house_config.consumption_csv.normalize_profile_csv_file",
        lambda path, min_hours=8760, timezone_name="": path,
    )
    first = save_profile_consumption_csv(
        "mein_haus",
        b"a",
        "BEZUG-2025-22.7.2026.csv",
        role="verbrauch",
        normalize=False,
    )
    second = save_profile_consumption_csv(
        "mein_haus",
        b"b",
        "BEZUG-2025-22.7.2026.csv",
        role="verbrauch",
        normalize=False,
    )
    expected = "config/uploads/mein_haus_verbrauch_BEZUG-2025-22.7.2026_resampled.csv"
    assert first == second == expected
    from runtime_store.persist_paths import resolve_config_prefixed_path, resolve_uploads_dir

    assert Path(resolve_config_prefixed_path(first)).read_bytes() == b"b"
    other = save_profile_consumption_csv(
        "mein_haus",
        b"c",
        "other_name.csv",
        role="verbrauch",
        normalize=False,
    )
    assert other == "config/uploads/mein_haus_verbrauch_other_name_resampled.csv"
    again = save_profile_consumption_csv(
        "mein_haus",
        b"d",
        "mein_haus_verbrauch_other_name_resampled.csv",
        role="verbrauch",
        normalize=False,
    )
    assert again == other
    uploads = sorted(p.name for p in Path(resolve_uploads_dir()).glob("*.csv"))
    assert uploads == [
        "mein_haus_verbrauch_BEZUG-2025-22.7.2026_resampled.csv",
        "mein_haus_verbrauch_other_name_resampled.csv",
    ]


def test_same_upload_name_for_other_targets_gets_own_files(tmp_path: Path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir))
    paths = {
        save_profile_consumption_csv("haus_a", b"a", "export.csv", normalize=False),
        save_profile_consumption_csv("haus_b", b"b", "export.csv", normalize=False),
        save_profile_consumption_csv(
            "haus_a", b"c", "export.csv", consumer_id="wp", normalize=False
        ),
        save_profile_consumption_csv(
            "haus_a", b"d", "export.csv", role="pv", normalize=False
        ),
    }
    assert len(paths) == 4


def test_invalid_reupload_keeps_the_stored_file(tmp_path: Path, monkeypatch):
    import pytest

    from runtime_store.persist_paths import resolve_config_prefixed_path, resolve_uploads_dir

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir))

    def _normalize(path, min_hours=0, timezone_name=""):
        if b"bad" in Path(resolve_config_prefixed_path(path)).read_bytes():
            raise ValueError("CSV ungültig")

    monkeypatch.setattr(
        "house_config.consumption_csv.normalize_profile_csv_file", _normalize
    )
    stored = save_profile_consumption_csv("haus", b"good", "export.csv")
    with pytest.raises(ValueError, match="CSV ungültig"):
        save_profile_consumption_csv("haus", b"bad", "export.csv")
    assert Path(resolve_config_prefixed_path(stored)).read_bytes() == b"good"
    assert sorted(p.name for p in Path(resolve_uploads_dir()).iterdir()) == [
        Path(stored).name
    ]


def test_upload_normalizes_in_the_planning_timezone(tmp_path: Path, monkeypatch):
    """data 17: the configurator import uses the planning zone for the spring DST gap."""
    import config
    from runtime_store.persist_paths import resolve_config_prefixed_path

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir))
    # US spring change 2026-03-08 02:00 → 03:00; Europe/Vienna has no gap that day.
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "America/New_York")
    lines = ["timestamp;power_kw"]
    lines.extend(f"2026-03-08 {hour:02d}:00:00;1.0" for hour in range(24) if hour != 2)
    lines.append("2026-03-09 00:00:00;1.0")
    stored = save_profile_consumption_csv(
        "haus", ("\n".join(lines) + "\n").encode("utf-8"), "export.csv"
    )
    text = Path(resolve_config_prefixed_path(stored)).read_text(encoding="utf-8")
    assert "2026-03-08 02:00:00" not in text
    assert "2026-03-08 03:00:00" in text
