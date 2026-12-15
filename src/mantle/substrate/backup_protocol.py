"""Administrative database checks used only by the offline operator."""

from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol


class BackupError(RuntimeError):
    """An operator-safe error, without raw database diagnostics."""


@dataclass(frozen=True)
class Snapshot:
    name: str
    required: Mapping[str, tuple[str, int]]


class BackupDatabase(Protocol):
    def snapshot(
        self, env: Mapping[str, str], schema_head: str
    ) -> AbstractContextManager[Snapshot]:
        raise NotImplementedError

    def require_empty(self, env: Mapping[str, str]) -> None:
        raise NotImplementedError
