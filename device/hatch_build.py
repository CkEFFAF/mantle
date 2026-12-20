"""Ship the same trusted diagram modules in direct wheels and wheels from an sdist."""

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class VisualAssets(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        root = Path(self.root)
        if (root / "src/mantle_device/_visuals").is_dir():
            # A source distribution already contains the pinned files.
            return
        source = root.parent / "packages/mantle-visuals/src"
        prefix = "src/" if self.target_name == "sdist" else ""
        for module in ("visuals", "check", "sheet", "recipes", "voice"):
            build_data["force_include"][str(source / f"{module}.js")] = (
                f"{prefix}mantle_device/_visuals/{module}.js"
            )
