"""Static rules for database code that tests of behaviour cannot catch."""

import ast
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from mantle.core.roles import SCHEMA_HEAD

ROOT = Path(__file__).resolve().parents[2]
_QUERY_METHODS = {"execute", "executemany", "fetch", "fetchrow", "fetchval", "copy_from_query"}


def test_schema_head_matches_the_latest_migration() -> None:
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    assert script.get_heads() == [SCHEMA_HEAD]


def _builds_sql_dynamically(node: ast.expr) -> bool:
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(part, ast.FormattedValue) for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    )


def test_application_queries_are_parameterized() -> None:
    """Tenant isolation rests on a session setting, so SQL injection would cross tenants."""
    offenders = []
    for path in sorted((ROOT / "src" / "mantle").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _QUERY_METHODS
                and node.args
                and _builds_sql_dynamically(node.args[0])
            ):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == [], "Pass values as query parameters: " + ", ".join(offenders)
