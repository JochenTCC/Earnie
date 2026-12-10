"""scripts/check_cognitive_complexity.py: same scope as SonarCloud python:S3776."""

from __future__ import annotations

import textwrap

import pytest

from scripts import check_cognitive_complexity as cc


def _real_patterns() -> tuple[str, ...]:
    text = cc.SONAR_PROPERTIES.read_text(encoding="utf-8")
    return cc.excluded_patterns(cc.read_properties(text))


def test_read_properties_joins_continuations_and_skips_comments():
    text = "# comment\n\na.b=1\nlist=\\\n  x,\\\n  y\n! other comment\nc = 3\n"
    assert cc.read_properties(text) == {"a.b": "1", "list": "x,y", "c": "3"}


def test_scope_follows_sonar_project_properties():
    patterns = _real_patterns()
    # S3776 exemptions and analysis exclusions are both taken from the file.
    for pattern in ("**/scripts/**", "**/studies/**", "**/tools/**", "**/tests/**"):
        assert pattern in patterns
    # Sonar skips data/ and runtime_store/, the quality gate measures them.
    assert "**/data/**" not in patterns
    assert "**/runtime_store/**" not in patterns


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("optimizer/milp_horizon.py", True),
        ("main.py", True),
        ("house_sim/core/evcs.py", True),
        ("data/tared_slot_prices.py", True),
        ("runtime_store/migration/steps/ehal_bindings.py", True),
        ("integrations/loxone_structure.py", True),
        ("integrations/loxone_mcp_probe.py", False),
        ("scripts/run_backtesting.py", False),
        ("studies/viability/check_houses.py", False),
        ("tools/ha_loxone_bridge/mapping.py", False),
        ("tests/test_optimizer.py", False),
        ("house_sim/tests/test_core.py", False),
    ],
)
def test_in_scope(path, expected):
    assert cc.in_scope(path, _real_patterns()) is expected


def test_excluded_patterns_requires_resource_key():
    props = {
        "sonar.issue.ignore.multicriteria": "x1",
        "sonar.issue.ignore.multicriteria.x1.ruleKey": cc.RULE_KEY,
    }
    with pytest.raises(ValueError, match="x1 has no resourceKey"):
        cc.excluded_patterns(props)


def test_excluded_patterns_ignores_other_rules():
    props = {
        "sonar.issue.ignore.multicriteria": "a,b",
        "sonar.issue.ignore.multicriteria.a.ruleKey": "python:S5332",
        "sonar.issue.ignore.multicriteria.a.resourceKey": "**/lab/**",
        "sonar.issue.ignore.multicriteria.b.ruleKey": cc.RULE_KEY,
        "sonar.issue.ignore.multicriteria.b.resourceKey": "**/scripts/**",
    }
    assert cc.excluded_patterns(props) == ("**/scripts/**",)


def test_measure_uses_sonar_cognitive_complexity(tmp_path):
    # ImportError, not only ModuleNotFoundError: Windows Smart App Control may block
    # complexipy's native extension; the test then skips.
    pytest.importorskip("complexipy", exc_type=ImportError)
    # if +1, for +2 (nested once), inner if +3 (nested twice) = 6, as SonarSource counts it.
    (tmp_path / "mod.py").write_text(
        textwrap.dedent(
            """
            def nested(a, b):
                if a:
                    for x in b:
                        if x:
                            return x
                return None
            """
        ),
        encoding="utf-8",
    )
    assert cc.measure(["mod.py"], root=tmp_path) == [cc.Finding("mod.py", 2, "nested", 6)]


def test_main_fails_only_over_max(monkeypatch, capsys):
    findings = [cc.Finding("a.py", 1, "f", 16), cc.Finding("a.py", 9, "g", 15)]
    monkeypatch.setattr(cc, "tracked_python_files", lambda paths: ["a.py"])
    monkeypatch.setattr(cc, "measure", lambda files: findings)

    assert cc.main([]) == 1
    out = capsys.readouterr().out
    assert "a.py:1  f" in out
    assert "a.py:9" not in out
    assert cc.main(["--max", "16"]) == 0


def test_over_limit_map_keys_by_path_and_name():
    findings = [cc.Finding("a.py", 1, "f", 16), cc.Finding("a.py", 9, "C::g", 15)]
    assert cc.over_limit_map(findings) == {"a.py::f": 16}


def test_over_limit_map_refuses_duplicate_keys():
    findings = [cc.Finding("a.py", 1, "f", 16), cc.Finding("a.py", 9, "f", 17)]
    with pytest.raises(ValueError, match="a.py::f is defined twice"):
        cc.over_limit_map(findings)


def test_ratchet_accepts_baseline_and_lower_values():
    baseline = {"a.py::f": 20, "b.py::g": 18}
    assert cc.ratchet_violations({"a.py::f": 20, "b.py::g": 17}, baseline) == []


@pytest.mark.parametrize(
    ("current", "message"),
    [
        ({"a.py::f": 20, "b.py::g": 18, "c.py::h": 16}, "new over 15: c.py::h = 16"),
        ({"a.py::f": 21, "b.py::g": 18}, "grown: a.py::f = 21, baseline 20"),
        ({"a.py::f": 20}, "stale baseline entry: b.py::g"),
    ],
)
def test_ratchet_violations(current, message):
    problems = cc.ratchet_violations(current, {"a.py::f": 20, "b.py::g": 18})
    assert len(problems) == 1
    assert problems[0].startswith(message)


def test_baseline_refusals_shrink_only():
    baseline = {"a.py::f": 20, "b.py::g": 18}
    assert cc.baseline_refusals({"a.py::f": 17}, baseline, allow_moves=False) == []
    assert cc.baseline_refusals({"a.py::f": 21}, baseline, allow_moves=False) == [
        "grown: a.py::f = 21, baseline 20"
    ]


def test_baseline_refusals_moves_need_the_flag_and_no_growth():
    baseline = {"a.py::f": 20}
    moved = {"b.py::f": 20}
    assert cc.baseline_refusals(moved, baseline, allow_moves=False) == ["new over 15: b.py::f = 20"]
    assert cc.baseline_refusals(moved, baseline, allow_moves=True) == []
    assert cc.baseline_refusals({"b.py::f": 21}, baseline, allow_moves=True) == [
        "new over 15: b.py::f = 21"
    ]
    # One dropped entry covers one move only.
    assert cc.baseline_refusals({"b.py::f": 20, "c.py::f": 20}, baseline, allow_moves=True) == [
        "new over 15: c.py::f = 20"
    ]
    # A function with another name is not a move.
    assert cc.baseline_refusals({"b.py::g": 20}, baseline, allow_moves=True) == [
        "new over 15: b.py::g = 20"
    ]


def test_baseline_file_round_trip(tmp_path):
    path = tmp_path / "baseline.json"
    cc.write_baseline({"b.py::g": 18, "a.py::f": 20}, path)
    assert cc.read_baseline(path) == {"a.py::f": 20, "b.py::g": 18}
    assert path.read_bytes().endswith(b"}\n")
    assert b"\r\n" not in path.read_bytes()


def test_read_baseline_refuses_entries_at_or_under_15(tmp_path):
    path = tmp_path / "baseline.json"
    path.write_text('{"functions": {"a.py::f": 15}}', encoding="utf-8")
    with pytest.raises(ValueError, match="every entry must be an int over 15"):
        cc.read_baseline(path)


def test_update_baseline_writes_only_without_refusals(monkeypatch, tmp_path, capsys):
    path = tmp_path / "baseline.json"
    cc.write_baseline({"a.py::f": 20, "b.py::g": 18}, path)
    monkeypatch.setattr(cc, "BASELINE_FILE", path)
    monkeypatch.setattr(cc, "scope_files", lambda paths: ["a.py"])

    monkeypatch.setattr(cc, "measure", lambda files: [cc.Finding("a.py", 1, "f", 21)])
    assert cc.main(["--update-baseline"]) == 1
    assert "refused: grown: a.py::f = 21" in capsys.readouterr().out
    assert cc.read_baseline() == {"a.py::f": 20, "b.py::g": 18}

    monkeypatch.setattr(cc, "measure", lambda files: [cc.Finding("a.py", 1, "f", 19)])
    assert cc.main(["--ratchet"]) == 1
    assert "stale baseline entry: b.py::g" in capsys.readouterr().out
    assert cc.main(["--update-baseline"]) == 0
    assert cc.read_baseline() == {"a.py::f": 19}
    assert cc.main(["--ratchet"]) == 0


def test_ratchet_refuses_paths_and_max():
    with pytest.raises(SystemExit):
        cc.main(["--ratchet", "ui"])
    with pytest.raises(SystemExit):
        cc.main(["--allow-moves"])
    with pytest.raises(SystemExit):
        cc.main(["--update-baseline", "--max", "20"])


def test_baseline_refusals_moves_find_a_pairing_regardless_of_order():
    # Greedy first-fit would give x.py::f the 25 and leave y.py::f (25) only the 20.
    baseline = {"a.py::f": 25, "b.py::f": 20}
    current = {"x.py::f": 20, "y.py::f": 25}
    assert cc.baseline_refusals(current, baseline, allow_moves=True) == []
