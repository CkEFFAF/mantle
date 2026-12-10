"""Add conversations, threads, messages and summaries (m20 §2)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.conversations (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('direct', 'project', 'group')),
          scope_id text COLLATE "C" NOT NULL,
          title text CHECK (pg_catalog.char_length(title) BETWEEN 1 AND 200),
          bot_ids uuid[] NOT NULL DEFAULT '{}' CHECK (pg_catalog.cardinality(bot_ids) <= 20),
          members jsonb NOT NULL DEFAULT '[]' CHECK (pg_catalog.jsonb_typeof(members) = 'array'),
          pinned jsonb NOT NULL DEFAULT '[]' CHECK (pg_catalog.jsonb_typeof(pinned) = 'array'),
          archived_at timestamptz,
          last_message_at timestamptz,
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT conversations_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT conversations_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX conversations_owner_recent_idx ON public.conversations "
        "(owner_id, last_message_at DESC NULLS LAST, id) WHERE archived_at IS NULL"
    )
    enable_tenant_rls("conversations")
    protect_owner("conversations")
    op.execute(
        "ALTER TABLE public.tasks ADD CONSTRAINT tasks_conversation_task_key "
        "UNIQUE (owner_id, owner_kind, conversation_id, id)"
    )

    op.execute(
        """
        CREATE TABLE public.messages (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          thread_id uuid,
          author_kind text NOT NULL CHECK (author_kind IN ('user', 'bot', 'system')),
          author_id uuid,
          role text NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system')),
          content jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(content) = 'array'
            AND pg_catalog.octet_length(content::text) <= 262144),
          text text NOT NULL DEFAULT '' CHECK (pg_catalog.char_length(text) <= 100000),
          task_id uuid,
          run_id uuid,
          reply_to uuid,
          status text NOT NULL CHECK (status IN ('streaming', 'complete', 'failed', 'redacted')),
          trust text NOT NULL DEFAULT 'internal'
            CHECK (trust IN ('trusted', 'internal', 'untrusted')),
          provenance jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(provenance) = 'object'),
          edited_at timestamptz,
          created_at timestamptz NOT NULL,
          search tsvector GENERATED ALWAYS AS (
            pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
              public.mantle_search_text(text))
          ) STORED,
          CONSTRAINT messages_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT messages_conversation_message_key
            UNIQUE (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT messages_conversation_fkey FOREIGN KEY (conversation_id, owner_kind, owner_id)
            REFERENCES public.conversations (id, owner_kind, owner_id),
          CONSTRAINT messages_task_fkey FOREIGN KEY (owner_id, owner_kind, conversation_id, task_id)
            REFERENCES public.tasks (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT messages_run_fkey FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.runs (id, owner_kind, owner_id),
          CONSTRAINT messages_reply_fkey
            FOREIGN KEY (owner_id, owner_kind, conversation_id, reply_to)
            REFERENCES public.messages (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT messages_author_check CHECK ((author_kind = 'system') = (author_id IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX messages_owner_conversation_idx ON public.messages "
        "(owner_id, conversation_id, id DESC)"
    )
    op.execute("CREATE INDEX messages_search_idx ON public.messages USING gin (search)")
    enable_tenant_rls("messages")
    protect_owner("messages")

    op.execute(
        """
        CREATE TABLE public.threads (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          root_message_id uuid NOT NULL,
          task_id uuid,
          title text CHECK (pg_catalog.char_length(title) <= 200),
          created_at timestamptz NOT NULL,
          CONSTRAINT threads_conversation_thread_key
            UNIQUE (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT threads_conversation_fkey FOREIGN KEY (conversation_id, owner_kind, owner_id)
            REFERENCES public.conversations (id, owner_kind, owner_id),
          CONSTRAINT threads_root_fkey
            FOREIGN KEY (owner_id, owner_kind, conversation_id, root_message_id)
            REFERENCES public.messages (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT threads_task_fkey
            FOREIGN KEY (owner_id, owner_kind, conversation_id, task_id)
            REFERENCES public.tasks (owner_id, owner_kind, conversation_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX threads_owner_conversation_idx ON public.threads (owner_id, conversation_id)"
    )
    enable_tenant_rls("threads")
    protect_owner("threads")
    op.execute(
        "ALTER TABLE public.messages ADD CONSTRAINT messages_thread_fkey "
        "FOREIGN KEY (owner_id, owner_kind, conversation_id, thread_id) "
        "REFERENCES public.threads (owner_id, owner_kind, conversation_id, id)"
    )

    op.execute(
        """
        CREATE TABLE public.summaries (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          thread_id uuid,
          upto_message_id uuid NOT NULL,
          content text NOT NULL CHECK (pg_catalog.char_length(content) BETWEEN 1 AND 20000),
          model text CHECK (pg_catalog.char_length(model) <= 128),
          kind text NOT NULL CHECK (kind IN ('idle', 'manual', 'rolling')),
          created_at timestamptz NOT NULL,
          CONSTRAINT summaries_conversation_fkey FOREIGN KEY (conversation_id, owner_kind, owner_id)
            REFERENCES public.conversations (id, owner_kind, owner_id),
          CONSTRAINT summaries_thread_fkey
            FOREIGN KEY (owner_id, owner_kind, conversation_id, thread_id)
            REFERENCES public.threads (owner_id, owner_kind, conversation_id, id),
          CONSTRAINT summaries_boundary_fkey
            FOREIGN KEY (owner_id, owner_kind, conversation_id, upto_message_id)
            REFERENCES public.messages (owner_id, owner_kind, conversation_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX summaries_owner_conversation_idx ON public.summaries "
        "(owner_id, conversation_id, created_at DESC)"
    )
    enable_tenant_rls("summaries")
    protect_owner("summaries")

    op.execute("GRANT SELECT, INSERT, UPDATE ON public.conversations TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.messages TO mantle_app")
    op.execute("GRANT SELECT, INSERT ON public.threads TO mantle_app")
    op.execute("GRANT SELECT, INSERT ON public.summaries TO mantle_app")
    # Migration 0028 allowed conversation identifiers before the table existed. Keep
    # those tasks intact while enforcing the link for new writes.
    op.execute(
        "ALTER TABLE public.tasks ADD CONSTRAINT tasks_conversation_fkey "
        "FOREIGN KEY (conversation_id, owner_kind, owner_id) "
        "REFERENCES public.conversations (id, owner_kind, owner_id) NOT VALID"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.tasks DROP CONSTRAINT tasks_conversation_fkey")
    op.execute("DROP TABLE public.summaries")
    op.execute("ALTER TABLE public.messages DROP CONSTRAINT messages_thread_fkey")
    op.execute("DROP TABLE public.threads")
    op.execute("DROP TABLE public.messages")
    op.execute("ALTER TABLE public.tasks DROP CONSTRAINT tasks_conversation_task_key")
    op.execute("DROP TABLE public.conversations")
