"""Code carries no explanations (rule ``.claude/rules/docs-separation.md``)."""

from __future__ import annotations

import ast
import inspect
import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAX_COMMENT_LINES = 2
MAX_MODULE_DOC_LINES = 13
DIRECTIVE = re.compile(r"#\s*(?:(?:noqa|type:\s*ignore|NOSONAR|nosec)\b|(?:pragma|pylint|fmt|isort|mypy|ruff):|!|-\*-)", re.I)
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
HINT = (
    "Explanations belong in the internal docs (.claude/rules/docs-separation.md). Allowed: one line on what a "
    "public function returns, units, sources, issue numbers.\n"
)
GENERATED = "house_sim/ha_integration/custom_components/earnie_house_sim/_core/"
EXCEPTIONS = {
    "optimizer/milp.py: milp_optimizer: docstring over one line",
    "scripts/archive_prod_dump.py: _copy_inputs_from_extract: docstring of a private function",
    "scripts/archive_prod_dump.py: _resolve_source_dir: docstring over one line",
}


def _is_text(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _docstring_findings(tree: ast.Module) -> list[tuple[int, str]]:
    found = []
    runtime_doc = any(isinstance(node, ast.Name) and node.id == "__doc__" for node in ast.walk(tree))

    def visit(node: ast.AST, inside_function: bool) -> None:
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)
            if not isinstance(block, list):
                continue
            for index, statement in enumerate(block):
                if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.JoinedStr):
                    found.append((statement.lineno, "free string"))
                if not _is_text(statement):
                    continue
                lines = len(inspect.cleandoc(statement.value.value).splitlines())
                owner = isinstance(node, (ast.Module, ast.ClassDef, *FUNCTION)) and name == "body" and index == 0
                if not owner:
                    found.append((statement.lineno, "free string"))
                elif isinstance(node, ast.Module):
                    if lines > MAX_MODULE_DOC_LINES and not runtime_doc:
                        found.append((statement.lineno, f"module docstring over {MAX_MODULE_DOC_LINES} lines"))
                elif lines > 1:
                    found.append((statement.lineno, f"{node.name}: docstring over one line"))
                elif isinstance(node, FUNCTION) and len(block) > 1 and (inside_function or node.name.startswith("_")):
                    found.append((statement.lineno, f"{node.name}: docstring of a private function"))
        for child in ast.iter_child_nodes(node):
            visit(child, inside_function or isinstance(node, FUNCTION))

    visit(tree, False)
    return found


def _comment_findings(text: str) -> list[tuple[int, str]]:
    lines = text.split("\n")
    rows = [
        (token.start[0], not DIRECTIVE.match(token.string))
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.COMMENT
        and not lines[token.start[0] - 1][: token.start[1]].strip()
    ]
    blocks: list[list[tuple[int, bool]]] = []
    for row, is_text in rows:
        if blocks and blocks[-1][-1][0] == row - 1:
            blocks[-1].append((row, is_text))
        else:
            blocks.append([(row, is_text)])
    long = [block for block in blocks if sum(is_text for _, is_text in block) > MAX_COMMENT_LINES]
    return [(block[0][0], f"comment over {MAX_COMMENT_LINES} lines") for block in long]


def explanations(text: str) -> list[tuple[int, str]]:
    """Findings of a source text as ``(line, reason)``."""
    return sorted(_docstring_findings(ast.parse(text)) + _comment_findings(text))


def _python_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if result.returncode != 0:
        pytest.skip("no git checkout")
    names = [name for name in result.stdout.splitlines() if not name.startswith(GENERATED)]
    return [name for name in names if (ROOT / name).is_file()]


def test_code_carries_no_explanations():
    hits = []
    used = set()
    for name in _python_files():
        for line, reason in explanations((ROOT / name).read_text(encoding="utf-8")):
            entry = f"{name}: {reason}"
            if entry in EXCEPTIONS:
                used.add(entry)
            else:
                hits.append(f"{name}:{line} {reason}")
    assert not hits, HINT + "\n".join(hits)
    assert used == EXCEPTIONS, "remove the exceptions that no longer apply"


@pytest.mark.parametrize(
    ("source", "reasons"),
    [
        ('def total():\n    """Sum [kWh]."""\n    return 1\n', []),
        ('def total():\n    """Sum [kWh].\n\n    Why.\n    """\n    return 1\n', ["total: docstring over one line"]),
        ('def _total():\n    """Sum."""\n    return 1\n', ["_total: docstring of a private function"]),
        ('def a():\n    def b():\n        """Sum."""\n        return 1\n', ["b: docstring of a private function"]),
        ('def _nothing():\n    """Only statement."""\n', []),
        ('class _Row:\n    """Row of the table."""\n\n    x: int = 1\n', []),
        ('LIMIT = 3\n"""Why three."""\n', ["free string"]),
        ("# one\n# two\nx = 1\n", []),
        ("# one\n# two\n# three\nx = 1\n", ["comment over 2 lines"]),
        ("# one\n# two\n# noqa: E501\nx = 1\n", []),
        ("# one\n# two\n# noqa\n# three\nx = 1\n", ["comment over 2 lines"]),
        ("# Mypy one\n# ruff two\n# isort three\nx = 1\n", ["comment over 2 lines"]),
        ('x = 1\nf"""Why {x}."""\n', ["free string"]),
        ("\x0c\nx = 1  # a\ny = 2  # b\nz = 3  # c\n", []),
        ('"""' + "line\n" * 14 + '"""\n', ["module docstring over 13 lines"]),
        ('"""' + "line\n" * 14 + '"""\nprint(__doc__)\n', []),
    ],
)
def test_findings_of_a_source_text(source: str, reasons: list[str]):
    assert [reason for _, reason in explanations(source)] == reasons
