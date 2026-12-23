"""Long texts one bot gives another, kept word for word (0015 §4.1)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.handoff_documents (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            task_id uuid NOT NULL,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
            body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 200000),
            trust text NOT NULL CHECK (trust IN ('internal','untrusted')),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            FOREIGN KEY (task_id,owner_kind,owner_id)
                REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE INDEX handoff_documents_task_idx
            ON public.handoff_documents (owner_id,task_id,created_at);
    """)
    enable_tenant_rls("handoff_documents")
    protect_owner("handoff_documents")
    op.execute("GRANT SELECT,INSERT ON public.handoff_documents TO mantle_app")


def downgrade() -> None:
    # The older version has no place for these texts; the tasks and chats that name them stay.
    op.execute("DROP TABLE public.handoff_documents")
