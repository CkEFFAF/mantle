"""User-owned archive import contract. Never put archive content or filenames in jobs."""

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mantle.core.tenancy import TenantContext

from .jobs_protocol import JobDraft

type RecipeName = Literal["chatgpt", "claude", "octopus", "mantle"]
type ImportStatus = Literal[
    "uploaded",
    "parsing",
    "preview",
    "sampling",
    "importing",
    "done",
    "cancelled",
    "failed",
    "undoing",
    "undone",
]
type ImportAction = Literal["sample", "confirm", "cancel", "undo"]
type EntityKind = Literal["conversation", "memory", "document"]
type FactKind = Literal["profile", "preference", "decision", "fact", "todo"]
PARSE = "import.parse"
WRITE = "import.write"
UNDO = "import.undo"
MAX_FILE = 2 * 1024**3
SAMPLE = 20
BATCH = 500


class ImportErrorCode(ValueError):
    """Stable user-facing failure code, without input content."""


class InvalidTransition(Exception):
    pass


class ImportNotFound(Exception):
    pass


class ImportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)


class MappingOptions(ImportModel):
    projects: dict[str, str] = Field(default_factory=dict, max_length=500)
    exclude: list[str] = Field(default_factory=list, max_length=10000)
    since: datetime | None = None
    until: datetime | None = None


class ArchiveMessage(ImportModel):
    original_id: str
    role: Literal["user", "assistant"]
    text: str = Field(repr=False)
    created_at: datetime
    parent: str | None = None
    attachments: list[str] = Field(default_factory=list, repr=False)


class Entity(ImportModel):
    kind: EntityKind
    original_id: str
    title: str = Field(repr=False)
    project: str | None = None
    at: datetime
    messages: list[ArchiveMessage] = Field(default_factory=list, repr=False)
    text: str = Field(default="", repr=False)
    fact_kind: FactKind = "preference"
    # Each continuation writes at most 500 messages in one transaction.
    part: int = 0
    last: bool = True


class SampleTitle(ImportModel):
    original_id: str
    title: str = Field(repr=False)
    project: str | None
    at: datetime
    messages: int


class ImportStats(ImportModel):
    conversations: int = 0
    messages: int = 0
    documents: int = 0
    memories: int = 0
    episodes: int = 0
    skipped: dict[str, int] = Field(default_factory=dict)
    extractive: int = 0


class Preview(ImportModel):
    recipe: RecipeName
    totals: ImportStats
    first: datetime | None
    last: datetime | None
    sample: list[SampleTitle] = Field(repr=False)
    projects: list[str]
    estimated_seconds: int


class ImportJob(ImportModel):
    id: UUID
    status: ImportStatus
    version: int
    created_at: datetime
    updated_at: datetime
    preview: Preview | None = Field(default=None, repr=False)
    options: MappingOptions | None = Field(default=None, repr=False)
    stats: ImportStats = Field(default_factory=ImportStats)
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class Checkpoint:
    job: ImportJob
    digest: str = field(repr=False)
    offset: int = 0


@dataclass(frozen=True, slots=True)
class Topic:
    first: int
    last: int
    title: str = field(repr=False)
    summary: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Fact:
    kind: FactKind
    text: str = field(repr=False)
    at: datetime
    original_id: str
    expired: bool = False


@dataclass(frozen=True, slots=True)
class Prepared:
    entity: Entity
    topics: tuple[Topic, ...] = ()
    facts: tuple[Fact, ...] = ()
    extractive: bool = False


def requested(
    current: ImportJob, action: ImportAction, options: MappingOptions | None
) -> ImportStatus:
    if action == "cancel" and current.status in (
        "uploaded",
        "parsing",
        "preview",
        "sampling",
        "importing",
    ):
        return "cancelled"
    if action == "undo" and current.status in ("done", "failed", "cancelled", "preview", "undoing"):
        return "undoing"
    if current.status == "preview" and (current.options is None or current.options == options):
        if action == "confirm":
            return "importing"
        if action == "sample" and current.options is None:
            return "sampling"
    raise InvalidTransition


def scheduled(owner: UUID, job: ImportJob, now: datetime) -> JobDraft | None:
    if job.status in ("uploaded", "parsing"):
        kind = PARSE
    elif job.status in ("sampling", "importing"):
        kind = WRITE
    elif job.status in ("undoing", "cancelled", "failed", "done", "undone"):
        kind = UNDO
    else:
        return None
    return JobDraft(
        "background",
        kind,
        now,
        f"{kind}:{owner}:{job.id}:{job.version}",
        owner,
        {"import_id": str(job.id), "version": str(job.version)},
    )


class ReviewKey(ImportModel):
    original_id: str = Field(pattern=r"^atom-[0-9a-f]{64}$")
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReviewRequest(ImportModel):
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidates: list[ReviewKey] = Field(max_length=20)

    def for_job(self, current: Checkpoint) -> dict[str, str]:
        job = current.job
        found = {item.original_id: item.content_sha256 for item in self.candidates}
        if (
            job.status != "done"
            or not job.preview
            or job.preview.recipe != "octopus"
            or current.digest != self.source_sha256
            or len(found) != len(self.candidates)
        ):
            raise InvalidTransition
        return found


class ReviewMemory(ImportModel):
    original_id: str
    memory_id: UUID
    content: str = Field(repr=False)
    version: int

    def matches(self, keys: dict[str, str]) -> bool:
        return keys.get(self.original_id) == hashlib.sha256(self.content.encode()).hexdigest()


class ImportStore(Protocol):
    async def review(
        self, ctx: TenantContext, job_id: UUID, request: ReviewRequest, now: datetime
    ) -> list[ReviewMemory]: ...
    async def create(
        self, ctx: TenantContext, job_id: UUID, digest: str, now: datetime
    ) -> ImportJob: ...
    async def recent(self, ctx: TenantContext) -> list[ImportJob]: ...
    async def get(self, ctx: TenantContext, job_id: UUID) -> Checkpoint: ...
    async def change(
        self,
        ctx: TenantContext,
        job_id: UUID,
        version: int,
        action: ImportAction,
        options: MappingOptions | None,
        now: datetime,
    ) -> ImportJob: ...
    async def parsed(
        self, ctx: TenantContext, job_id: UUID, version: int, preview: Preview, now: datetime
    ) -> None: ...
    async def apply(
        self,
        ctx: TenantContext,
        job_id: UUID,
        version: int,
        items: list[Prepared],
        offset: int,
        finished: bool,
        now: datetime,
    ) -> None: ...
    async def fail(
        self, ctx: TenantContext, job_id: UUID, version: int, code: str, now: datetime
    ) -> None: ...
    async def undo_batch(
        self, ctx: TenantContext, job_id: UUID, version: int, now: datetime
    ) -> None: ...


def next_step(
    job: ImportJob,
    version: int,
    action: ImportAction,
    options: MappingOptions | None,
    now: datetime,
) -> ImportJob:
    if version != job.version:
        raise InvalidTransition
    if action in ("sample", "confirm"):
        options = options or MappingOptions()
        if job.preview is None or not set(options.projects).issubset(job.preview.projects):
            raise InvalidTransition
    status = requested(job, action, options)
    if status in ("cancelled", "undoing"):
        options = None
    return job.model_copy(
        update={
            "status": status,
            "options": options,
            "version": version + 1,
            "updated_at": now,
            "preview": None if status in ("cancelled", "undoing") else job.preview,
        }
    )


def parsed_job(job: ImportJob, preview: Preview, now: datetime) -> ImportJob:
    if job.status not in ("uploaded", "parsing"):
        raise InvalidTransition
    return job.model_copy(
        update={
            "status": "preview",
            "version": job.version + 1,
            "preview": preview,
            "stats": ImportStats(skipped=preview.totals.skipped),
            "updated_at": now,
        }
    )


def applied_job(
    job: ImportJob, items: list[Prepared], new_memories: int, done: bool, now: datetime
) -> ImportJob:
    if job.status not in ("sampling", "importing"):
        raise InvalidTransition
    prior = job.stats
    stats = ImportStats(
        conversations=prior.conversations
        + sum(i.entity.kind == "conversation" and i.entity.last for i in items),
        messages=prior.messages + sum(len(i.entity.messages) for i in items),
        episodes=prior.episodes + sum(len(i.topics) for i in items),
        memories=prior.memories + new_memories,
        documents=prior.documents + sum(i.entity.kind == "document" for i in items),
        extractive=prior.extractive + sum(i.extractive for i in items),
        skipped=prior.skipped,
    )
    status: ImportStatus = job.status
    if done:
        status = "preview" if job.status == "sampling" else "done"
    return job.model_copy(
        update={"stats": stats, "status": status, "version": job.version + 1, "updated_at": now}
    )
