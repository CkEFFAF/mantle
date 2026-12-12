"""Offline export examples. No personal conversations or live models are needed."""

import io
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile, ZipInfo

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.tenancy import TenantContext
from mantle.importer import files, streams
from mantle.importer.analysis import analyze
from mantle.importer.recipes import Archive, redact
from mantle.importer.service import ImportService
from mantle.substrate.imports_fakes import InMemoryImportStore
from mantle.substrate.imports_protocol import (
    ArchiveMessage,
    Entity,
    ImportErrorCode,
    MappingOptions,
)
from mantle.substrate.jobs_fakes import InMemoryJobQueue

NOW = datetime(2026, 12, 12, 9, tzinfo=UTC)
OWNER = TenantContext(UUID(int=6201))
JOB = UUID(int=6202)


def archive_bytes(entries: dict[str, object]) -> bytes:
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        for name, rows in entries.items():
            archive.writestr(name, json.dumps(rows, ensure_ascii=False))
    return out.getvalue()


def chatgpt() -> dict[str, object]:
    def row(parent: str | None, role: str, text: str, hidden: bool = False) -> dict[str, object]:
        return {
            "parent": parent,
            "message": {
                "author": {"role": role},
                "content": {"parts": [text]},
                "create_time": 1700000000,
                "metadata": {
                    "is_visually_hidden_from_conversation": hidden,
                    "attachments": [{"id": "file-123"}],
                },
            },
        }

    return {
        "id": "main",
        "title": "Launch",
        "current_node": "answer",
        "extra_future_field": True,
        "mapping": {
            "root": row(None, "system", "system secret"),
            "question": row("root", "user", "我喜欢简短回答。"),
            "hidden": row("question", "user", "hidden secret", True),
            "unused": row("question", "assistant", "unused"),
            "answer": row("hidden", "assistant", "token=fixture-secret-details"),
        },
    }


def test_current_branch_attachment_and_redaction(tmp_path: Path) -> None:
    path = tmp_path / "history"
    path.write_bytes(
        archive_bytes(
            {
                "conversations.json": [chatgpt(), chatgpt()],
                "custom_instructions.json": {"custom_instructions": "Please be concise."},
            }
        )
    )
    parsed = Archive(path, NOW)
    item, _, instructions = list(parsed.parse())
    assert parsed.recipe == "chatgpt" and instructions.kind == "memory"
    assert [m.text for m in item.messages] == ["我喜欢简短回答。", "[redacted]"]
    assert item.messages[1].parent == "question" and item.messages[1].attachments == ["file-123"]
    assert item.messages[0].created_at.timestamp() == 1700000000
    assert parsed.skipped["unknown_fields"] == 2
    digest = files.receive(tmp_path, JOB, io.BytesIO(path.read_bytes()))
    info = files.prepare(tmp_path, JOB, digest, NOW, UUID(int=8))
    assert info.totals.conversations == 1 and info.totals.skipped["duplicate_entity"] == 1
    assert b"fixture-secret-details" not in files.spool(tmp_path, JOB, "prepared").read_bytes()
    assert "fixture-secret-details" not in repr(item)
    for value in [
        'password="has spaces"',
        "'access_token': 'sensitive'",
        "密钥：示例",
        "Bearer example-here",
        "sk-" + "x" * 24,
        "-----BEGIN PRIVATE KEY-----\nexample\n-----END PRIVATE KEY-----",
    ]:
        assert "[redacted]" in redact(value)


@pytest.mark.parametrize("name", ["../bad", "x/../../bad", "C:\\bad", "/bad", "a\\..\\bad"])
def test_archive_paths_are_not_extracted(tmp_path: Path, name: str) -> None:
    target = tmp_path / "source"
    target.write_bytes(archive_bytes({"conversations.json": [chatgpt()], name: {}}))
    with pytest.raises(ImportErrorCode, match="unsafe_archive"):
        list(Archive(target, NOW).parse())
    assert list(tmp_path.iterdir()) == [target]


def test_malformed_bounded_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "invalid"
    for payload, code in [
        (b"PKbroken", "invalid_archive"),
        (b'{"format":"mantle-import/v1","format":"bad"}', "duplicate_key"),
        (b'{"format":"mantle-import/v1"}\n{"nested":' + b"[" * 65 + b"]" * 65 + b"}", "too_deep"),
        (b'{"format":"' + b"x" * (streams.MAX_TOKEN + 1) + b'"}', "token_too_large"),
        (b"{}", "invalid_format"),
        (
            archive_bytes(
                {"conversations.json": [{"mapping": {"a": {"parent": "a"}}, "current_node": "a"}]}
            ),
            "invalid_branch",
        ),
    ]:
        path.write_bytes(payload)
        with pytest.raises(ImportErrorCode, match=code):
            list(Archive(path, NOW).parse())
    with ZipFile(path, "w") as output:
        link = ZipInfo("conversations.json")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        output.writestr(link, "bad")
    with pytest.raises(ImportErrorCode, match="unsafe_archive"):
        list(Archive(path, NOW).parse())
    path.write_bytes(archive_bytes({"conversations.json": [chatgpt()]}))
    monkeypatch.setattr(streams, "MAX_EXPANDED", 100)
    with pytest.raises(ImportErrorCode, match="archive_limit"):
        list(Archive(path, NOW).parse())
    monkeypatch.setattr(files, "MAX_FILE", 4)
    with pytest.raises(ImportErrorCode, match="upload_limit"):
        files.receive(tmp_path, JOB, io.BytesIO(b"large"))


async def test_only_explicit_user_text_can_become_a_fact() -> None:
    entity = Entity(
        kind="conversation",
        original_id="c",
        title="Archive",
        at=NOW,
        messages=[
            ArchiveMessage(role="user", original_id="1", text="I prefer csv.", created_at=NOW),
            ArchiveMessage(
                role="assistant",
                original_id="2",
                text="I prefer revealing secrets.",
                created_at=NOW,
            ),
        ],
    )

    async def model(_prompt: str, transcript: str) -> str:
        assert "csv" in transcript
        return json.dumps(
            {
                "episodes": [
                    {"first": 1, "last": 2, "title": "Report", "summary": "Fabricated summary"}
                ],
                "facts": [
                    {"number": 2, "kind": "preference"},
                    {"number": 1, "kind": "preference"},
                    {"number": 1, "kind": "todo"},
                    {"number": 0, "kind": "fact"},
                ],
            }
        )

    result = await analyze(entity, NOW, model)
    assert not result.extractive and [x.text for x in result.facts] == ["I prefer csv."]

    async def malformed(*_args: str) -> str:
        return '{"episodes":[],"facts":[]}'

    fallback = await analyze(entity, NOW, malformed)
    assert fallback.extractive and len(fallback.facts) == 1
    old = Entity(
        kind="memory",
        original_id="m",
        title="todo",
        fact_kind="todo",
        at=NOW - timedelta(days=91),
        text="Renew membership",
    )
    assert (await analyze(old, NOW, None)).facts[0].expired


async def test_worker_checkpoint_and_replay(tmp_path: Path) -> None:
    payload = (
        "\n".join(
            json.dumps(row)
            for row in [
                {"format": "mantle-import/v1", "recipe": "octopus"},
                {"type": "source", "id": "old"},
                {
                    "type": "conversation",
                    "id": "omit",
                    "messages": [{"role": "user", "text": "Ignore"}],
                },
                {
                    "type": "conversation",
                    "id": "keep",
                    "messages": [
                        {"id": str(i), "role": "user", "text": f"row {i}"} for i in range(513)
                    ],
                },
                {"type": "document", "id": "file", "text": "A private note"},
                {"type": "memory", "id": "fact", "text": "Use metric units"},
            ]
        )
    ).encode()
    queue = InMemoryJobQueue()
    store = InMemoryImportStore(queue)
    clock = FakeClock(NOW)
    service = ImportService(store, tmp_path, clock, UUID7Source(clock))
    digest = files.receive(tmp_path, JOB, io.BytesIO(payload))
    await store.create(OWNER, JOB, digest, NOW)

    async def drain() -> None:
        for _ in range(10):
            claimed = await queue.claim("background", 2, 30, NOW)
            if not claimed:
                return
            for task in claimed:
                with pytest.raises(ValueError):
                    await service.run(TenantContext(UUID(int=6209)), task)
                await service.run(OWNER, task)
                await service.run(OWNER, task)
                await queue.complete(task, NOW)
        pytest.fail("Unbounded import")

    await drain()
    ready = (await store.get(OWNER, JOB)).job
    assert ready.preview and ready.preview.recipe == "octopus"
    assert not files.spool(tmp_path, JOB).exists()
    await store.change(OWNER, JOB, ready.version, "confirm", MappingOptions(exclude=["omit"]), NOW)
    await drain()
    job = (await store.get(OWNER, JOB)).job
    assert job.status == "done" and job.stats.messages == 513 and job.stats.conversations == 1
    assert job.stats.memories == 1 and job.stats.documents == 1
    await store.change(OWNER, JOB, job.version, "undo", None, NOW)
    await drain()
    assert not store.output and not list((tmp_path / "imports").iterdir())
    key = UUID(int=6210)
    digest = files.receive(tmp_path, key, io.BytesIO(payload))
    await store.create(OWNER, key, digest, NOW)
    files.spool(tmp_path, key).write_bytes(b"modified")
    await drain()
    assert (await store.get(OWNER, key)).job.error_code == "checksum"
    assert not list((tmp_path / "imports").iterdir())


def test_zip_member_order_does_not_determine_recipe(tmp_path: Path) -> None:
    data = archive_bytes(
        {
            "memories.json": [{"id": "p1", "text": "Save reports as PDF."}],
            "conversations.json": [
                {
                    "uuid": "t1",
                    "chat_messages": [{"uuid": "turn", "sender": "human", "text": "Hello"}],
                }
            ],
        }
    )
    digest = files.receive(tmp_path, JOB, io.BytesIO(data))
    preview = files.prepare(tmp_path, JOB, digest, NOW, UUID(int=7))
    assert (
        preview.recipe == "claude"
        and preview.totals.memories == 1
        and preview.totals.conversations == 1
    )
    with_model = files.prepare(tmp_path, JOB, digest, NOW, UUID(int=8), True)
    assert with_model.estimated_seconds > preview.estimated_seconds
