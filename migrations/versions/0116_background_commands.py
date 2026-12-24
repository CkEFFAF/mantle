"""Commands bots left running on a device, which wake them when they end (0011 §4.6), and the
owner's own run limits (0011 §4.7)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None
_OWNERS = "background_owners()"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.background_commands (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            device_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            task_id uuid NOT NULL,
            conversation_id uuid,
            scope_id text,
            label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 120),
            command text NOT NULL CHECK (char_length(command) BETWEEN 1 AND 8000),
            cwd text NOT NULL CHECK (char_length(cwd) BETWEEN 1 AND 1024),
            admin boolean NOT NULL DEFAULT false,
            expected_s integer CHECK (expected_s > 0),
            status text NOT NULL DEFAULT 'running'
                CHECK (status IN ('running','done','failed','stopped','lost')),
            exit_code integer,
            stopped_by text CHECK (stopped_by IN ('user','bot')),
            log_tail text CHECK (char_length(log_tail) <= 4000),
            started_at timestamptz NOT NULL,
            ended_at timestamptz,
            checked_at timestamptz,
            told_at timestamptz,
            wake_task_id uuid,
            PRIMARY KEY (owner_id,id),
            CHECK ((status='running') = (ended_at IS NULL)),
            CHECK (told_at IS NULL OR ended_at IS NOT NULL),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (task_id,owner_kind,owner_id)
                REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE INDEX background_commands_task_idx
            ON public.background_commands (owner_id,task_id);
        CREATE INDEX background_commands_open_idx
            ON public.background_commands (owner_id,device_id) WHERE told_at IS NULL;
        CREATE INDEX background_commands_chat_idx
            ON public.background_commands (owner_id,conversation_id,started_at DESC);
        CREATE INDEX background_commands_scope_idx
            ON public.background_commands (owner_id,scope_id,started_at DESC);
    """)
    # NULL follows the default, so a later default reaches everyone who never chose a value.
    op.execute("""
        CREATE TABLE public.run_limits (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            steps integer CHECK (steps BETWEEN 10 AND 100000),
            tool_failures integer CHECK (tool_failures BETWEEN 2 AND 100),
            agent_minutes integer CHECK (agent_minutes BETWEEN 5 AND 1440),
            agent_requests integer CHECK (agent_requests BETWEEN 10 AND 2000),
            handoffs integer CHECK (handoffs BETWEEN 1 AND 60),
            wakes integer CHECK (wakes BETWEEN 1 AND 1000),
            version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind)
        );
    """)
    enable_tenant_rls("run_limits")
    protect_owner("run_limits")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.run_limits TO mantle_app")
    enable_tenant_rls("background_commands")
    protect_owner("background_commands")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.background_commands TO mantle_app")
    op.execute("""
        CREATE FUNCTION admin.background_owners() RETURNS TABLE (owner_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT DISTINCT c.owner_id FROM public.background_commands AS c
            WHERE c.told_at IS NULL
        $$;
        GRANT SELECT (owner_id, told_at) ON public.background_commands TO mantle_maintenance;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
    """)
    op.execute(f"ALTER FUNCTION admin.{_OWNERS} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_OWNERS} FROM PUBLIC, mantle_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_OWNERS} TO mantle_app")


def downgrade() -> None:
    # What still runs goes on; the older version only no longer hears about it.
    op.execute(f"DROP FUNCTION admin.{_OWNERS}")
    op.execute("DROP TABLE public.background_commands")
    op.execute("DROP TABLE public.run_limits")
