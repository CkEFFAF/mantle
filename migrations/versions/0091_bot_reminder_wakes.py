"""Bot-set reminders that wake the bot in its project chat (m32 §0.4).

Reminders no longer wait for the owner: a bot (native tool or local agent via the SDK) schedules
one directly; at the due time the server posts a wake-up into the chat it came from and gives the
bot a normal task there. The owner can cancel any reminder. ``run_id`` is only known for native
bots, so it becomes optional; ``conversation_id`` is where the wake-up goes.
"""

from alembic import op

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN SELECT conname FROM pg_constraint
                WHERE conrelid='public.bot_reminders'::regclass AND contype='c'
                  AND pg_get_constraintdef(oid) LIKE '%scheduled%'
            LOOP
                EXECUTE format('ALTER TABLE public.bot_reminders DROP CONSTRAINT %I', c.conname);
            END LOOP;
        END $$;
        ALTER TABLE public.bot_reminders
            ALTER COLUMN run_id DROP NOT NULL,
            ALTER COLUMN status SET DEFAULT 'scheduled',
            ADD COLUMN conversation_id uuid,
            ADD COLUMN origin text NOT NULL DEFAULT 'tool' CHECK (origin IN ('tool','sdk')),
            ADD COLUMN dispatched_at timestamptz,
            ADD CONSTRAINT bot_reminders_status_check CHECK (status IN
                ('pending','scheduled','cancelled','dispatched','budget_exceeded','failed')),
            ADD CONSTRAINT bot_reminders_version_check CHECK (version BETWEEN 1 AND 2147483647),
            ADD CONSTRAINT bot_reminders_origin_run_check
                CHECK ((origin='tool')=(run_id IS NOT NULL)),
            ADD CONSTRAINT bot_reminders_conversation_fkey
                FOREIGN KEY (conversation_id,owner_kind,owner_id)
                REFERENCES public.conversations(id,owner_kind,owner_id) ON DELETE CASCADE;
        CREATE UNIQUE INDEX bot_reminders_sdk_key
            ON public.bot_reminders(owner_id,bot_id,fingerprint) WHERE run_id IS NULL;
        CREATE INDEX bot_reminders_wake_idx
            ON public.bot_reminders(owner_id,scope_id,dispatched_at) WHERE status='dispatched';
        GRANT UPDATE (dispatched_at) ON public.bot_reminders TO mantle_app;
    """)


def downgrade() -> None:
    # 0080 only knows owner-confirmed native reminders with a duty task.
    op.execute("""
        LOCK TABLE public.bot_reminders IN ACCESS EXCLUSIVE MODE;
        CREATE POLICY wakes_downgrade ON public.bot_reminders FOR ALL TO CURRENT_USER
            USING (true) WITH CHECK (true);
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.bot_reminders
                       WHERE status='scheduled' AND (run_id IS NULL OR version=1)) THEN
                RAISE EXCEPTION 'Cancel or drain bot-set reminders before downgrading 0091';
            END IF;
        END $$;
        DELETE FROM public.bot_reminders WHERE run_id IS NULL OR conversation_id IS NOT NULL;
        DROP POLICY wakes_downgrade ON public.bot_reminders;
        REVOKE UPDATE (dispatched_at) ON public.bot_reminders FROM mantle_app;
        DROP INDEX public.bot_reminders_wake_idx;
        DROP INDEX public.bot_reminders_sdk_key;
        ALTER TABLE public.bot_reminders
            DROP CONSTRAINT bot_reminders_conversation_fkey,
            DROP CONSTRAINT bot_reminders_origin_run_check,
            DROP CONSTRAINT bot_reminders_version_check,
            DROP CONSTRAINT bot_reminders_status_check,
            DROP COLUMN dispatched_at,
            DROP COLUMN origin,
            DROP COLUMN conversation_id,
            ALTER COLUMN status SET DEFAULT 'pending',
            ALTER COLUMN run_id SET NOT NULL,
            ADD CHECK ((status='pending' AND version=1)
                OR (status='scheduled' AND version=2)
                OR (status='cancelled' AND version IN (2,3))
                OR (status IN ('dispatched','budget_exceeded','failed') AND version=3));
    """)
