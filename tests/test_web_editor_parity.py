"""The AppTests of the editor pages, run against the web UI's own runtime.

The same tests run with Streamlit in ``tests/apptest/``. Here ``tests/web_editor_apptest.py`` takes
its place, in a process of its own per group. A group that fails here and passes there shows where
``ui/web/editor/runtime.py`` behaves differently.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPTESTS = ROOT / "tests" / "apptest"

GROUPS = {
    "setup": ["test_page_setup_assistant_*"],
    "house": ["test_house_*", "test_household_reference_*", "test_consumer_gain_*"],
    "profile": ["test_persist_house_profile_*", "test_persist_consumers_*", "test_pool_filter_*", "test_id_from_*"],
    "heating": ["test_heating_*", "test_heat_source_*", "test_page_house_config_*", "test_review_2026_11_28_*"],
    "tariffs": ["test_page_tariffs_*"],
    "scenario": ["test_scenario_*", "test_page_scenario_editor_*", "test_persist_scenarios_*", "test_live_scenario_*"],
    "analysis": ["test_page_consumer_analysis_*", "test_consumer_analysis_*", "test_period_*"],
    "components": ["test_persist_components_*", "test_planning_*", "test_inverter_*", "test_pv_*"],
}
# Not about the runtime: another page (Scenario Explorer), or a change of the Streamlit
# module itself (the click on the map: test_web_editor.py).
LEFT_OUT = (
    "test_queue_csv_path_update_", "test_first_result_request_", "test_map_click_callback_",
)


@pytest.mark.parametrize("group", GROUPS)
def test_apptests_pass_on_the_web_runtime(group):
    files = sorted({str(path) for pattern in GROUPS[group] for path in APPTESTS.glob(f"{pattern}.py")})
    assert files
    done = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-p", "tests.web_editor_apptest", "-p", "no:cacheprovider",
            "-n", "0", "-q", "--tb=short", "-k", " and ".join(f"not {name}" for name in LEFT_OUT), *files,
        ],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-2000:]
