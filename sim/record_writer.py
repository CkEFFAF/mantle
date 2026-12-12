"""Record the public bilingual fixture with a local JSON model, without exposing labels."""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from mantle_protocol.model_completion import LocalCompletionRequest
from pydantic import BaseModel, ConfigDict

from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, derive, origin
from mantle.evals.writer import WriterCase, read_writer_cases
from mantle.memory.writer import _transcript, parse_proposals, writer_prompt
from mantle.models.local_completion import LocalCandidate, LocalCompletion
from mantle.substrate.episodes_protocol import Episode, EpisodeEvidence
from mantle.substrate.memory_protocol import MemoryItem, MemoryTier
from mantle.substrate.protocol import Owner

CASES = Path(__file__).resolve().parents[1] / "tests/fixtures/memory/writer-cases.jsonl"
LEVELS: dict[MemoryTier, TrustLevel] = {
    "confirmed": "trusted",
    "observed": "internal",
    "tentative": "untrusted",
}


def fixture_id(label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"mantle-writer-eval:{label}")


class Recording(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: str
    request_sha256: str
    raw: str
    # A reviewer fills this in for actual writes. The key is the exact persisted text.
    meanings: dict[str, str] = {}


@dataclass(frozen=True)
class Snapshot:
    episode: Episode
    turns: tuple[EpisodeEvidence, ...]
    items: tuple[MemoryItem, ...]
    scopes: dict[str, str]
    labels: dict[UUID, str]

    def candidates(self) -> tuple[MemoryItem, ...]:
        return tuple(
            item
            for item in self.items
            if item.scope_id == self.episode.scope_id
            and (item.valid_until is None or item.valid_until > self.episode.created_at)
        )


def snapshot(case: WriterCase) -> Snapshot:
    at = case.as_of
    owner = Owner.user(fixture_id(case.id))
    personal = f"user:{owner.id}"
    project = f"{personal}/project:fixture"
    scopes = {
        "personal": personal,
        "project": project,
        "task": f"{project}/task:fixture",
        "bot": f"{personal}/agent:fixture",
    }
    message_ids = tuple(fixture_id(f"{case.id}:turn:{i}") for i in range(len(case.turns)))
    turns = tuple(
        EpisodeEvidence(
            message_ids[i],
            turn.role,
            turn.text,
            at - timedelta(seconds=len(case.turns) - i),
            turn.trust,
        )
        for i, turn in enumerate(case.turns)
    )
    episode_id = fixture_id(f"{case.id}:episode")
    episode = Episode(
        episode_id,
        owner,
        scopes[case.scope],
        case.source_kind,
        fixture_id(f"{case.id}:source"),
        turns[0].at,
        turns[-1].at,
        "Conversation",
        "Review this completed conversation.",
        message_ids,
        derive(("internal", *(row.trust for row in turns))),
        origin("provider", f"episode:{episode_id}"),
        "active",
        None,
        at,
        at,
    )
    old_at = at - timedelta(days=7)
    labels = {fixture_id(f"{case.id}:memory:{item.id}"): item.id for item in case.existing}
    items = tuple(
        MemoryItem(
            fixture_id(f"{case.id}:memory:{item.id}"),
            owner,
            scopes[item.scope],
            item.kind,
            item.text,
            None,
            0.5,
            1.0,
            LEVELS[item.tier],
            origin("user", personal)
            if item.tier == "confirmed"
            else origin("provider", "run:fixture"),
            "active",
            None,
            None,
            item.valid_until,
            None,
            0,
            0,
            1,
            old_at,
            old_at,
            tier=item.tier,
            statement_at=old_at,
        )
        for item in case.existing
    )
    return Snapshot(episode, turns, items, scopes, labels)


def request(instructions: str, payload: str) -> LocalCompletionRequest:
    return LocalCompletionRequest.model_validate(
        {
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": payload},
            ],
            "response_format": "json_object",
            "max_output_tokens": 4096,
        }
    )


def fingerprint(call: LocalCompletionRequest) -> str:
    return sha256(call.model_dump_json().encode()).hexdigest()


async def _no_devices(ctx: TenantContext, run_id: UUID | None) -> list[LocalCandidate]:
    return []


async def record(url: str, model: str, destination: Path) -> None:
    engine = LocalCompletion(_no_devices, cpu_url=url, cpu_model=model)
    cases = read_writer_cases(CASES)
    with destination.open("x", encoding="utf-8") as output:
        for case in cases:
            sample = snapshot(case)
            rows, retained = _transcript(sample.turns)
            candidates = sample.candidates()
            instructions, payload, _ = writer_prompt(sample.episode, rows, candidates)
            call = request(instructions, payload)
            ctx = TenantContext(sample.episode.owner.id)
            local = await engine.candidates(ctx, None)
            reply = await local[0].invoke(call)
            entry = Recording(id=case.id, request_sha256=fingerprint(call), raw=reply.content)
            output.write(entry.model_dump_json() + "\n")
            output.flush()
            parse_proposals(reply.content, retained, candidates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", required=True, type=Path)
    options = parser.parse_args()
    asyncio.run(record(options.url, options.model, options.output))
