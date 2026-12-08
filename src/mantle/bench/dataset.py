from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source


@dataclass(frozen=True, slots=True)
class DatasetSize:
    users: int
    projects_per_user: int
    memory_per_user: int


SIZES = {
    "smoke": DatasetSize(users=2, projects_per_user=2, memory_per_user=10),
    "reference": DatasetSize(users=20, projects_per_user=10, memory_per_user=100_000),
}


def generate(size: DatasetSize) -> Iterator[dict[str, str]]:
    """Stream deterministic fixtures with a stable clock and ID sequence."""
    ids = UUID7Source(clock=FakeClock(datetime(2026, 1, 1, tzinfo=UTC)), randbits=lambda _: 0)
    for user_index in range(1, size.users + 1):
        user_id = str(ids())
        username = f"bench-user-{user_index}"
        yield {
            "type": "user",
            "id": user_id,
            "username": username,
            "email": f"{username}@benchmark.invalid",
        }
        root_id = f"user:{user_id}"
        owner = {"owner_kind": "user", "owner_id": user_id}
        yield {"type": "scope", "id": root_id, "kind": "user", **owner}
        project_ids = []
        for project_index in range(1, size.projects_per_user + 1):
            scope_id = f"{root_id}/project:benchmark-{project_index}"
            project_ids.append(scope_id)
            yield {
                "type": "scope",
                "id": scope_id,
                "kind": "project",
                "parent_id": root_id,
                "title": f"Benchmark project {project_index}",
                **owner,
            }
        for item_index in range(size.memory_per_user):
            scope_id = project_ids[item_index % len(project_ids)] if project_ids else root_id
            yield {
                "type": "memory_item",
                "id": str(ids()),
                "scope_id": scope_id,
                "text": f"Benchmark memory {item_index + 1} for {username} · 基准记忆",
                **owner,
            }
