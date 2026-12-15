"""Lease-bound job dispatches, offline receipts and owner review."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.sync_epochs (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),owner_id uuid NOT NULL,
            resource text NOT NULL,dispatch_id uuid NOT NULL,
            run_id uuid NOT NULL,epoch int NOT NULL CHECK(epoch>0),step int NOT NULL CHECK(step>=0),
            holder_device uuid NOT NULL,updated_at timestamptz NOT NULL,
            PRIMARY KEY(owner_id,resource),
            UNIQUE(owner_id,holder_device,dispatch_id),UNIQUE(owner_id,dispatch_id),
            UNIQUE(owner_id,run_id,epoch,step),
            FOREIGN KEY(holder_device,owner_kind,owner_id) REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(run_id,owner_kind,owner_id) REFERENCES public.runs(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.device_outbox_receipts (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),owner_id uuid NOT NULL,
            device_id uuid NOT NULL,seq bigint NOT NULL CHECK(seq>0),dispatch_id uuid NOT NULL,
            received_at timestamptz NOT NULL,kind text NOT NULL CHECK(kind IN ('run.progress','run.result')),
            payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
            result text NOT NULL CHECK(result IN ('applied','fenced')),adopted_at timestamptz,
            PRIMARY KEY(owner_id,device_id,seq),
            FOREIGN KEY(owner_id,device_id,dispatch_id) REFERENCES public.sync_epochs(owner_id,holder_device,dispatch_id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX outbox_step_result ON public.device_outbox_receipts(owner_id,device_id,dispatch_id) WHERE kind='run.result'"
    )
    op.execute(
        "CREATE INDEX outbox_dispatch ON public.device_outbox_receipts(owner_id,device_id,dispatch_id,seq DESC)"
    )
    enable_tenant_rls("sync_epochs")
    protect_owner("sync_epochs")
    enable_tenant_rls("device_outbox_receipts")
    protect_owner("device_outbox_receipts")
    op.execute("GRANT SELECT,INSERT ON public.sync_epochs TO mantle_app")
    op.execute(
        "GRANT SELECT,INSERT,UPDATE(adopted_at) ON public.device_outbox_receipts TO mantle_app"
    )
    op.execute("GRANT SELECT ON public.device_outbox_receipts,public.sync_epochs TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP TABLE public.device_outbox_receipts")
    op.execute("DROP TABLE public.sync_epochs")
