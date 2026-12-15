"""Device agent inventory and separately metered sessions."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.agent_installs (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),owner_id uuid NOT NULL,
            id uuid NOT NULL,device_id uuid NOT NULL,
            adapter text NOT NULL CHECK(adapter ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
            tier text NOT NULL CHECK(tier IN ('acp','cli','terminal')),
            version text CHECK(length(version)<=64),auth_status text NOT NULL CHECK(auth_status IN ('ok','needs_login','unknown')),
            detected_at timestamptz NOT NULL, available boolean NOT NULL,
            PRIMARY KEY(owner_id,id),UNIQUE(owner_id,device_id,adapter),
            FOREIGN KEY(device_id,owner_kind,owner_id) REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.agent_sessions (
            owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),owner_id uuid NOT NULL,id uuid NOT NULL,
            install_id uuid NOT NULL,run_id uuid NOT NULL,lease_epoch bigint NOT NULL,
            workspace jsonb NOT NULL CHECK(jsonb_typeof(workspace)='object'),
            external_session_id text CHECK(length(external_session_id)<=1024),
            status text NOT NULL CHECK(status IN ('running','done','failed','cancelled')),
            usage jsonb NOT NULL CHECK(jsonb_typeof(usage)='object'),
            started_at timestamptz NOT NULL,finished_at timestamptz,
            PRIMARY KEY(owner_id,id),
            FOREIGN KEY(owner_id,install_id) REFERENCES public.agent_installs(owner_id,id) ON DELETE CASCADE,
            FOREIGN KEY(run_id,owner_kind,owner_id) REFERENCES public.runs(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX agent_sessions_install ON public.agent_sessions(owner_id,install_id,started_at DESC)"
    )
    op.execute("""
        CREATE UNIQUE INDEX agent_sessions_active ON public.agent_sessions(owner_id,run_id,lease_epoch)
          WHERE status='running'
    """)
    op.execute("""
        CREATE FUNCTION public.stop_agent_sessions() RETURNS trigger
          LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog
        AS $$
        BEGIN
          UPDATE public.agent_sessions SET status='cancelled',
            finished_at=COALESCE(NEW.ended_at,clock_timestamp())
          WHERE owner_id=OLD.owner_id AND run_id=OLD.id
            AND lease_epoch=OLD.lease_epoch AND status='running';
          RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER stop_agent_sessions AFTER UPDATE OF status,lease_epoch ON public.runs
        FOR EACH ROW WHEN (OLD.status='running' AND
          (NEW.status <> 'running' OR OLD.lease_epoch <> NEW.lease_epoch))
        EXECUTE FUNCTION public.stop_agent_sessions()
    """)
    enable_tenant_rls("agent_installs")
    protect_owner("agent_installs")
    enable_tenant_rls("agent_sessions")
    protect_owner("agent_sessions")
    op.execute(
        "GRANT SELECT,INSERT,UPDATE ON public.agent_installs,public.agent_sessions TO mantle_app"
    )
    op.execute("GRANT SELECT ON public.agent_installs,public.agent_sessions TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP TRIGGER stop_agent_sessions ON public.runs")
    op.execute("DROP FUNCTION public.stop_agent_sessions()")
    op.execute("DROP TABLE public.agent_sessions")
    op.execute("DROP TABLE public.agent_installs")
