from __future__ import annotations

import atexit
import itertools
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest
from dotenv import load_dotenv

from tests.fixtures.backtesting_fixtures import FIXTURES_ROOT, pin_fixture_config_env
from tests.fixtures.historical_fixtures import CONS_DATA_FILE, fixture_available
from tests.regression.baseline import GIT_LOCATION_ENV

for _key in GIT_LOCATION_ENV:
    os.environ.pop(_key, None)

os.environ["EARNIE_TEST_QUEUE_HELD"] = "1"


APPTEST_MIN_TIMEOUT_S = 30.0


def _raise_apptest_default_timeout() -> None:
    from streamlit.testing.v1 import AppTest

    original_init = AppTest.__init__

    def _init(self, script_path, *, default_timeout, args=None, kwargs=None):
        original_init(
            self,
            script_path,
            default_timeout=max(default_timeout, APPTEST_MIN_TIMEOUT_S),
            args=args,
            kwargs=kwargs,
        )

    AppTest.__init__ = _init


_raise_apptest_default_timeout()


def _configure_console_utf8() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


_configure_console_utf8()

TEST_TIMEZONE = "Europe/Vienna"


def _pin_local_timezone() -> None:
    if hasattr(time, "tzset"):
        os.environ["TZ"] = TEST_TIMEZONE
        time.tzset()


_pin_local_timezone()

ROOT = Path(__file__).resolve().parents[1]
DOTENV_PATHS = (ROOT / "earnie_env" / "config" / ".env", ROOT / ".env")
DEFAULT_TEST_CONFIG_PATH = ROOT / "tests" / "fixtures" / "backtesting" / "config.json"
_USE_LIVE_CONFIG_ENV = "EARNIE_TEST_USE_LIVE_CONFIG"
_IMPORT_RUNTIME_DIR = tempfile.mkdtemp(prefix="earnie-runtime-import-")
atexit.register(shutil.rmtree, _IMPORT_RUNTIME_DIR, ignore_errors=True)
_TEST_ENV_ROOT = tempfile.mkdtemp(prefix="earnie-env-root-")
atexit.register(shutil.rmtree, _TEST_ENV_ROOT, ignore_errors=True)


def _isolate_default_env_root() -> None:
    if os.getenv(_USE_LIVE_CONFIG_ENV) == "1":
        return
    import runtime_store.persist_paths as persist_paths
    import runtime_store.persist_paths_base as persist_paths_base

    for module in (persist_paths_base, persist_paths):
        module._DEFAULT_ENV_ROOT = _TEST_ENV_ROOT
        module._LEGACY_CONFIG_DIR = os.path.join(_TEST_ENV_ROOT, "legacy_config")
        module._LEGACY_RUNTIME_DIR = os.path.join(_TEST_ENV_ROOT, "legacy_runtime")


_isolate_default_env_root()

_ORIGINAL_ENV_ROOT_CONSTANTS = {
    "_DEFAULT_ENV_ROOT": "earnie_env",
    "_LEGACY_CONFIG_DIR": "config",
    "_LEGACY_RUNTIME_DIR": "runtime",
}


@pytest.fixture
def relative_default_env_root(monkeypatch):
    """The product's relative default env root; use only with ``monkeypatch.chdir(tmp_path)``."""
    import runtime_store.persist_paths as persist_paths
    import runtime_store.persist_paths_base as persist_paths_base

    for module in (persist_paths_base, persist_paths):
        for name, value in _ORIGINAL_ENV_ROOT_CONSTANTS.items():
            monkeypatch.setattr(module, name, value)
    persist_paths.clear_sidecar_path_cache()
    yield
    persist_paths.clear_sidecar_path_cache()


def _apply_default_test_config_env() -> None:
    if os.getenv(_USE_LIVE_CONFIG_ENV) == "1":
        return
    os.environ.setdefault("EARNIE_OFFLINE", "1")
    pin_fixture_config_env()
    os.environ["EARNIE_RUNTIME_PATH"] = _IMPORT_RUNTIME_DIR
    os.environ.pop("EARNIE_LOCAL_SETTINGS_PATH", None)


_apply_default_test_config_env()

from tests.fixtures.backtesting_fixtures import install_fixture_flex_consumers  # noqa: E402

install_fixture_flex_consumers()


def _has_runtime_cons_data() -> bool:
    return (ROOT / "cons_data.csv").is_file() or (
        ROOT / "runtime" / "cons_data.csv"
    ).is_file()


requires_historical_data = pytest.mark.skipif(
    not fixture_available(),
    reason=(
        "tests/fixtures/historical/cons_data.csv fehlt "
        "(python -m scripts.extract_historical_fixtures)"
    ),
)


requires_runtime_cons_data = pytest.mark.skipif(
    not _has_runtime_cons_data(),
    reason="runtime/cons_data.csv wird für Backtesting-Smoke-Tests benötigt",
)


@pytest.fixture(scope="module")
def historical_cons_data():
    """Pfad zur isolierten cons_data-Test-Fixture (unabhängig von runtime/)."""
    if not fixture_available():
        pytest.skip(
            "tests/fixtures/historical/cons_data.csv fehlt "
            "(python -m scripts.extract_historical_fixtures)"
        )
    return str(CONS_DATA_FILE)


def _load_dotenv_for_tests() -> None:
    for dotenv_path in DOTENV_PATHS:
        if dotenv_path.is_file():
            load_dotenv(dotenv_path, override=False)
            break
    _apply_default_test_config_env()


_load_dotenv_for_tests()

import config as _config_module


def _isolate_open_meteo_disk_cache() -> Path:
    import atexit
    import shutil
    import tempfile

    from data import open_meteo_solar_archive as _archive

    cache_dir = Path(tempfile.mkdtemp(prefix="earnie-open-meteo-test-"))
    _archive.OPEN_METEO_CACHE_DIR = cache_dir
    _archive.clear_open_meteo_bundle_mem_cache()
    atexit.register(shutil.rmtree, cache_dir, ignore_errors=True)
    return cache_dir


_isolate_open_meteo_disk_cache()


def _reinit_config_offline() -> None:
    from tests.fixtures.open_meteo_mock import _fake_fetch_hourly_archive_chunk
    from data import open_meteo_solar_archive as _archive

    original = _archive._fetch_hourly_archive_chunk
    _archive._fetch_hourly_archive_chunk = _fake_fetch_hourly_archive_chunk
    try:
        _config_module.reinit_config()
    finally:
        _archive._fetch_hourly_archive_chunk = original


_reinit_config_offline()


@pytest.fixture(scope="session", autouse=True)
def _bootstrap_test_config():
    _apply_default_test_config_env()
    _reinit_config_offline()



@pytest.fixture(autouse=True)
def _restore_default_test_config_after_test():
    _apply_default_test_config_env()
    yield
    _apply_default_test_config_env()
    _reinit_config_offline()


@pytest.fixture(autouse=True)
def _isolated_runtime_dir(tmp_path_factory, _restore_default_test_config_after_test):
    if os.getenv(_USE_LIVE_CONFIG_ENV) == "1":
        yield
        return
    from integrations import ehal_write
    from runtime_store import ehal_push_inbox

    previous = os.environ.get("EARNIE_RUNTIME_PATH")
    os.environ["EARNIE_RUNTIME_PATH"] = str(tmp_path_factory.mktemp("runtime"))
    ehal_push_inbox.reset_memory_for_tests()
    ehal_write.clear_published_for_tests()
    try:
        yield
    finally:
        ehal_push_inbox.reset_memory_for_tests()
        ehal_write.clear_published_for_tests()
        if previous is None:
            os.environ.pop("EARNIE_RUNTIME_PATH", None)
        else:
            os.environ["EARNIE_RUNTIME_PATH"] = previous


_OPENDATA_CACHE_ROOT = Path(tempfile.mkdtemp(prefix="earnie-opendata-test-"))
atexit.register(shutil.rmtree, _OPENDATA_CACHE_ROOT, ignore_errors=True)
_opendata_cache_ids = itertools.count()
os.environ["EARNIE_ENERGY_CHARTS_CACHE_PATH"] = str(_OPENDATA_CACHE_ROOT / "process")


@pytest.fixture(autouse=True)
def _isolated_opendata_cache():
    previous = os.environ.get("EARNIE_ENERGY_CHARTS_CACHE_PATH")
    os.environ["EARNIE_ENERGY_CHARTS_CACHE_PATH"] = str(_OPENDATA_CACHE_ROOT / str(next(_opendata_cache_ids)))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("EARNIE_ENERGY_CHARTS_CACHE_PATH", None)
        else:
            os.environ["EARNIE_ENERGY_CHARTS_CACHE_PATH"] = previous


@pytest.fixture(autouse=True)
def _clear_thermal_year_caches():
    from optimizer.thermal_year_cache import clear_year_model_caches

    clear_year_model_caches()
    yield
    clear_year_model_caches()


@pytest.fixture(autouse=True)
def _no_run_request_to_a_real_daemon(monkeypatch):
    monkeypatch.setattr(
        "runtime_store.optimize_request.request_run_after_cockpit_change", lambda: None
    )


@pytest.fixture(autouse=True)
def _clear_cockpit_inputs_overlay():
    from runtime_store import cockpit_inputs

    cockpit_inputs.set_live_overlay(None)
    yield
    cockpit_inputs.set_live_overlay(None)


@pytest.fixture(autouse=True)
def _clear_live_feature_failure_backoff():
    from data import price_forecast_live

    price_forecast_live._feature_failure_until.clear()
    yield
    price_forecast_live._feature_failure_until.clear()


@pytest.fixture(autouse=True)
def _fail_on_simultaneous_milp_flows(request):
    from tests import milp_flow_guard

    if request.node.get_closest_marker(milp_flow_guard.MARKER):
        yield
        return
    found, restore = milp_flow_guard.install()
    try:
        yield
    finally:
        restore()
    milp_flow_guard.check(found)


class NetworkBlockedError(AssertionError):
    """Raised when a test tries a real (non-loopback) HTTP request."""


@pytest.fixture(autouse=True)
def _block_real_http(request):
    if (
        request.node.get_closest_marker("requires_loxone")
        or request.node.get_closest_marker("requires_live_config")
        or os.getenv(_USE_LIVE_CONFIG_ENV) == "1"
    ):
        yield
        return
    from urllib.parse import urlparse

    import requests.adapters

    original = requests.adapters.HTTPAdapter.send

    def _send(self, req, *args, **kwargs):
        host = urlparse(req.url).hostname or ""
        if host not in {"localhost", "127.0.0.1", "::1"} and not host.endswith(".localhost"):
            raise NetworkBlockedError(f"real HTTP request blocked in tests: {req.method} {req.url}")
        return original(self, req, *args, **kwargs)

    requests.adapters.HTTPAdapter.send = _send
    try:
        yield
    finally:
        requests.adapters.HTTPAdapter.send = original


_EARNIE_SERVER_POST_MODULES = ("runtime_store.usage_ping", "runtime_store.feature_review")
_blocked_earnie_server_posts: list[str] = []


@pytest.fixture(scope="session", autouse=True)
def _block_earnie_server_posts():
    import importlib

    from runtime_store.server_endpoints import SERVER_BASE

    patched = []
    for name in _EARNIE_SERVER_POST_MODULES:
        module = importlib.import_module(name)
        original = module.post_json

        def _post_json(url, body, timeout, *, log_name, _original=original):
            if url.startswith(SERVER_BASE):
                _blocked_earnie_server_posts.append(f"{log_name}: POST {url}")
                raise NetworkBlockedError(f"earnie-server POST blocked in tests: {url}")
            return _original(url, body, timeout, log_name=log_name)

        module.post_json = _post_json
        patched.append((module, original))
    try:
        yield
    finally:
        for module, original in patched:
            module.post_json = original


@pytest.fixture(autouse=True)
def _fail_on_blocked_earnie_server_post():
    from runtime_store import usage_ping

    _blocked_earnie_server_posts.clear()
    yield
    deadline = time.monotonic() + 2.0
    while usage_ping._send_in_flight and time.monotonic() < deadline:  # noqa: SLF001
        time.sleep(0.01)
    if _blocked_earnie_server_posts:
        hits = list(_blocked_earnie_server_posts)
        _blocked_earnie_server_posts.clear()
        pytest.fail("test tried to POST to the production earnie-server:\n" + "\n".join(hits))


def _committed_fixture_state() -> dict[str, tuple[int, int]]:
    state = {}
    for path in FIXTURES_ROOT.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            stat = path.stat()
            state[path.relative_to(FIXTURES_ROOT).as_posix()] = (stat.st_mtime_ns, stat.st_size)
    return state


@pytest.fixture(autouse=True)
def _guard_committed_backtesting_fixtures():
    before = _committed_fixture_state()
    yield
    after = _committed_fixture_state()
    if after != before:
        changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
        pytest.fail(
            "tests/fixtures/backtesting/ changed during this test (or a test running in "
            f"parallel on another xdist worker): {', '.join(changed)}. Tests must write to a "
            "tmp_path copy. Restore with: git checkout -- tests/fixtures/backtesting"
        )


def _loxone_integration_enabled() -> bool:
    if os.getenv("EARNIE_SKIP_LOXONE_INTEGRATION") == "1":
        return False
    if os.getenv(_USE_LIVE_CONFIG_ENV) != "1":
        return False
    if not (
        (ROOT / "config.json").is_file()
        or (ROOT / "earnie_env" / "config" / "config.json").is_file()
        or (ROOT / "config" / "config.json").is_file()
    ):
        return False
    _load_dotenv_for_tests()
    return all(
        str(os.getenv(key, "")).strip()
        for key in ("LOXONE_IP", "LOXONE_USER", "LOXONE_PASS")
    )


requires_loxone = pytest.mark.skipif(
    not _loxone_integration_enabled(),
    reason=(
        "Loxone-Integration: EARNIE_TEST_USE_LIVE_CONFIG=1, .env mit "
        "LOXONE_IP/USER/PASS und config.json erforderlich "
        "(EARNIE_SKIP_LOXONE_INTEGRATION=1 zum Überspringen)"
    ),
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "requires_loxone: Integrationstest gegen echten Loxone-Miniserver",
    )
    config.addinivalue_line(
        "markers",
        "slow: Längerer Backtesting- oder MILP-Integrationslauf",
    )
    config.addinivalue_line(
        "markers",
        "requires_live_config: bewusst NAS/Prod-config.json (EARNIE_TEST_USE_LIVE_CONFIG=1)",
    )
    config.addinivalue_line(
        "markers",
        "regression: Release golden-master suite (deselected by default)",
    )
    config.addinivalue_line(
        "markers",
        "e2e: Playwright-Smoketests gegen einen echten streamlit-Server (deselected by default)",
    )
    config.addinivalue_line(
        "markers",
        "allow_simultaneous_flows: test expects a MILP plan with opposite grid or battery "
        "flows in one slot (skips the sparse exclusivity guard)",
    )


def _marker_explicitly_selected(config, name: str, env_flag: str) -> bool:
    if os.environ.get(env_flag) == "1":
        return True
    markexpr = (getattr(config.option, "markexpr", None) or "").strip()
    if not markexpr:
        return False
    if f"not {name}" in markexpr:
        return False
    return name in markexpr


def _regression_explicitly_selected(config) -> bool:
    return _marker_explicitly_selected(config, "regression", "EARNIE_RUN_REGRESSION")


def _e2e_explicitly_selected(config) -> bool:
    return _marker_explicitly_selected(config, "e2e", "EARNIE_RUN_E2E")


_MISSING_CONFTEST_KEY = pytest.StashKey[str]()


def _flag_items_in_duplicate_conftest_directories(items) -> None:
    seen: dict[str, pytest.Directory] = {}
    for item in items:
        for node in item.listchain():
            if not isinstance(node, pytest.Directory):
                continue
            if not (node.path / "conftest.py").is_file():
                continue
            if seen.setdefault(node.nodeid, node) is not node:
                item.stash[_MISSING_CONFTEST_KEY] = node.nodeid
                break


def pytest_runtest_setup(item):
    directory = item.stash.get(_MISSING_CONFTEST_KEY, None)
    if directory is not None:
        pytest.fail(
            f"pytest collected '{directory}' twice, so its conftest.py fixtures are missing "
            "for this test. Put all paths from that directory next to each other on the "
            "command line.",
            pytrace=False,
        )


def pytest_collection_modifyitems(config, items):
    """Deselect regression and e2e by default; keep ``slow`` tests at the end."""
    _flag_items_in_duplicate_conftest_directories(items)
    deselect_names = []
    if not _regression_explicitly_selected(config):
        deselect_names.append("regression")
    if not _e2e_explicitly_selected(config):
        deselect_names.append("e2e")
    if deselect_names:
        kept: list = []
        deselected: list = []
        for item in items:
            if any(item.get_closest_marker(name) is not None for name in deselect_names):
                deselected.append(item)
            else:
                kept.append(item)
        if deselected:
            config.hook.pytest_deselected(items=deselected)
            items[:] = kept
    items.sort(key=lambda item: item.get_closest_marker("slow") is not None)
