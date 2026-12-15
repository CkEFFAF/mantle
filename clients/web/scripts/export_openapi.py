"""Export the deterministic gateway schema used by the Web client."""

import json
from pathlib import Path

from mantle.core.settings import Settings
from mantle.gateway.app import create_app

web = Path(__file__).resolve().parents[1]
app = create_app(Settings(features=frozenset({"m1", "m2", "m3", "m4", "m5", "m6"})))
(web / "openapi.json").write_text(
    json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
