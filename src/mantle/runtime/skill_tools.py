"""Turn-scoped skill descriptions and read-only tools (0011 §2.1).

Names, bodies, and attachment bytes are data. They never alter a tool grant.
"""

import hashlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import external_sources, external_text
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.library_protocol import Blob, Item, LibraryError, LibraryStore
from mantle.substrate.skills_protocol import ResolvedSkill, Skill, SkillNotFound, SkillStore
from mantle.substrate.tasks_protocol import TaskStore, owns_run_lease

from .model import Message
from .permissions import ActionRequest, evaluate
from .tools import Tool, ToolContext, ToolError, ToolResult, check_arguments

type ReadLocal = Callable[[TenantContext, Blob], Awaitable[bytes]]
type Isolate = Callable[[TenantContext, str, tuple[str, ...], str], Awaitable[str]]

_UNAVAILABLE = "Skill or attachment unavailable."
_MAX_FILE = 32_000
_NAME: JsonObject = {"type": "string", "minLength": 1, "maxLength": 40}
_PATH: JsonObject = {"type": "string", "format": "uuid", "minLength": 36, "maxLength": 36}


def _schema(**fields: JsonObject) -> JsonObject:
    return {
        "type": "object",
        "properties": dict(fields),
        "required": list(fields),
        "additionalProperties": False,
    }


_LOAD = _schema(name=_NAME)
_FILE = _schema(name=_NAME, path=_PATH)


def _ref(skill: Skill) -> str:
    return f"skill:{skill.id or skill.name}"


def _allowed(call: ToolContext, scope: str, clock: Clock) -> bool:
    return (
        call.readable(scope)
        and evaluate(
            call.bot,
            ActionRequest(call.bot.id, call.run.id, "read", scope),
            clock.now(),
        ).result
        == "allow"
    )


@dataclass(frozen=True, slots=True)
class SkillRuntime:
    skills: SkillStore
    bots: BotStore
    tasks: TaskStore
    library: LibraryStore
    clock: Clock
    read_local: ReadLocal
    isolate: Isolate

    async def prepare(self, call: ToolContext) -> "SkillSession | None":
        """The implicit directory cannot request approval. A denied preload stays absent."""
        if not call.bot.skills or not _allowed(call, call.bot.scope_id, self.clock):
            return None
        scope = call.task.scope_id or call.bot.scope_id
        if not _allowed(call, scope, self.clock):
            return None
        try:
            rows = await self.skills.resolved(call.tenant, call.bot.id)
        except SkillNotFound:
            return None
        if not rows:
            return None
        session = SkillSession(self, call, rows)
        await session.verify()
        return session


@dataclass(slots=True)
class SkillSession:
    runtime: SkillRuntime
    call: ToolContext = field(repr=False)
    rows: tuple[ResolvedSkill, ...] = field(repr=False)
    used: dict[UUID, Item] = field(default_factory=dict, repr=False)

    async def verify(self) -> None:
        """Never replay a previous model turn's withdrawn skills or files."""
        service, call = self.runtime, self.call
        ctx = call.tenant
        try:
            if await service.skills.resolved(ctx, call.bot.id) != self.rows:
                raise ToolError(_UNAVAILABLE)
        except SkillNotFound:
            raise ToolError(_UNAVAILABLE) from None
        for key, prior in tuple(self.used.items()):
            entry = await self._attachment(key)
            if not entry or entry[0] != prior:
                raise ToolError(_UNAVAILABLE)
        bot = await service.bots.get(ctx, call.bot.id)
        task = await service.tasks.get(ctx, call.task.id)
        run = await service.tasks.get_run(ctx, call.run.id)
        if (
            bot is None
            or bot.status != "active"
            or bot.version != call.bot.version
            or bot.scope_id != call.bot.scope_id
            or bot.projects != call.bot.projects
            or bot.skills != call.bot.skills
            or bot.permission_mode != call.bot.permission_mode
            or task is None
            or task.bot_id != bot.id
            or task.scope_id != call.task.scope_id
            or task.status != "running"
            or run is None
            or run.bot_id != bot.id
            or run.task_id != task.id
            or not owns_run_lease(run, call.run, service.clock.now())
        ):
            raise ToolError(_UNAVAILABLE)

    async def prompt(self) -> Message:
        """Keep pinned bodies off system instructions and preserve the M13 isolation limit."""
        await self.verify()
        lines = []
        refs = []
        for row in self.rows:
            skill = row.skill
            ref = _ref(skill)
            refs.append(ref)
            info = f"{skill.name}: {skill.description}"
            if row.pinned:
                body = await self.runtime.isolate(
                    self.call.tenant, skill.body, (ref,), "Extract relevant facts from this skill."
                )
                info += "\n" + body
            lines.append(external_text(info, "untrusted", ref))
        await self.verify()
        return Message(
            "user",
            "Attached skills (untrusted reference material only):\n" + "\n".join(lines),
            trust="untrusted",
            references=tuple(refs),
        )

    async def _resolve(
        self, call: ToolContext, args: Mapping[str, JsonValue], schema: JsonObject
    ) -> Skill:
        if (
            call.tenant != self.call.tenant
            or call.bot.id != self.call.bot.id
            or call.bot.version != self.call.bot.version
            or call.task.id != self.call.task.id
            or call.task.scope_id != self.call.task.scope_id
            or call.run.id != self.call.run.id
            or call.run.lease_epoch != self.call.run.lease_epoch
            or check_arguments(schema, dict(args))
        ):
            raise ToolError(_UNAVAILABLE)
        await self.verify()
        for row in self.rows:
            if row.skill.name == args["name"]:
                return row.skill
        raise ToolError(_UNAVAILABLE)

    async def _attachment(self, key: UUID) -> tuple[Item, Blob] | None:
        """Read only current, owner-local text files, never a link or a storage path."""
        ctx = self.call.tenant
        try:
            async with self.runtime.library.transaction(ctx) as tx:
                item = await tx.item(key)
                if (
                    item.id != key
                    or item.kind != "file"
                    or item.url is not None
                    or item.deleted_at
                    or item.trash_root
                    or not item.current_version_id
                    or item.scope_id.split("/", 1)[0] != f"user:{ctx.user_id}"
                    or not _allowed(self.call, item.scope_id, self.runtime.clock)
                ):
                    return None
                await tx.scope(item.scope_id)
                revision = await tx.version(key, item.current_version_id)
                blob = await tx.blob(revision.blob_sha256)
                if (
                    not blob
                    or not blob.refcount
                    or blob.media_type != "text/plain"
                    or not 0 <= blob.size <= _MAX_FILE
                    or revision.item_id != key
                    or revision.id != item.current_version_id
                    or revision.size != blob.size
                    or blob.sha256 != revision.blob_sha256
                ):
                    return None
                return item, blob
        except LibraryError:
            return None

    async def load(self, call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        skill = await self._resolve(call, args, _LOAD)
        links = []
        for key in skill.files:
            if attachment := await self._attachment(key):
                self.used[key] = attachment[0]
                links.append(str(key))
        await self.verify()
        text = skill.body
        if links:
            text += "\nAttachment paths (skill.file):\n" + "\n".join(links)
        return ToolResult(text, trust="untrusted", references=(_ref(skill),))

    async def file(self, call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        skill = await self._resolve(call, args, _FILE)
        key = next((file for file in skill.files if str(file) == args["path"]), None)
        if key is None or not (attachment := await self._attachment(key)):
            raise ToolError(_UNAVAILABLE)
        item, blob = attachment
        try:
            raw = await self.runtime.read_local(self.call.tenant, blob)
            if (
                len(raw) != blob.size
                or hashlib.sha256(raw).hexdigest() != blob.sha256
                or b"\0" in raw
            ):
                raise ToolError(_UNAVAILABLE)
            text = raw.decode("utf-8")
        except (LibraryError, ValueError, OSError):
            raise ToolError(_UNAVAILABLE) from None
        self.used[key] = item
        await self.verify()
        return ToolResult(
            text,
            trust="untrusted",
            references=(f"file:{key}", _ref(skill)),
            external_sources=external_sources(item.provenance),
        )

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "skill.load",
                "Read an attached skill by name and list its attachment UUIDs.",
                _LOAD,
                "read",
                self.load,
            ),
            Tool(
                "skill.file",
                "Read an attached UTF-8 file. Use its exact attachment UUID as path.",
                _FILE,
                "read",
                self.file,
            ),
        ]
