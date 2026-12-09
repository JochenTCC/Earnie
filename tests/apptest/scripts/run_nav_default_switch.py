"""Navigation only: the test replaces the readiness predicates and the page renders."""
from ui.navigation import build_navigation

build_navigation(["scenario_explorer"]).run()
