"""Offline snapshot fixture."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from .backup_protocol import BackupError, Snapshot


@dataclass
class InMemoryBackupDatabase:
    version: str
    required: dict[str, tuple[str, int]] = field(default_factory=dict)
    empty: bool = True

    @contextmanager
    def snapshot(self, env: Mapping[str, str], schema_head: str) -> Iterator[Snapshot]:
        if self.version != schema_head:
            raise BackupError("Source database does not match this schema version")
        yield Snapshot("fixture", self.required.copy())

    def require_empty(self, env: Mapping[str, str]) -> None:
        if not self.empty:
            raise BackupError("Restore database is not empty")
