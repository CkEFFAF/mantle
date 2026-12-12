"""Private spool. Use job IDs exclusively and discard raw inputs as soon as parsing ends."""

import hashlib
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID

from mantle.substrate.imports_protocol import (
    BATCH,
    MAX_FILE,
    SAMPLE,
    Checkpoint,
    Entity,
    ImportErrorCode,
    ImportStats,
    MappingOptions,
    Preview,
    SampleTitle,
)

from .recipes import Archive
from .streams import MAX_EXPANDED

CHUNK = 256 * 1024
MAX_LINE = 16 * 1024 * 1024


def spool(storage: Path, job_id: UUID, kind: str = "upload") -> Path:
    return storage / "imports" / f"{job_id}.{kind}"


def receive(storage: Path, job_id: UUID, stream: BinaryIO) -> str:
    target = spool(storage, job_id)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(
        os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600),
        "wb",
    ) as out:
        while chunk := stream.read(CHUNK):
            size += len(chunk)
            if size > MAX_FILE:
                raise ImportErrorCode("upload_limit")
            out.write(chunk)
            digest.update(chunk)
        if not size:
            raise ImportErrorCode("empty_upload")
    return digest.hexdigest()


def cleanup(storage: Path, job_id: UUID) -> None:
    for kind in ("upload", "prepared"):
        spool(storage, job_id, kind).unlink(missing_ok=True)


def _parts(entity: Entity) -> Iterator[Entity]:
    if entity.kind != "conversation":
        yield entity
        return
    part = 0
    start = 0
    size = 0
    for end, message in enumerate(entity.messages):
        amount = len(message.text.encode())
        if end - start >= 240 or (end > start and size + amount > 32000):
            yield entity.model_copy(
                update={"part": part, "last": False, "messages": entity.messages[start:end]}
            )
            start = end
            part += 1
            size = 0
        size += amount
    yield entity.model_copy(update={"part": part, "messages": entity.messages[start:]})


def prepare(
    storage: Path, job_id: UUID, digest: str, now: datetime, attempt: UUID, model: bool = False
) -> Preview:
    source = spool(storage, job_id)
    with source.open("rb") as reader:
        if hashlib.file_digest(reader, "sha256").hexdigest() != digest:
            raise ImportErrorCode("checksum")
    archive = Archive(source, now)
    seen = set()
    projects = set()
    sample: list[SampleTitle] = []
    first = None
    last = None
    messages = conversations = documents = memories = 0
    target = spool(storage, job_id, "prepared")
    temp = spool(storage, job_id, attempt.hex)
    try:
        # Place conversations first so a sample can pause exactly at a conversation boundary.
        with temp.open("xb") as out, TemporaryFile(dir=target.parent) as extra:
            for item in archive.parse():
                identity = (item.kind, item.original_id)
                if identity in seen:
                    archive.skipped["duplicate_entity"] += 1
                    continue
                seen.add(identity)
                if item.project:
                    projects.add(item.project)
                if len(seen) > 250000 or len(projects) > 500:
                    raise ImportErrorCode("archive_limit")
                dates = [item.at, *(m.created_at for m in item.messages)]
                first = min(dates) if first is None else min(first, min(dates))
                last = max(dates) if last is None else max(last, max(dates))
                if item.kind == "conversation":
                    conversations += 1
                    messages += len(item.messages)
                    if len(sample) < SAMPLE:
                        sample.append(
                            SampleTitle(
                                original_id=item.original_id,
                                title=item.title,
                                project=item.project,
                                at=item.at,
                                messages=len(item.messages),
                            )
                        )
                elif item.kind == "document":
                    documents += 1
                else:
                    memories += 1
                for entry in _parts(item):
                    line = entry.model_dump_json().encode() + b"\n"
                    if len(line) > MAX_LINE or out.tell() + extra.tell() + len(line) > MAX_EXPANDED:
                        raise ImportErrorCode("archive_limit")
                    (out if item.kind == "conversation" else extra).write(line)
            if not seen or not archive.recipe:
                raise ImportErrorCode("empty_archive")
            extra.seek(0)
            while data := extra.read(CHUNK):
                out.write(data)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    # Conservative estimates for text extraction vs. local generation. No network probe.
    estimated = (messages + 999) // 1000 + (conversations + documents + memories + 99) // 100
    if model:
        estimated += max(conversations, (messages + 47) // 48) * 5
    return Preview(
        recipe=archive.recipe,
        first=first,
        last=last,
        projects=sorted(projects),
        sample=sample,
        totals=ImportStats(
            conversations=conversations,
            messages=messages,
            documents=documents,
            memories=memories,
            skipped={k: v for k, v in archive.skipped.items() if v},
        ),
        estimated_seconds=max(1, estimated),
    )


def included(entity: Entity, options: MappingOptions) -> bool:
    return not (
        (entity.kind == "conversation" and entity.original_id in options.exclude)
        or (options.since is not None and entity.at < options.since)
        or (options.until is not None and entity.at >= options.until)
    )


def read_batch(
    storage: Path, current: Checkpoint, model: bool = False
) -> tuple[list[Entity], int, bool]:
    job = current.job
    assert job.options is not None
    limit = SAMPLE - job.stats.conversations if job.status == "sampling" else None
    items: list[Entity] = []
    count = 0
    size = 0
    with spool(storage, job.id, "prepared").open("rb") as data:
        data.seek(current.offset)
        while len(items) < (1 if model else 50) and count < BATCH and size < 180000:
            start = data.tell()
            line = data.readline(MAX_LINE + 1)
            if not line:
                return items, start, True
            if len(line) > MAX_LINE:
                raise ImportErrorCode("archive_limit")
            entry = Entity.model_validate_json(line)
            if limit is not None and entry.kind != "conversation":
                return items, start, True
            if not included(entry, job.options):
                continue
            if items and (count + len(entry.messages) > BATCH or size + len(line) > 200000):
                return items, start, False
            items.append(entry)
            count += len(entry.messages)
            size += len(line)
            if limit is not None and entry.last:
                limit -= 1
                if limit <= 0:
                    return items, data.tell(), True
        return items, data.tell(), False
