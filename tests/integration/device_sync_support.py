"""Synthetic dispatch state shared by device sync integration tests."""

from uuid import UUID, uuid4

from test_device_access_store import ALICE, BOT, LAPTOP

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database


async def seed_dispatches(
    db: Database,
    runs: list[UUID],
    dispatches: list[UUID],
    *,
    owner: TenantContext = ALICE,
    bot: UUID = BOT,
    device: UUID = LAPTOP,
) -> None:
    tasks = [uuid4() for _ in runs]
    async with db.tenant_transaction(owner) as conn:
        await conn.execute(
            """
            INSERT INTO public.tasks(id,owner_kind,owner_id,bot_id,title,status,created_by,created_at,updated_at)
            SELECT task,'user',$1,$2,'Benchmark','running','{}'::jsonb,now(),now()
            FROM unnest($3::uuid[]) AS t(task)
            """,
            owner.user_id,
            bot,
            tasks,
        )
        await conn.execute(
            """
            INSERT INTO public.runs(id,owner_kind,owner_id,task_id,bot_id,attempt,status,device_id,
                lease_epoch,lease_expires_at,checkpoint,started_at)
            SELECT run,'user',$1,task,$2,1,'running',$3,1,now()+interval '5 minutes',
                '{"in_flight":true,"next_step":0}'::jsonb,now()
            FROM unnest($4::uuid[],$5::uuid[]) AS t(task,run)
            """,
            owner.user_id,
            bot,
            device,
            tasks,
            runs,
        )
        await conn.execute(
            """
            INSERT INTO public.sync_epochs(owner_kind,owner_id,resource,dispatch_id,run_id,epoch,step,holder_device,updated_at)
            SELECT 'user',$1,'run:' || run::text || ':1:0',dispatch,run,1,0,$2,now()
            FROM unnest($3::uuid[],$4::uuid[]) AS t(run,dispatch)
            """,
            owner.user_id,
            device,
            runs,
            dispatches,
        )
