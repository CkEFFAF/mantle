"""Read the active atoms of private Octop agents from octop-memory 1.0 PostgreSQL."""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg

from mantle.substrate.imports_protocol import ImportErrorCode

from .recipes import redact
from .streams import Raw

# The backend lowercases and replaces punctuation. Check uniqueness *before* applying
# the owner filter. Otherwise another account's "bot_a" could alias "Bot-A".
_NAMESPACES = """
    WITH names AS (
        SELECT agent_id,user_id,is_shared,nullif(config_json, '')::jsonb #> '{memory,backend}' AS backend,
               'agent_' || regexp_replace(lower(agent_id COLLATE "C"),'[^a-z0-9_]','_','g') AS ns
        FROM public.agents
    ), checked AS (
        SELECT *,count(*) OVER (PARTITION BY ns) AS copies,
               bool_and(octet_length(agent_id)=char_length(agent_id)) OVER () AS ascii_ids FROM names
    )
    SELECT agent_id,ns,copies,is_shared,ascii_ids, CASE
             WHEN backend IS NULL OR backend='null'::jsonb THEN 'shared'
             WHEN lower(trim(backend->>'type'))='postgres' THEN
                CASE WHEN coalesce(backend->>'use_control_plane_dsn','false')='true'
                           OR coalesce(backend->>'dsn','')='' THEN 'shared' ELSE 'separate' END
             ELSE 'other'
           END AS location
    FROM checked WHERE user_id=%s ORDER BY agent_id
"""

_LINKS = """
    SELECT DISTINCT namespace,thread_id FROM octop_memory.raw_events
    WHERE namespace=ANY(%s::text[]) AND thread_id IS NOT NULL AND thread_id<>''
"""
_OWNED_LINKS = """
    SELECT thread_id,agent_id FROM public.threads
    WHERE user_id=%s AND thread_id=ANY(%s::text[])
"""


# Return no journal text, raw events, vector data, superseded facts or private attributes.
# A user promoting an automatically generated candidate is not a handwritten assertion.
_ATOMS = """
    SELECT a.namespace,a.id,a.occurred_at,a.created_at,
           CASE WHEN octet_length(a.assertion)<=16000 THEN a.assertion END AS assertion,
           c.candidate_type, proof.action
    FROM octop_memory.atoms a
    LEFT JOIN octop_memory.candidates c ON c.namespace=a.namespace AND c.id=a.candidate_id
    LEFT JOIN LATERAL (
        SELECT CASE WHEN count(*)=1 THEN min(
            CASE WHEN j.actor='user' AND j.target_entity_id=a.entity_id
                   AND j.timestamp=a.created_at AND j.after->>'assertion'=a.assertion
                   AND ((j.action='create' AND j.target_candidate_id=c.id
                        AND c.extractor_version='manual/v1' AND c.decided_by='user'
                        AND c.status='promoted' AND c.assertion=a.assertion)
                       OR (j.action='user_edit' AND j.after->>'atom_id'=a.id
                            AND EXISTS (
                                SELECT 1 FROM octop_memory.atoms old
                                WHERE old.namespace=a.namespace AND old.entity_id=a.entity_id
                                  AND old.id=j.before->>'atom_id' AND old.id<>a.id
                                  AND old.superseded_by=a.id
                            )))
                 THEN j.action END) END AS action
        FROM octop_memory.journal j
        WHERE j.namespace=a.namespace AND j.target_atom_id=a.id AND j.action IN ('create','user_edit')
    ) proof ON true
    WHERE a.namespace=ANY(%s::text[]) AND a.deprecated_at IS NULL AND a.superseded_by IS NULL
    ORDER BY a.namespace,a.id
"""
_KINDS = {"Preference": "preference", "Task": "todo", "Decision": "decision"}


@dataclass
class Snapshot:
    conversations: int = 0
    messages: int = 0
    documents: int = 0
    namespaces: int = 0
    shared_skipped: int = 0
    other_store: int = 0
    memories: int = 0
    redacted: int = 0
    invalid: int = 0
    manual: list[dict[str, str]] = field(default_factory=list, repr=False)

    def report(self, digest: str, source: str | None) -> Raw:
        return {
            "format": "mantle-octopus-review/v1",
            "source_sha256": digest,
            "memory_source": source,
            "conversations": self.conversations,
            "messages": self.messages,
            "documents": self.documents,
            "namespaces": self.namespaces,
            "shared_skipped": self.shared_skipped,
            "other_store": self.other_store,
            "memories": self.memories,
            "redacted": self.redacted,
            "invalid": self.invalid,
            "manual": self.manual,
        }


def namespaces(
    conn: psycopg.Connection[dict[str, Any]],
    owner: int,
    agents: tuple[str, ...],
    stats: Snapshot,
    source: str,
) -> dict[str, str]:
    requested = set(agents)
    names: dict[str, str] = {}
    for row in conn.execute(_NAMESPACES, (owner,)):
        key = row["agent_id"]
        if agents and key not in requested:
            continue
        if row["is_shared"] != 0:
            stats.shared_skipped += 1
            continue
        if row["location"] != source:
            stats.other_store += 1
            continue
        name = re.sub(r"[^a-z0-9_]", "_", f"agent_{key}".lower())
        if (
            not row["ascii_ids"]
            or not re.fullmatch(r"[A-Za-z0-9_-]+", key)
            or row["ns"] != name
            or row["copies"] != 1
            or len(names) >= 10000
        ):
            raise ImportErrorCode("ambiguous_namespace")
        names[name] = key
    if not names or (agents and len(names) != len(agents)):
        raise ImportErrorCode("missing_private_agent")
    stats.namespaces = len(names)
    return names


def verify_links(
    control: psycopg.Connection[dict[str, Any]],
    source: psycopg.Connection[dict[str, Any]],
    owner: int,
    names: dict[str, str],
) -> None:
    """Refuse a second instance with matching names but unrelated or mixed histories."""
    linked: set[str] = set()
    with source.cursor(name="mantle_namespace_links") as rows:
        rows.execute(_LINKS, (list(names),))
        while batch := rows.fetchmany(500):
            owned = {
                r["thread_id"]: r["agent_id"]
                for r in control.execute(_OWNED_LINKS, (owner, [row["thread_id"] for row in batch]))
            }
            for row in batch:
                name = row["namespace"]
                if owned.get(row["thread_id"]) != names[name]:
                    raise ImportErrorCode("foreign_memory_source")
                linked.add(name)
    if linked != set(names):
        raise ImportErrorCode("unverified_memory_source")


def _memory(row: Raw, stats: Snapshot) -> Raw | None:
    text = row["assertion"]
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        stats.invalid += 1
        return None
    if redact(text) != text or "[redacted]" in text:
        stats.redacted += 1
        return None
    text = text.strip()
    action = row["action"]
    # A correction is a new statement. Keep the original occurrence for automatic memories.
    at = row["created_at"] if action == "user_edit" else row["occurred_at"]
    if not isinstance(at, datetime) or not at.tzinfo or not row["id"]:
        raise ImportErrorCode("invalid_atom")
    namespace, atom = row["namespace"], row["id"]
    key = "atom-" + hashlib.sha256(f"{namespace}\x00{atom}".encode()).hexdigest()
    if action in ("create", "user_edit"):
        stats.manual.append(
            {
                "original_id": key,
                "action": str(action),
                "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
    stats.memories += 1
    return {
        "type": "memory",
        "id": key,
        "text": text,
        "at": at.astimezone(UTC).isoformat(),
        "fact_kind": _KINDS.get(str(row["candidate_type"]), "fact"),
    }


def memories(
    conn: psycopg.Connection[dict[str, Any]], names: list[str], stats: Snapshot
) -> Iterator[Raw]:
    with conn.cursor(name="mantle_atoms") as stream:
        stream.itersize = 64
        stream.execute(_ATOMS, (names,))
        for row in stream:
            if stats.memories >= 250000:
                raise ImportErrorCode("archive_limit")
            if item := _memory(row, stats):
                yield item
