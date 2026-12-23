"""Resolve private references and reuse the domain writers in the locked undo transaction."""

from datetime import datetime
from typing import cast
from uuid import UUID

from pydantic import TypeAdapter

from mantle.core.protocol import Clock, JsonObject
from mantle.core.tenancy import TenantContext

from .actions_protocol import Action, ActionConflict, ActionMissing, ActionUnavailable
from .bots import PostgresBotStore
from .bots_protocol import BotChanges, BotConflict, BotNotFound
from .database import Connection, Database
from .events import PostgresEventLog
from .memory_writer import PostgresMemoryWriterStore
from .protocol import UnitOfWork
from .records import PostgresRecordStore
from .records_protocol import InvalidRecord, RecordConflict, RecordForbidden, RecordNotFound
from .refs import PostgresRefStore
from .refs_protocol import InvalidRef, RefForbidden, RefNotFound
from .skills import PostgresSkillStore
from .skills_protocol import InvalidSkill, SkillConflict, SkillNotFound


async def _check_bot_targets(conn: Connection, ctx: TenantContext, changes: BotChanges) -> None:
    for project in changes.projects or ():
        if not await conn.fetchval(
            """SELECT true FROM public.scopes WHERE id=$1 AND kind='project'
               AND status='active'""",
            project,
        ):
            raise ActionUnavailable
    devices = set(changes.allowed_devices or ())
    if changes.home_device:
        devices.add(changes.home_device)
    if changes.runtime and changes.runtime.get("kind") == "acp":
        devices.add(UUID(str(changes.runtime["device_id"])))
    for key in sorted(devices):
        if not await conn.fetchval(
            """SELECT true FROM public.devices WHERE owner_id=$1 AND id=$2
               AND revoked_at IS NULL FOR SHARE""",
            ctx.user_id,
            key,
        ):
            raise ActionUnavailable


async def restore(
    db: Database,
    ctx: TenantContext,
    row: Action,
    inverse: JsonObject,
    work: UnitOfWork,
    clock: Clock,
    writer: PostgresMemoryWriterStore,
    *,
    skills: PostgresSkillStore | None = None,
) -> None:
    if row.action.startswith("research."):
        from .research_undo import undo_research

        await undo_research(db, ctx, row, inverse, work, clock)
        return
    events = PostgresEventLog(db, clock)
    key, scope, expected, owner = (
        row.target_id,
        row.scope_id,
        row.after_version,
        row.target_owner_id,
    )
    now = clock.now()
    async with db.unit_of_work(ctx, work) as unit:
        conn = unit.connection_for(db, ctx)
        try:
            if row.action == "record.update":
                previous = await conn.fetchrow(
                    """SELECT v.body,v.trust,v.provenance FROM public.record_versions v
                       JOIN public.records r ON (r.owner_id,r.id)=(v.owner_id,v.record_id)
                       WHERE v.owner_id=$1 AND v.record_id=$2 AND v.version=$3
                         AND r.type<>'project' AND r.scope_id=$4""",
                    owner,
                    key,
                    row.before_version,
                    scope,
                )
                if previous is None:
                    raise ActionMissing
                await PostgresRecordStore(db, events).update(
                    ctx,
                    key,
                    previous["body"],
                    expected,
                    now,
                    trust=previous["trust"],
                    provenance=previous["provenance"],
                    work=unit,
                )
            elif row.action.startswith("memory."):
                result = await writer.undo(
                    ctx, UUID(str(inverse["lineage_id"])), now, work=unit, require_pending=True
                )
                if result == "not_found":
                    raise ActionMissing
                if result != "accepted":
                    current = await conn.fetchval(
                        "SELECT version FROM public.memory_items WHERE owner_id=$1 AND id=$2",
                        owner,
                        key,
                    )
                    raise ActionConflict(expected, current)
            elif row.action == "bot.settings":
                changes = TypeAdapter(BotChanges).validate_python(inverse)
                await _check_bot_targets(conn, ctx, changes)
                versions = inverse.get("skill_versions")
                if changes.skills is not None and (
                    not isinstance(versions, dict) or skills is None
                ):
                    raise ActionUnavailable
                await PostgresBotStore(db, events, skills=skills).update(
                    ctx,
                    key,
                    changes,
                    expected,
                    now,
                    work=unit,
                    restore_versions=versions if isinstance(versions, dict) else None,
                    clear_home="home_device" in inverse and changes.home_device is None,
                )
            elif row.action in ("ref.pin", "ref.unpin"):
                refs = PostgresRefStore(db, events)
                if "position" not in inverse:
                    await refs.unpin(ctx, scope, key, work=unit, expected=expected)
                else:
                    previous_pin = (
                        UUID(str(inverse["pinned_by"])),
                        datetime.fromisoformat(str(inverse["created_at"])),
                    )
                    await refs.pin(
                        ctx,
                        scope,
                        key,
                        cast(int, inverse["position"]),
                        now,
                        work=unit,
                        expected=expected,
                        restore=previous_pin,
                    )
            else:
                raise ActionUnavailable
        except (RecordNotFound, RecordForbidden, BotNotFound, RefNotFound, RefForbidden):
            raise ActionMissing from None
        except (BotConflict, RecordConflict) as error:
            raise ActionConflict(expected, error.current) from None
        except (InvalidRef, InvalidRecord, SkillNotFound, SkillConflict, InvalidSkill):
            raise ActionUnavailable from None
