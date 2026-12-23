"""Quick threads ("问一句", 0007 §4.2): a conversation kind hidden from lists that expires.

The expiry is a per-conversation background job (``conversation.quick.expire``): archived after
7 days without messages, messages redacted 30 days later, unless kept as a normal chat.
"""

from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.conversations DROP CONSTRAINT conversations_kind_check;
        ALTER TABLE public.conversations ADD CONSTRAINT conversations_kind_check
            CHECK (kind IN ('direct', 'project', 'group', 'quick'));
        CREATE INDEX conversations_quick_idx ON public.conversations (owner_id, created_at)
            WHERE kind = 'quick';
    """)


def downgrade() -> None:
    # Older builds list every conversation: keep quick threads as archived normal chats.
    op.execute("""
        CREATE POLICY quick_downgrade ON public.conversations FOR ALL TO CURRENT_USER
            USING (true) WITH CHECK (true);
        UPDATE public.conversations SET
            kind = CASE WHEN pg_catalog.strpos(scope_id, '/project:') > 0
                        THEN 'project' ELSE 'direct' END,
            archived_at = COALESCE(archived_at, now())
        WHERE kind = 'quick';
        DROP POLICY quick_downgrade ON public.conversations;
        DELETE FROM admin.jobs WHERE kind = 'conversation.quick.expire';
        DROP INDEX public.conversations_quick_idx;
        ALTER TABLE public.conversations DROP CONSTRAINT conversations_kind_check;
        ALTER TABLE public.conversations ADD CONSTRAINT conversations_kind_check
            CHECK (kind IN ('direct', 'project', 'group'));
    """)
