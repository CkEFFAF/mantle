"""Add memory tiers, lineage and questions for the episode writer."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, maintenance, protect_owner

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.memory_items
          ADD COLUMN tier text NOT NULL DEFAULT 'observed'
            CHECK (tier IN ('confirmed', 'observed', 'tentative')),
          ADD COLUMN episode_id uuid,
          ADD COLUMN statement_at timestamptz,
          ADD CONSTRAINT memory_items_episode_fkey
            FOREIGN KEY (episode_id, owner_kind, owner_id)
              REFERENCES public.episodes (id, owner_kind, owner_id)
              ON DELETE SET NULL (episode_id),
          DROP CONSTRAINT memory_items_status_check,
          ADD CONSTRAINT memory_items_status_check
            CHECK (status IN ('active', 'superseded', 'expired', 'archived', 'deleted'));
        CREATE INDEX memory_items_owner_episode_idx ON public.memory_items (owner_id, episode_id)
          WHERE episode_id IS NOT NULL;
        GRANT SELECT (trust, provenance, owner_kind, owner_id, updated_at), UPDATE (tier, statement_at)
          ON public.memory_items TO mantle_maintenance;
    """)
    with maintenance():
        op.execute("""
            UPDATE public.memory_items SET statement_at = updated_at, tier = CASE
              WHEN trust = 'untrusted'
                OR COALESCE(provenance->>'kind', '') NOT IN
                  ('system', 'user', 'bot', 'tool', 'provider', 'web', 'email', 'file',
                   'import', 'device', 'agent')
                OR COALESCE(provenance->>'ref', '') !~
                  '^[a-z][a-z0-9_-]{0,31}:[a-zA-Z0-9._-]{1,128}(#[a-zA-Z0-9._-]{1,128})?$'
                OR (provenance->>'kind' = 'user' AND
                  (owner_kind <> 'user' OR provenance->>'ref' <> 'user:' || owner_id::text))
                THEN 'tentative'
              WHEN trust = 'trusted' AND provenance->>'kind' = 'user' THEN 'confirmed'
              ELSE 'observed'
            END
        """)
    op.execute("""
        REVOKE SELECT (trust, provenance, owner_kind, owner_id, updated_at), UPDATE (tier, statement_at)
          ON public.memory_items FROM mantle_maintenance
    """)
    _writer_tables()
    _settle_writer_job()


def _writer_tables() -> None:
    op.execute("""
        CREATE TABLE public.memory_lineage (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          memory_id uuid NOT NULL,
          op text NOT NULL CHECK (op IN ('add', 'reinforce', 'update', 'supersede', 'expire',
            'promote', 'demote', 'archive', 'edit', 'forget', 'undo')),
          before jsonb CHECK (pg_catalog.jsonb_typeof(before) = 'object'),
          after jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after) = 'object'),
          actor jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(actor) = 'object'),
          episode_id uuid,
          evidence jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(evidence) = 'array'),
          undone_by uuid,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (memory_id, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (episode_id, owner_kind, owner_id)
            REFERENCES public.episodes (id, owner_kind, owner_id) ON DELETE SET NULL (episode_id),
          FOREIGN KEY (owner_id, owner_kind, undone_by)
            REFERENCES public.memory_lineage (owner_id, owner_kind, id) ON DELETE SET NULL (undone_by)
        );
        CREATE INDEX memory_lineage_item_idx ON public.memory_lineage (owner_id, memory_id, created_at);
        CREATE INDEX memory_lineage_episode_idx ON public.memory_lineage (owner_id, episode_id, created_at)
          WHERE episode_id IS NOT NULL;
        CREATE TABLE public.memory_questions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          new_memory_id uuid,
          existing_memory_id uuid NOT NULL,
          episode_id uuid,
          reason text NOT NULL CHECK (pg_catalog.char_length(reason) BETWEEN 1 AND 240),
          original_text text NOT NULL CHECK (pg_catalog.char_length(original_text) BETWEEN 1 AND 4000),
          proposal jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(proposal) = 'object'),
          status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'expired')),
          answer text CHECK (answer IN ('use_new', 'keep_old', 'keep_both')),
          message_id uuid,
          created_at timestamptz NOT NULL,
          answered_at timestamptz,
          PRIMARY KEY (owner_id, owner_kind, id),
          UNIQUE (owner_id, message_id),
          FOREIGN KEY (existing_memory_id, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE CASCADE,
          FOREIGN KEY (new_memory_id, owner_kind, owner_id)
            REFERENCES public.memory_items (id, owner_kind, owner_id) ON DELETE SET NULL (new_memory_id),
          FOREIGN KEY (episode_id, owner_kind, owner_id)
            REFERENCES public.episodes (id, owner_kind, owner_id) ON DELETE SET NULL (episode_id),
          FOREIGN KEY (message_id, owner_kind, owner_id)
            REFERENCES public.messages (id, owner_kind, owner_id) ON DELETE SET NULL (message_id),
          CHECK ((status = 'answered' AND answer IS NOT NULL AND answered_at IS NOT NULL)
            OR (status <> 'answered' AND answer IS NULL AND answered_at IS NULL))
        );
        CREATE INDEX memory_questions_open_idx ON public.memory_questions (owner_id, created_at DESC, id)
          WHERE status = 'open';
        CREATE INDEX memory_questions_item_idx ON public.memory_questions (owner_id, existing_memory_id);
    """)
    for table in ("memory_lineage", "memory_questions"):
        enable_tenant_rls(table)
        protect_owner(table)
    allow_group_writes("memory_lineage")
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (undone_by) ON public.memory_lineage TO mantle_app;
        GRANT SELECT, INSERT, UPDATE (new_memory_id, message_id, status, answer, answered_at)
          ON public.memory_questions TO mantle_app;
    """)


def _settle_writer_job() -> None:
    op.execute("""
        CREATE FUNCTION admin.settle_memory_write(
          p_id bigint, p_attempt integer, p_episode uuid, p_now timestamptz, p_after timestamptz
        ) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE claimed admin.jobs%ROWTYPE;
        BEGIN
          SELECT * INTO claimed FROM admin.jobs AS j WHERE j.id = p_id AND j.attempts = p_attempt
            AND j.owner_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
            AND j.kind = 'memory.write' AND j.payload->>'episode_id' = p_episode::text
            AND j.locked_until > p_now AND j.completed_at IS NULL FOR UPDATE;
          IF NOT FOUND THEN RETURN false; END IF;
          IF p_after IS NULL THEN
            UPDATE admin.jobs SET completed_at = p_now, locked_until = NULL, last_error_code = NULL
              WHERE id = claimed.id;
          ELSIF p_after > p_now THEN
            DELETE FROM admin.jobs WHERE id = claimed.id;
            INSERT INTO admin.jobs (lane, kind, owner_id, payload, priority, run_after,
              max_attempts, idempotency_key, created_at)
              VALUES (claimed.lane, claimed.kind, claimed.owner_id, claimed.payload, claimed.priority,
                p_after, claimed.max_attempts - claimed.attempts + 1, claimed.idempotency_key,
                claimed.created_at);
          ELSE
            RETURN false;
          END IF;
          RETURN true;
        END $$;
        REVOKE ALL ON FUNCTION admin.settle_memory_write(bigint, integer, uuid, timestamptz, timestamptz)
          FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.settle_memory_write(bigint, integer, uuid, timestamptz, timestamptz)
          TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM admin.jobs WHERE kind = 'memory.write';
        DROP FUNCTION admin.settle_memory_write(bigint, integer, uuid, timestamptz, timestamptz);
        DROP TABLE public.memory_questions;
        DROP TABLE public.memory_lineage;
        GRANT SELECT (status), UPDATE (status) ON public.memory_items TO mantle_maintenance;
        GRANT SELECT, INSERT, DELETE ON public.memory_search_terms TO mantle_maintenance;
    """)
    with maintenance():
        op.execute("UPDATE public.memory_items SET status = 'archived' WHERE status = 'expired'")
    op.execute("""
        REVOKE SELECT, INSERT, DELETE ON public.memory_search_terms FROM mantle_maintenance;
        REVOKE SELECT (status), UPDATE (status) ON public.memory_items FROM mantle_maintenance;
        DROP INDEX public.memory_items_owner_episode_idx;
        ALTER TABLE public.memory_items
          DROP COLUMN episode_id,
          DROP COLUMN statement_at,
          DROP COLUMN tier,
          DROP CONSTRAINT memory_items_status_check,
          ADD CONSTRAINT memory_items_status_check
            CHECK (status IN ('active', 'superseded', 'archived', 'deleted'));
    """)
