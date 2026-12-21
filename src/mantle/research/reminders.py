"""Reminders a project bot sets for itself (m32 §0.4).

A native bot uses the ``bot.remind`` tool inside its leased chat task; a local agent uses
``python -m mantle_sdk reminder set`` with the chat and bot from its environment. Either way the
reminder is scheduled at once and wakes the bot in that chat at the due time. The owner reads and
cancels them. The old advice-only duty (``INSTRUCTION`` below) only serves pre-0091 tasks.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mantle.core.principal import Principal, PrincipalKind
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.duties_protocol import DutyConflict, DutyNotFound, check_project
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.reminders_protocol import (
    Reminder,
    ReminderDecision,
    ReminderStatus,
    ReminderStore,
)

INSTRUCTION = (
    "这是用户已确认的一次性科研自提醒。根据提醒正文与运行引用给出简短、待核验的下一步建议。"
    "引用只有标识，不代表已读取结果。资料不足请说明，不能编造数据、执行操作或安排新的提醒。"
)


class Advice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    advice: str = Field(min_length=1, max_length=600, pattern=r"\S")


def validate(raw: JsonObject) -> None:
    if "\0" in Advice.model_validate(raw).advice:
        raise ValueError("Invalid advice")


async def draft(raw: JsonObject, author: str) -> JsonObject:
    validate(raw)
    return {**raw, "verified": False}


@dataclass(frozen=True, slots=True)
class Summary:
    id: UUID
    scope_id: str
    bot_id: UUID
    run_id: UUID | None
    due_at: datetime
    created_at: datetime
    status: ReminderStatus
    version: int
    task_id: UUID | None
    origin: str


@dataclass(frozen=True, slots=True)
class Detail(Summary):
    note: str = field(repr=False)
    context_refs: tuple[UUID, ...]
    task_status: str | None
    advice: str | None = field(repr=False)


def _public(row: Reminder, scope: str, *, browser: bool = False) -> Detail | Summary:
    if row.scope_id != scope:
        raise DutyNotFound
    fields = (
        row.id,
        scope,
        row.bot_id,
        row.run_id,
        row.due_at,
        row.created_at,
        row.status,
        row.version,
        row.task_id,
        row.origin,
    )
    if browser:
        return Detail(*fields, row.note, row.context_refs, row.task_status, row.advice)
    return Summary(*fields)


def _browser(principal: Principal) -> bool:
    return principal.kind is PrincipalKind.SESSION and principal.session_id is not None


def _scope(ctx: TenantContext, scope: str) -> None:
    check_project(ctx, scope)
    if scope.count("/project:") != 1 or not scope.rsplit("/", 1)[1].startswith("project:"):
        raise DutyNotFound


@dataclass(frozen=True, slots=True)
class Reminders:
    store: ReminderStore
    clock: Clock
    ids: IdSource

    def _draft(
        self,
        scope: str,
        bot_id: UUID,
        run_id: UUID | None,
        conversation_id: UUID | None,
        args: JsonObject,
    ) -> Reminder:
        now = self.clock.now()
        at, after, note, refs = (
            args.get("at"),
            args.get("after"),
            args.get("note"),
            args.get("context_refs", []),
        )
        if (
            conversation_id is None
            or args.keys() - {"at", "after", "note", "context_refs"}
            or ("at" in args) == ("after" in args)
            or not isinstance(note, str)
            or not isinstance(refs, list)
            or len(refs) > 8
        ):
            raise DutyConflict
        try:
            if type(after) is int and 1 <= after <= 2592000:
                due = now + timedelta(seconds=after)
            elif isinstance(at, str) and after is None:
                due = datetime.fromisoformat(at)
                if due.tzinfo is None:
                    raise DutyConflict
                due = due.astimezone(UTC)
            else:
                raise DutyConflict
            keys = tuple(UUID(str(key)) for key in refs)
        except (ValueError, OverflowError):
            raise DutyConflict from None
        return Reminder(
            self.ids(),
            scope,
            bot_id,
            run_id,
            due,
            note,
            keys,
            now,
            after=after,
            conversation_id=conversation_id,
            origin="tool" if run_id is not None else "sdk",
        )

    async def propose(
        self,
        ctx: TenantContext,
        scope: str,
        bot_id: UUID,
        bot_version: int,
        run_id: UUID,
        lease_epoch: int,
        args: JsonObject,
        *,
        conversation_id: UUID | None = None,
        work: UnitOfWork | None = None,
    ) -> Summary:
        """Native tool: project, bot, run, lease and chat come from the runtime, never the input."""
        _scope(ctx, scope)
        reminder = self._draft(scope, bot_id, run_id, conversation_id, args)
        saved = await self.store.propose(
            ctx, reminder, lease_epoch=lease_epoch, bot_version=bot_version, work=work
        )
        return _public(saved, scope)

    async def schedule(
        self,
        principal: Principal,
        scope: str,
        bot_id: UUID,
        conversation_id: UUID,
        args: JsonObject,
    ) -> Summary:
        """A local agent through the SDK. The store checks the bot is in this project and chat."""
        ctx = principal.tenant()
        _scope(ctx, scope)
        saved = await self.store.schedule(
            ctx, self._draft(scope, bot_id, None, conversation_id, args)
        )
        return _public(saved, scope)

    async def reminders(
        self, principal: Principal, scope: str, bot_id: UUID
    ) -> list[Detail | Summary]:
        ctx = principal.tenant()
        _scope(ctx, scope)
        rows = await self.store.reminders(ctx, scope, bot_id)
        if any(r.bot_id != bot_id for r in rows):
            raise DutyNotFound
        return [_public(r, scope, browser=_browser(principal)) for r in rows]

    async def decide(
        self,
        principal: Principal,
        scope: str,
        reminder_id: UUID,
        decision: ReminderDecision,
        version: int,
    ) -> Summary:
        if not _browser(principal):
            raise DutyNotFound
        ctx = principal.tenant()
        _scope(ctx, scope)
        if type(version) is not int or not 1 <= version <= 2147483647:
            raise DutyConflict
        row = await self.store.decide(ctx, scope, reminder_id, decision, version, self.clock.now())
        return _public(row, scope)
