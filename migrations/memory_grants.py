"""Run-scoped consent and revocation for 0085. All functions run as the caller."""

from alembic import op

from migrations import context_access
from migrations.rls import enable_tenant_rls, protect_owner


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.memory_access_requests (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            bot_id uuid NOT NULL,
            run_id uuid NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,run_id),
            UNIQUE (owner_id,owner_kind,bot_id,run_id),
            UNIQUE (owner_id,id),
            FOREIGN KEY (bot_id,owner_kind,owner_id)
              REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (run_id,owner_kind,owner_id)
              REFERENCES public.runs(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE TABLE public.memory_read_grants (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            memory_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            memory_version integer NOT NULL CHECK (memory_version>=1),
            run_id uuid,
            state text NOT NULL CHECK (state IN ('pending','approved','denied')),
            created_at timestamptz NOT NULL,
            decided_at timestamptz,
            CHECK ((state='pending')=(decided_at IS NULL)),
            CHECK (run_id IS NOT NULL OR state='approved'),
            UNIQUE NULLS NOT DISTINCT (owner_id,owner_kind,memory_id,bot_id,run_id),
            FOREIGN KEY (memory_id,owner_kind,owner_id)
              REFERENCES public.memory_items(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (bot_id,owner_kind,owner_id)
              REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,bot_id,run_id)
              REFERENCES public.memory_access_requests(owner_id,owner_kind,bot_id,run_id)
              ON DELETE CASCADE
        );
        CREATE INDEX memory_grants_queue ON public.memory_read_grants
            (owner_id,state,created_at DESC);
        GRANT SELECT, INSERT ON public.memory_access_requests TO mantle_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.memory_read_grants TO mantle_app;
    """)
    for name in ("memory_access_requests", "memory_read_grants"):
        enable_tenant_rls(name)
        protect_owner(name)
    op.execute("""
        CREATE FUNCTION public.memory_bot_allowed(m public.memory_items, bot uuid)
        RETURNS boolean LANGUAGE sql STABLE AS $$
            SELECT CASE
                WHEN bot IS NULL THEN true
                WHEN m.kind='knowledge' AND NOT EXISTS (
                    SELECT FROM public.bots b
                    JOIN public.workspace_bots wb ON wb.owner_id=b.owner_id AND wb.bot_id=b.id
                    JOIN public.workspaces w ON w.id=wb.workspace_id AND w.owner_id=b.owner_id
                    WHERE b.owner_id=m.owner_id AND b.id=bot AND b.slug='study-coach'
                      AND b.status='active' AND w.key='learning' AND m.owner_kind='user'
                      AND m.scope_id=w.scope_id||'/project:hub' AND m.scope_id=ANY(b.projects)
                ) THEN false
                WHEN m.readers IS NULL THEN true
                WHEN bot='00000000-0000-0000-0000-000000000000'::uuid THEN false
                WHEN m.readers->>'mode'='all_bots' THEN true
                WHEN m.readers->>'mode'='bots' THEN
                    coalesce((m.readers->'bot_ids') @> jsonb_build_array(bot::text),false)
                ELSE false END
        $$;
        CREATE FUNCTION public.memory_bot_readable(m public.memory_items, bot uuid, run uuid)
        RETURNS boolean LANGUAGE sql STABLE AS $$
            SELECT CASE
                WHEN bot IS NULL THEN true
                WHEN NOT public.memory_bot_allowed(m,bot) THEN false
                WHEN m.sensitivity<>'sensitive' THEN true
                WHEN bot='00000000-0000-0000-0000-000000000000'::uuid THEN false
                ELSE EXISTS (
                    SELECT FROM public.memory_read_grants g
                    WHERE (g.owner_id,g.owner_kind,g.memory_id)=(m.owner_id,m.owner_kind,m.id)
                      AND g.bot_id=bot AND g.memory_version=m.version AND g.state='approved'
                      AND (g.run_id IS NULL OR (g.run_id=run AND EXISTS (
                        SELECT FROM public.runs r WHERE r.owner_id=g.owner_id
                        AND r.id=g.run_id AND r.bot_id=bot AND r.ended_at IS NULL
                      )))
                ) END
        $$;
        CREATE FUNCTION public.invalidate_memory_grants() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            DELETE FROM public.memory_read_grants WHERE owner_id=OLD.owner_id
              AND owner_kind=OLD.owner_kind AND memory_id=OLD.id;
            RETURN NEW;
        END $$;
        CREATE TRIGGER memory_grants_invalidate AFTER UPDATE ON public.memory_items
        FOR EACH ROW WHEN (
            (OLD.version, OLD.content, OLD.summary, OLD.sensitivity, OLD.readers, OLD.scope_id,
             OLD.status, OLD.kind, OLD.valid_until) IS DISTINCT FROM
            (NEW.version, NEW.content, NEW.summary, NEW.sensitivity, NEW.readers, NEW.scope_id,
             NEW.status, NEW.kind, NEW.valid_until)
        ) EXECUTE FUNCTION public.invalidate_memory_grants();
        REVOKE ALL ON FUNCTION public.memory_bot_allowed(public.memory_items,uuid),
            public.memory_bot_readable(public.memory_items,uuid,uuid),
            public.invalidate_memory_grants() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.memory_bot_allowed(public.memory_items,uuid),
            public.memory_bot_readable(public.memory_items,uuid,uuid) TO mantle_app;
    """)
    context_access.upgrade()


def downgrade() -> None:
    context_access.downgrade()
    op.execute("""
        DROP TRIGGER memory_grants_invalidate ON public.memory_items;
        DROP FUNCTION public.invalidate_memory_grants();
        DROP FUNCTION public.memory_bot_readable(public.memory_items,uuid,uuid);
        DROP FUNCTION public.memory_bot_allowed(public.memory_items,uuid);
        DROP TABLE public.memory_read_grants;
        DROP TABLE public.memory_access_requests;
    """)
