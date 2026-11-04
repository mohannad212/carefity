"""
`app/engine/core` is pure (prd/06 E2, and its first "common mistake"): no database, no clock, no
network. This reads the source, so a new module is checked the moment it's added.
"""

from __future__ import annotations

import ast
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "app" / "engine" / "core"

FORBIDDEN_MODULES = (
    "app.db",
    "app.api",
    "app.config",
    "sqlalchemy",
    "psycopg",
    "httpx",
    "requests",
    "anthropic",
    "random",
    "time",
    "os",
)
FORBIDDEN_CALLS = {("date", "today"), ("datetime", "now"), ("datetime", "utcnow"), ("time", "time")}


def _modules() -> list[Path]:
    files = sorted(CORE.glob("*.py"))
    assert files, "no engine core modules found"
    return files


def test_core_imports_nothing_impure() -> None:
    for path in _modules():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not any(
                    name == m or name.startswith(m + ".") for m in FORBIDDEN_MODULES
                ), f"{path.name} imports {name}"


def test_core_never_reads_the_clock() -> None:
    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
            ):
                call = (node.func.value.id, node.func.attr)
                assert call not in FORBIDDEN_CALLS, f"{path.name} calls {'.'.join(call)}()"
