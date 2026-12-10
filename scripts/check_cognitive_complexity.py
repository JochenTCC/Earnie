"""Cognitive complexity check, same metric and scope as SonarCloud rule ``python:S3776``.

The quality gate (skill ``quality-gate``) and SonarCloud measure function complexity
the same way: SonarSource cognitive complexity, limit 15. ``complexipy`` implements
that metric locally (dev extra). The scope is read from ``sonar-project.properties``
so both cannot drift apart:

- files in ``sonar.exclusions`` are skipped, except ``data/`` and ``runtime_store/``:
  Sonar does not analyse them, the quality gate does (``MEASURED_DESPITE_SONAR``);
- files matched by a ``sonar.issue.ignore.multicriteria`` entry for ``python:S3776``
  are skipped (``scripts/``, ``studies/``, ``tools/``).

Suppressions in code are not supported: mark a false positive in SonarCloud instead.

  python -m scripts.check_cognitive_complexity                # list everything over 15
  python -m scripts.check_cognitive_complexity --max 25       # gate: nothing over 25
  python -m scripts.check_cognitive_complexity optimizer ui   # only these paths
  python -m scripts.check_cognitive_complexity --ratchet      # no new / grown function over 15
  python -m scripts.check_cognitive_complexity --update-baseline [--allow-moves]

Ratchet (``docs/dev/complexity-gate-15.md`` § 3.1): ``cognitive_complexity_baseline.json``
lists the functions still over 15. A function over 15 that is not in it, or is higher
than its entry, fails; so does an entry that is no longer over 15. ``--update-baseline``
only shrinks the file; ``--allow-moves`` accepts a function that moved to another file
with the same name and no higher value. ``tests/test_cognitive_complexity_ratchet.py``
runs the ratchet in the normal suite.

Exit code 1 when a function is over ``--max`` or the ratchet fails.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SONAR_PROPERTIES = REPO_ROOT / "sonar-project.properties"
RULE_KEY = "python:S3776"
DEFAULT_MAX = 15
# Sonar excludes these from analysis; the quality gate still measures them.
MEASURED_DESPITE_SONAR = ("**/runtime_store/**", "**/data/**")
# Ratchet (docs/dev/complexity-gate-15.md § 3.1): the functions still over 15.
BASELINE_FILE = Path(__file__).with_name("cognitive_complexity_baseline.json")
BASELINE_COMMENT = (
    "Functions still over cognitive complexity 15 (docs/dev/complexity-gate-15.md). "
    "Only shrinks: python -m scripts.check_cognitive_complexity --update-baseline [--allow-moves]."
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    name: str
    complexity: int


def read_properties(text: str) -> dict[str, str]:
    """Java ``.properties`` subset used by ``sonar-project.properties`` (``\\`` continuations)."""
    props: dict[str, str] = {}
    logical: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not logical and (not line or line.startswith(("#", "!"))):
            continue
        if line.endswith("\\"):
            logical.append(line[:-1].strip())
            continue
        logical.append(line)
        joined = "".join(logical)
        logical = []
        key, sep, value = joined.partition("=")
        if not sep:
            raise ValueError(f"sonar-project.properties: no '=' in {joined!r}")
        props[key.strip()] = value.strip()
    return props


def excluded_patterns(props: dict[str, str]) -> tuple[str, ...]:
    """Sonar patterns whose files this check skips (see module docstring)."""
    analysis = [p.strip() for p in props.get("sonar.exclusions", "").split(",") if p.strip()]
    patterns = [p for p in analysis if p not in MEASURED_DESPITE_SONAR]
    prefix = "sonar.issue.ignore.multicriteria"
    for entry in (e.strip() for e in props.get(prefix, "").split(",") if e.strip()):
        if props.get(f"{prefix}.{entry}.ruleKey") == RULE_KEY:
            resource = props.get(f"{prefix}.{entry}.resourceKey")
            if not resource:
                raise ValueError(f"{prefix}.{entry} has no resourceKey")
            patterns.append(resource)
    return tuple(patterns)


def sonar_glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Sonar wildcard: ``**`` any number of folders, ``*`` within one name, ``?`` one char."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == len(pattern):
            out.append("(?:/.*)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def in_scope(path: str, patterns: tuple[str, ...]) -> bool:
    return not any(sonar_glob_to_regex(p).match(path) for p in patterns)


def tracked_python_files(paths: list[str]) -> list[str]:
    proc = subprocess.run(  # NOSONAR pythonsecurity:S8705 — fixed git argv
        ["git", "ls-files", "--", *(paths or ["."])],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    )
    return sorted(p for p in proc.stdout.splitlines() if p.endswith(".py"))


def measure(files: list[str], root: Path = REPO_ROOT) -> list[Finding]:
    import complexipy

    findings = []
    for rel in files:
        result = complexipy.file_complexity(str(root / rel), with_plans=False)
        findings.extend(
            Finding(rel, fn.line_start, fn.name, fn.complexity) for fn in result.functions
        )
    return findings


def scope_files(paths: list[str]) -> list[str]:
    patterns = excluded_patterns(read_properties(SONAR_PROPERTIES.read_text(encoding="utf-8")))
    return [f for f in tracked_python_files(paths) if in_scope(f, patterns)]


def baseline_key(finding: Finding) -> str:
    return f"{finding.path}::{finding.name}"


def _key_name(key: str) -> str:
    return key.split("::", 1)[1]


def over_limit_map(findings: list[Finding], limit: int = DEFAULT_MAX) -> dict[str, int]:
    """``{path::name: complexity}`` of the functions over ``limit``; a key must be unique."""
    result: dict[str, int] = {}
    for f in findings:
        if f.complexity <= limit:
            continue
        key = baseline_key(f)
        if key in result:
            raise ValueError(f"{key} is defined twice over {limit}: rename one, the ratchet keys by name")
        result[key] = f.complexity
    return result


def read_baseline(path: Path | None = None) -> dict[str, int]:
    path = path or BASELINE_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    functions = data["functions"]
    if not all(isinstance(v, int) and v > DEFAULT_MAX for v in functions.values()):
        raise ValueError(f"{path.name}: every entry must be an int over {DEFAULT_MAX}")
    return functions


def write_baseline(functions: dict[str, int], path: Path | None = None) -> None:
    path = path or BASELINE_FILE
    data = {"_comment": BASELINE_COMMENT, "functions": dict(sorted(functions.items()))}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def ratchet_violations(current: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """What breaks the ratchet: new or grown functions over 15, and stale baseline entries."""
    problems = []
    for key, value in sorted(current.items()):
        if key not in baseline:
            problems.append(f"new over {DEFAULT_MAX}: {key} = {value} (split it to <= {DEFAULT_MAX})")
        elif value > baseline[key]:
            problems.append(f"grown: {key} = {value}, baseline {baseline[key]} (split it, do not raise the baseline)")
    for key in sorted(set(baseline) - set(current)):
        problems.append(f"stale baseline entry: {key} (now <= {DEFAULT_MAX}, renamed or gone): run --update-baseline")
    return problems


def _move_source(key: str, value: int, dropped: dict[str, int]) -> str | None:
    """The dropped entry ``key`` may have moved from: same name, the lowest value not below ``value``.

    Callers take the new functions in descending value, so taking the tightest entry
    finds a pairing whenever one exists.
    """
    candidates = [
        (old_value, old_key)
        for old_key, old_value in dropped.items()
        if _key_name(old_key) == _key_name(key) and old_value >= value
    ]
    return min(candidates)[1] if candidates else None


def baseline_refusals(current: dict[str, int], baseline: dict[str, int], *, allow_moves: bool) -> list[str]:
    """Why ``current`` may not become the new baseline (empty: it may).

    Grown entries are refused; so are new keys, unless ``allow_moves`` and a dropped
    entry is left that the function moved from (``_move_source``), each used once.
    """
    refusals = [
        f"grown: {key} = {value}, baseline {baseline[key]}"
        for key, value in sorted(current.items())
        if key in baseline and value > baseline[key]
    ]
    dropped = {k: v for k, v in baseline.items() if k not in current}
    new = sorted(((v, k) for k, v in current.items() if k not in baseline), key=lambda e: (-e[0], e[1]))
    refused_new = []
    for value, key in new:
        source = _move_source(key, value, dropped) if allow_moves else None
        if source is None:
            refused_new.append(f"new over {DEFAULT_MAX}: {key} = {value}")
        else:
            del dropped[source]
    return refusals + sorted(refused_new)


def _run_ratchet(update: bool, allow_moves: bool) -> int:
    current = over_limit_map(measure(scope_files([])))
    baseline = read_baseline()
    if not update:
        problems = ratchet_violations(current, baseline)
        for p in problems:
            print(p)
        print(f"ratchet: {len(current)} function(s) over {DEFAULT_MAX}, baseline {len(baseline)}, {len(problems)} problem(s)")
        return 1 if problems else 0
    refusals = baseline_refusals(current, baseline, allow_moves=allow_moves)
    if refusals:
        for r in refusals:
            print(f"refused: {r}")
        print(f"baseline not written: split these functions to <= {DEFAULT_MAX} first")
        return 1
    write_baseline(current)
    print(f"baseline written: {len(baseline)} -> {len(current)} function(s) over {DEFAULT_MAX}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", help="limit to these files or folders")
    parser.add_argument("--max", type=int, default=DEFAULT_MAX, help="allowed complexity")
    parser.add_argument("--ratchet", action="store_true", help="compare the whole scope with the baseline")
    parser.add_argument("--update-baseline", action="store_true", help="shrink the baseline to the measurement")
    parser.add_argument("--allow-moves", action="store_true", help="with --update-baseline: accept moved functions")
    args = parser.parse_args(argv)

    if args.ratchet or args.update_baseline:
        if args.paths or args.max != DEFAULT_MAX:
            parser.error("--ratchet / --update-baseline always measure the whole scope at 15")
        return _run_ratchet(args.update_baseline, args.allow_moves)
    if args.allow_moves:
        parser.error("--allow-moves needs --update-baseline")

    files = scope_files(args.paths)
    over = sorted(
        (f for f in measure(files) if f.complexity > args.max),
        key=lambda f: (-f.complexity, f.path, f.line),
    )
    for f in over:
        print(f"{f.complexity:4d}  {f.path}:{f.line}  {f.name}")
    print(f"{len(over)} function(s) over {args.max} in {len(files)} file(s)")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
