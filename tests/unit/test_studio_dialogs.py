"""Studio asks in its own window, never with the browser's (0024 §3.1)."""

import re
from pathlib import Path

SOURCES = Path(__file__).parents[2] / "clients/studio/src"
NATIVE = re.compile(r"(?<![\w.$`])(?:window\.)?(confirm|prompt|alert)\((?!\)\s*\{)")
FALLBACK = "()=>confirm(text)"
"""Only when the window itself could not be loaded."""


def test_no_native_dialogs() -> None:
    found = [
        f"{path.name}:{number}"
        for path in sorted(SOURCES.glob("*.js"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if NATIVE.search(line.replace(FALLBACK, ""))
    ]
    assert found == []
