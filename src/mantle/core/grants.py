"""Typed operations and scope checks shared by token authorization and auditing."""

import re
from enum import StrEnum

from .principal import Grant

_ROOT = re.compile(r"(user|group|global):[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_SEGMENT = re.compile(
    r"(?:(?:user|group|global|domain|project|task|agent|device|session):)?[a-z0-9-]{1,64}"
)
_RECORD_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_BOT = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")


class GrantOperation(StrEnum):
    ACCOUNT_READ = "account.read"
    SCOPES_READ = "scopes.read"
    SCOPES_WRITE = "scopes.write"
    RECORDS_READ = "records.read"
    RECORDS_WRITE = "records.write"
    MEMORY_RECALL = "memory.recall"
    MEMORY_WRITE = "memory.write"
    EVENTS_READ = "events.read"
    NOTIFICATIONS_READ = "notifications.read"
    TASKS_READ = "tasks.read"
    TASKS_WRITE = "tasks.write"
    MESSAGES_WRITE = "messages.write"
    SESSIONS_OPEN = "sessions.open"
    TRIGGERS_WRITE = "triggers.write"
    FILES_READ = "files.read"
    FILES_WRITE = "files.write"
    DEVICES_READ = "devices.read"
    JOBS_SUBMIT = "jobs.submit"
    LIBRARY_READ = "library.read"
    LIBRARY_WRITE = "library.write"
    USAGE_READ = "usage.read"
    IMPORT_RUN = "import.run"
    GROUPS_READ = "groups.read"
    BOTS_READ = "bots.read"
    BOTS_WRITE = "bots.write"
    CONVERSATIONS_READ = "conversations.read"
    EXPERIMENTS_READ = "experiments.read"
    EXPERIMENTS_WRITE = "experiments.write"
    # Documents people are writing in now; library.* reaches only their saved versions.
    DOCUMENTS_READ = "documents.read"
    DOCUMENTS_WRITE = "documents.write"


def grant_scope(pattern: str) -> str:
    """Return the exact scope at the root of a validated grant."""
    base = pattern.removesuffix("/**")
    root, *segments = base.split("/")
    if (
        len(pattern) > 1024
        or _ROOT.fullmatch(root) is None
        or (root.startswith("global:") and root != "global:00000000-0000-0000-0000-000000000000")
        or not all(_SEGMENT.fullmatch(segment) for segment in segments)
    ):
        raise ValueError("Invalid scope path")
    return base


def parse_operation(value: str) -> tuple[GrantOperation, tuple[str, ...]]:
    verb, separator, qualifier = value.partition(":")
    operation = GrantOperation(verb)
    if not separator:
        return operation, ()
    if operation is GrantOperation.RECORDS_WRITE:
        types = tuple(qualifier.split("|"))
        if len(types) <= 16 and all(_RECORD_TYPE.fullmatch(name) for name in types):
            return operation, types
    elif operation is GrantOperation.SESSIONS_OPEN and _BOT.fullmatch(qualifier):
        return operation, (qualifier,)
    raise ValueError("Invalid operation qualifier")


def scope_matches(pattern: str, scope: str) -> bool:
    base = pattern.removesuffix("/**")
    return scope == base or (pattern.endswith("/**") and scope.startswith(base + "/"))


def covers(grant: Grant, scope: str, operation: GrantOperation, qualifier: str | None) -> bool:
    if not scope_matches(grant.scope_pattern, scope):
        return False
    for value in grant.ops:
        try:
            verb, allowed = parse_operation(value)
        except ValueError:
            continue
        if verb is operation and (not allowed or qualifier in allowed):
            return True
    return False
