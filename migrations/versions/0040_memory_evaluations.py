"""Store owner-scoped memory evaluation cases and aggregated measurements."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.eval_cases (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind IN ('user', 'global')),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            suite text NOT NULL,
            input jsonb NOT NULL CHECK (jsonb_typeof(input) = 'object'),
            expected jsonb NOT NULL CHECK (jsonb_typeof(expected) = 'object'),
            created_from text NOT NULL CHECK (created_from IN ('user','feedback','repeat','fixture')),
            memory_id uuid,
            message_id uuid,
            lineage_id uuid,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id, owner_kind, id),
            FOREIGN KEY (memory_id, owner_kind, owner_id)
                REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE CASCADE,
            FOREIGN KEY (message_id, owner_kind, owner_id)
                REFERENCES public.messages (id, owner_kind, owner_id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id, owner_kind, lineage_id)
                REFERENCES public.memory_lineage (owner_id, owner_kind, id) ON DELETE CASCADE,
            CHECK (suite <> 'personal' OR (owner_kind = 'user' AND memory_id IS NOT NULL)),
            CHECK ((created_from = 'repeat') = (message_id IS NOT NULL)),
            CHECK ((created_from = 'feedback') = (lineage_id IS NOT NULL))
        );
        CREATE INDEX eval_cases_target ON public.eval_cases (owner_id, memory_id);
        CREATE UNIQUE INDEX eval_cases_message ON public.eval_cases (owner_id, message_id)
            WHERE message_id IS NOT NULL;
        CREATE UNIQUE INDEX eval_cases_feedback ON public.eval_cases (owner_id, lineage_id)
            WHERE lineage_id IS NOT NULL;
        CREATE TABLE public.eval_runs (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind IN ('user', 'global')),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            suite text NOT NULL,
            config jsonb NOT NULL CHECK (jsonb_typeof(config) = 'object'),
            metrics jsonb NOT NULL CHECK (jsonb_typeof(metrics) = 'object'),
            started_at timestamptz NOT NULL,
            ended_at timestamptz,
            cursor_id uuid,
            PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX eval_runs_recent ON public.eval_runs (owner_id, suite, started_at DESC, id DESC);
    """)
    for table in ("eval_cases", "eval_runs"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT, INSERT, DELETE ON public.eval_cases TO mantle_app;
        GRANT SELECT, INSERT, UPDATE (metrics, cursor_id, ended_at) ON public.eval_runs TO mantle_app;

        -- Remove derived cases in the originating transaction under the caller's own RLS.
        CREATE FUNCTION public.drop_stale_eval_cases() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
        BEGIN
          IF TG_TABLE_NAME = 'messages' THEN
            DELETE FROM public.eval_cases WHERE owner_id = NEW.owner_id
              AND owner_kind = NEW.owner_kind AND message_id = NEW.id;
          ELSIF TG_TABLE_NAME = 'memory_lineage' THEN
            DELETE FROM public.eval_cases WHERE owner_id = NEW.owner_id
              AND owner_kind = NEW.owner_kind AND lineage_id = NEW.id;
          ELSE
            DELETE FROM public.eval_cases WHERE owner_id = NEW.owner_id
              AND owner_kind = NEW.owner_kind AND memory_id = NEW.id;
          END IF;
          RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION public.drop_stale_eval_cases() FROM PUBLIC;
        CREATE TRIGGER drop_edited_eval_cases AFTER UPDATE OF edited_at, status ON public.messages
          FOR EACH ROW WHEN (NEW.author_kind = 'user' AND
            (NEW.edited_at IS DISTINCT FROM OLD.edited_at OR NEW.status = 'redacted'))
          EXECUTE FUNCTION public.drop_stale_eval_cases();
        CREATE TRIGGER drop_undone_eval_cases AFTER UPDATE OF undone_by ON public.memory_lineage
          FOR EACH ROW WHEN (NEW.undone_by IS NOT NULL)
          EXECUTE FUNCTION public.drop_stale_eval_cases();
        CREATE TRIGGER drop_forgotten_eval_cases AFTER UPDATE OF status ON public.memory_items
          FOR EACH ROW WHEN (NEW.status = 'deleted')
          EXECUTE FUNCTION public.drop_stale_eval_cases();
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER drop_forgotten_eval_cases ON public.memory_items;
        DROP TRIGGER drop_undone_eval_cases ON public.memory_lineage;
        DROP TRIGGER drop_edited_eval_cases ON public.messages;
        DROP FUNCTION public.drop_stale_eval_cases();
        DROP TABLE public.eval_runs;
        DROP TABLE public.eval_cases;
    """)
