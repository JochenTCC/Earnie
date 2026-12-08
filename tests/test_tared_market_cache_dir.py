"""Market-price cache folder after the rename Edibert -> Earnie-TarEd: ``runtime/edibert_market`` moves once."""

from __future__ import annotations

import logging

import pytest

from data import tared_market_range


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(tared_market_range, "runtime_path", lambda name: str(tmp_path / name))
    return tmp_path


def test_old_cache_folder_is_moved_once(runtime, caplog):
    (runtime / "edibert_market" / "market_archive").mkdir(parents=True)
    (runtime / "edibert_market" / "market_archive" / "AT-2026-11.json").write_text("{}", encoding="utf-8")
    with caplog.at_level(logging.INFO):
        target = tared_market_range.market_cache_dir()
    assert target == runtime / "tared_market"
    assert (target / "market_archive" / "AT-2026-11.json").is_file()
    assert not (runtime / "edibert_market").exists()
    assert "umbenannt" in caplog.text
    assert tared_market_range.market_cache_dir() == target  # second call: nothing left to move


def test_new_cache_folder_wins_and_old_one_is_reported(runtime, caplog):
    (runtime / "edibert_market").mkdir()
    (runtime / "tared_market").mkdir()
    with caplog.at_level(logging.WARNING):
        assert tared_market_range.market_cache_dir() == runtime / "tared_market"
    assert (runtime / "edibert_market").is_dir()
    assert "kann gelöscht werden" in caplog.text


def test_no_cache_yet(runtime):
    assert tared_market_range.market_cache_dir() == runtime / "tared_market"
    assert not (runtime / "tared_market").exists()  # MarketArchive creates it on first write
