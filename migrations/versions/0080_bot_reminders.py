"""Owner-approved, project-bound research bot reminders."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.bot_reminders (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL,
            scope_kind text NOT NULL DEFAULT 'project' CHECK (scope_kind='project'),
            bot_id uuid NOT NULL,
            run_id uuid NOT NULL,
            due_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL,
            note text NOT NULL CHECK (char_length(btrim(note))>0 AND char_length(note)<=600
                                      AND octet_length(note)<=1800),
            ref_count smallint NOT NULL CHECK (ref_count BETWEEN 0 AND 8),
            fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
            status text NOT NULL DEFAULT 'pending',
            version integer NOT NULL DEFAULT 1,
            task_id uuid,
            CHECK (due_at>created_at AND due_at<=created_at+interval '720 hours'),
            CHECK ((status='pending' AND version=1)
                OR (status='scheduled' AND version=2)
                OR (status='cancelled' AND version IN (2,3))
                OR (status IN ('dispatched','budget_exceeded','failed') AND version=3)),
            CHECK ((status='dispatched')=(task_id IS NOT NULL)),
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,run_id,fingerprint),
            UNIQUE (owner_id,task_id),
            FOREIGN KEY (owner_id,owner_kind,scope_id,scope_kind)
                REFERENCES public.scopes(owner_id,owner_kind,id,kind) ON DELETE CASCADE,
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (run_id,owner_kind,owner_id)
                REFERENCES public.runs(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (task_id,owner_kind,owner_id)
                REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE INDEX bot_reminders_bot_idx
            ON public.bot_reminders(owner_id,scope_id,bot_id,created_at DESC,id DESC);
        CREATE TABLE public.bot_reminder_refs (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            reminder_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 0 AND 7),
            experiment_id uuid NOT NULL,
            PRIMARY KEY (owner_id,reminder_id,position),
            UNIQUE (owner_id,experiment_id,reminder_id),
            FOREIGN KEY (owner_id,owner_kind,reminder_id)
                REFERENCES public.bot_reminders(owner_id,owner_kind,id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,experiment_id)
                REFERENCES public.research_runs(owner_id,owner_kind,experiment_id) ON DELETE CASCADE
        );
        CREATE INDEX tasks_research_budget_idx
            ON public.tasks(owner_id,(subject->>'project'),created_at)
            WHERE kind='duty' AND duty IN ('research.diagnose','bot.remind');
        GRANT SELECT, INSERT, UPDATE (status,version,task_id)
            ON public.bot_reminders TO mantle_app;
        GRANT SELECT, INSERT ON public.bot_reminder_refs TO mantle_app;
    """)
    for table in ("bot_reminders", "bot_reminder_refs"):
        enable_tenant_rls(table)
        protect_owner(table)


def downgrade() -> None:
    # The previous duty worker cannot execute a reminder.
    op.execute("""
        LOCK TABLE public.bot_reminders, public.tasks IN ACCESS EXCLUSIVE MODE;
        CREATE POLICY reminders_downgrade ON public.tasks FOR SELECT TO CURRENT_USER
            USING (duty='bot.remind');
        CREATE POLICY scheduled_downgrade ON public.bot_reminders FOR SELECT TO CURRENT_USER
            USING (status='scheduled');
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.tasks WHERE duty='bot.remind'
                      AND status IN ('queued','running','waiting'))
               OR EXISTS (SELECT 1 FROM public.bot_reminders WHERE status='scheduled') THEN
                RAISE EXCEPTION 'Cancel or drain bot reminders before downgrading 0080';
            END IF;
        END $$;
        DROP POLICY reminders_downgrade ON public.tasks;
        DROP INDEX public.tasks_research_budget_idx;
        DROP TABLE public.bot_reminder_refs;
        DROP TABLE public.bot_reminders;
    """)
