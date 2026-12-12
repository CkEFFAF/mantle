"""Private anchored comments and versioned suggestions."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041f"
down_revision = "0041e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.comments (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            target_key text NOT NULL CHECK (length(target_key) BETWEEN 1 AND 128),
            item_id uuid,
            target jsonb NOT NULL CHECK (jsonb_typeof(target)='object'),
            anchor jsonb NOT NULL CHECK (jsonb_typeof(anchor)='object'),
            thread_root uuid CHECK (thread_root<>id),
            author_kind text NOT NULL CHECK (author_kind IN ('user','bot')),
            author_id uuid NOT NULL,
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 8000),
            kind text NOT NULL CHECK (kind IN ('comment','suggestion')),
            suggestion jsonb,
            bot_status text CHECK (bot_status IN ('pending','replied','cancelled')),
            status text NOT NULL CHECK (status IN ('open','resolved','accepted','rejected','orphaned')),
            trust text NOT NULL CHECK (trust='untrusted'),
            version integer NOT NULL CHECK (version>=1),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            UNIQUE (owner_id,target_key,id),
            FOREIGN KEY (owner_id,item_id) REFERENCES public.library_items(owner_id,id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,target_key,thread_root)
                REFERENCES public.comments(owner_id,target_key,id) ON DELETE CASCADE,
            CHECK (author_kind<>'user' OR author_id=owner_id),
            CHECK ((kind='suggestion')=(suggestion IS NOT NULL)),
            CHECK (kind='suggestion' OR status NOT IN ('accepted','rejected')),
            CHECK (CASE WHEN item_id IS NULL THEN
                target ? 'device_id' AND target ? 'path' AND target ? 'content_hash'
                ELSE coalesce(target->>'document_id',target->>'library_item','')=item_id::text END)
        )
    """)
    op.execute("""CREATE INDEX comments_replies ON public.comments (owner_id, thread_root)
                   WHERE thread_root IS NOT NULL""")
    enable_tenant_rls("comments")
    protect_owner("comments")
    op.execute("""
        GRANT SELECT, INSERT, DELETE, UPDATE (body,suggestion,bot_status,status,version,updated_at)
            ON public.comments TO mantle_app
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.comments")
