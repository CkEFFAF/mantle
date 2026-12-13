"""Build immutable copies and bot context without granting access to the original work."""

from uuid import UUID

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotDraft, BotStore, TemplateStore
from mantle.substrate.continuity_protocol import (
    BotBody,
    ContinuityStore,
    Handoff,
    Instance,
    LayoutBody,
    Packet,
    Stale,
)
from mantle.substrate.layouts_protocol import LayoutStore
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.tasks_protocol import TaskDraft, TaskStore


def context(packet: Packet) -> str:
    """Only the user's summary, next step, explicit excerpts and opaque IDs cross over."""
    lines = [packet.summary]
    if packet.next_step:
        lines.append("下一步\n" + packet.next_step)
    for ref in packet.refs:
        if ref.text is not None:
            lines.append("选区（引用资料）\n" + ref.text)
        else:
            lines.append(f"{ref.kind}:{ref.id}")
    return "\n\n".join(lines)


class Continuity:
    def __init__(self, store: ContinuityStore, clock: Clock, ids: IdSource) -> None:
        self.store = store
        self.clock = clock
        self.ids = ids

    async def handoff(
        self, ctx: TenantContext, packet: Packet, tasks: TaskStore | None, work: UnitOfWork | None
    ) -> UUID:
        transfer = Handoff(id=self.ids(), packet=packet, created_at=self.clock.now())
        await self.store.transfer(ctx, transfer, work=work)
        if packet.to_bot is not None:
            assert tasks is not None
            # A selection may come from a file or imported conversation. Its
            # presence in a user-confirmed request does not promote its trust.
            author: JsonObject = {"kind": "user", "id": str(ctx.user_id), "source": "handoff"}
            if any(ref.kind == "selection" for ref in packet.refs):
                author["trust"] = "untrusted"
            draft = TaskDraft(
                transfer.id,
                packet.to_bot,
                packet.summary.splitlines()[0][:200],
                author,
                context(packet),
            )
            await tasks.create(ctx, draft, transfer.created_at, work=work)
        return transfer.id

    async def instantiate(
        self,
        ctx: TenantContext,
        key: UUID,
        expected: int,
        name: str | None,
        *,
        bots: BotStore,
        roles: TemplateStore,
        layouts: LayoutStore,
        work: UnitOfWork | None,
    ) -> Instance:
        source = await self.store.get(ctx, key, work=work)
        if source.version != expected:
            raise Stale
        copy = Instance(
            id=self.ids(),
            template_id=key,
            name=name or source.name,
            kind=source.kind,
            version=expected,
            latest=expected,
            body=source.body,
            created_at=self.clock.now(),
        )
        if source.kind == "bot":
            bot = BotBody.model_validate(source.body)
            role = await roles.template(bot.role, bot.version, work=work)
            draft = BotDraft(
                copy.id, "copy-" + copy.id.hex[-24:], copy.name, "#345678", role, bot.instructions
            )
            await bots.create(ctx, draft, copy.created_at, work=work)
        elif source.kind == "layout":
            layout = LayoutBody.model_validate(source.body).draft(copy.name)
            await layouts.save(ctx, copy.id, layout, copy.created_at, work=work)
        await self.store.remember(ctx, copy, work=work)
        return copy
