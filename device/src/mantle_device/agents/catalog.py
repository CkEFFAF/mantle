"""Discover executables without running anything or exposing the local command."""

import json
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .. import features
from ..acp import agent_command, configured_agents
from ..files import OperationError
from ..storage import atomic_write
from .sandbox import supported

FEATURE = features.AGENT_CATALOG
CATALOG = tomllib.loads(Path(__file__).with_suffix(".toml").read_text("utf8"))


@dataclass(frozen=True, slots=True)
class Profile:
    tier: str
    delivery: str


def _read(directory: Path) -> dict[str, list[str]]:
    try:
        data = json.loads((directory / "agent-profiles.json").read_text("utf8"))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise OperationError("forbidden", "Agent settings unavailable") from None
    raise OperationError("forbidden", "Agent settings invalid")


def configure(directory: Path, name: str, tier: str, delivery: str) -> None:
    profiles = _read(directory)
    if tier not in ("acp", "cli", "terminal") or delivery not in ("none", "branch", "patch"):
        raise OperationError("validation_failed", "Invalid agent profile")
    if tier != "acp" and delivery == "none":
        delivery = "branch"
    profiles[name] = [tier, delivery]
    atomic_write(directory / "agent-profiles.json", json.dumps(profiles).encode())


def profile(directory: Path, name: str) -> Profile:
    row = _read(directory).get(name, ["acp", "none"])
    if (
        not isinstance(row, list)
        or len(row) != 2
        or row[0] not in ("acp", "cli", "terminal")
        or row[1] not in ("none", "branch", "patch")
        or (row[0] != "acp" and row[1] == "none")
    ):
        raise OperationError("forbidden", "Invalid agent profile")
    return Profile(row[0], row[1])


def detect(directory: Path) -> dict[str, object]:
    commands = configured_agents(directory)
    rows = []
    for name in sorted(set(commands) | set(CATALOG)):
        if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,31}", name):
            continue
        local = profile(directory, name)
        command = commands.get(name)
        available = bool(command and agent_command(command))
        if local.tier != "acp":
            available = bool(command and supported(command))
        elif command and command[0] == "npx" and name in CATALOG:
            available = available and any(
                shutil.which(binary) for binary in CATALOG[name]["detect"]
            )
        rows.append(
            {
                "adapter": name,
                "available": available,
                "tier": local.tier,
                "auth_status": "unknown",
                "version": None,
            }
        )
    return {"items": rows[:128]}
