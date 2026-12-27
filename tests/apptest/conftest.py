"""Streamlit-AppTest-UI-Smoketests; jeder Test läuft gegen eine isolierte Kopie der Fixtures."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from runtime_store import optimization_history
from tests.conftest import _reinit_config_offline
from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "backtesting"
_THIS_DIR = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items):
    for item in items:
        if _THIS_DIR in Path(str(item.fspath)).parents:
            item.add_marker("apptest")


@pytest.fixture(autouse=True)
def _isolated_backtesting_config(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    shutil.copytree(_FIXTURE_DIR, config_dir, ignore=shutil.ignore_patterns("README.md"))
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()

    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir / "config.json"))
    monkeypatch.setenv("EARNIE_OFFLINE", "1")
    monkeypatch.setenv("EARNIE_TARIFFS_PATH", str(config_dir / "tariffs.json"))
    monkeypatch.setenv("EARNIE_HOUSE_PROFILES_PATH", str(config_dir / "house_profiles.json"))
    monkeypatch.setenv(
        "EARNIE_BACKTESTING_SCENARIOS_PATH",
        str(config_dir / "backtesting_scenarios.json"),
    )
    monkeypatch.setenv("EARNIE_COMPONENTS_PATH", str(config_dir / "components.json"))
    monkeypatch.setenv("EARNIE_GRID_FEES_PATH", str(config_dir / "grid_fees.json"))
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(runtime_dir))
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(config_dir / ".env"))
    for _name in ("LOXONE_IP", "LOXONE_USER", "LOXONE_PASS"):
        monkeypatch.setenv(_name, "")
        monkeypatch.delenv(_name)

    monkeypatch.setattr(optimization_history, "RUNTIME_DIR", str(runtime_dir))
    monkeypatch.setattr(
        optimization_history,
        "HISTORY_FILE",
        str(runtime_dir / optimization_history.HISTORY_FILENAME),
    )

    install_open_meteo_climate_mock(monkeypatch)
    _reinit_config_offline()
    yield
    _reinit_config_offline()


# --- Fixtures für die Logiktests (Optimierer-Dienst)


@pytest.fixture
def fake_daemon(monkeypatch, tmp_path):
    """Ersetzt ``status``/``start``/``stop``/``restart`` der Daemon-Seite durch eine Zustandsmaschine."""
    from dataclasses import dataclass, field

    from runtime_store.main_daemon import DaemonError, DaemonStatus
    from ui.pages import page_daemon

    @dataclass
    class FakeDaemon:
        state: str = "stopped"
        lock_path: str = ""
        fail_with: str | None = None
        calls: list[str] = field(default_factory=list)

        def status(self):
            pid = 4242 if self.state == "running" else None
            return DaemonStatus(self.state, pid, self.lock_path)

        def _act(self, name, new_state, **_):
            self.calls.append(name)
            if self.fail_with:
                raise DaemonError(self.fail_with)
            self.state = new_state
            return self.status()

        def start(self, **kw):
            return self._act("start", "running", **kw)

        def stop(self, **kw):
            return self._act("stop", "stopped", **kw)

        def restart(self, **kw):
            return self._act("restart", "running", **kw)

    fake = FakeDaemon(lock_path=str(tmp_path / "main.lock"))
    for name in ("status", "start", "stop", "restart"):
        monkeypatch.setattr(page_daemon, name, getattr(fake, name))
    return fake


@pytest.fixture
def local_settings(tmp_path, monkeypatch):
    """Isolierte ``local_settings.json`` (Silent-Schalter); Konfiguration wird neu initialisiert."""
    path = tmp_path / "local_settings.json"
    monkeypatch.setenv("EARNIE_LOCAL_SETTINGS_PATH", str(path))
    monkeypatch.delenv("EARNIE_SHADOW", raising=False)
    _reinit_config_offline()
    return path


@pytest.fixture
def shadow_mode(monkeypatch, local_settings):
    """``EARNIE_SHADOW=1`` mit isolierter ``local_settings.json``."""
    monkeypatch.setenv("EARNIE_SHADOW", "1")
    _reinit_config_offline()
    return local_settings


@pytest.fixture
def log_file():
    """Fabrik: schreibt ``earnie.log`` (Text oder Bytes) in den Runtime-Pfad und liefert den Pfad."""
    from pathlib import Path

    from runtime_store.persist_paths import log_file as log_file_path

    path = Path(log_file_path())

    def _write(content: str | bytes = "") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    _write.path = path  # type: ignore[attr-defined]
    return _write

