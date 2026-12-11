"""Store and index episodes, and convert existing conversation summaries."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, maintenance, protect_owner

revision = "0037"
down_revision = "0036a"
branch_labels = None
depends_on = None

_DUE = "due_conversation_episodes(timestamptz, integer)"
_DEFER = "defer_episode_job(bigint, integer, timestamptz, timestamptz)"
_ENQUEUE = "enqueue(text, text, uuid, jsonb, integer, timestamptz, integer, text, timestamptz)"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.runs ADD COLUMN episode_request text;

        CREATE TABLE public.episodes (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          source_kind text NOT NULL CHECK (source_kind IN ('conversation', 'run', 'agent_session', 'import')),
          source_id uuid NOT NULL,
          thread_id uuid,
          through_message_id uuid,
          input_through_message_id uuid,
          legacy_summary boolean NOT NULL DEFAULT false,
          started_at timestamptz NOT NULL,
          ended_at timestamptz NOT NULL CHECK (ended_at >= started_at),
          title text NOT NULL CHECK (pg_catalog.char_length(title) BETWEEN 1 AND 120),
          summary text NOT NULL CHECK (pg_catalog.char_length(summary) BETWEEN 1 AND 4000),
          message_ids uuid[] NOT NULL CHECK (pg_catalog.array_position(message_ids, NULL) IS NULL),
          trust public.trust_level NOT NULL,
          provenance jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(provenance) = 'object'),
          status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
          last_used_at timestamptz,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          search tsvector GENERATED ALWAYS AS (pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
            public.mantle_search_text(title || ' ' || summary))) STORED,
          UNIQUE (id, owner_kind, owner_id),
          FOREIGN KEY (scope_id, owner_kind, owner_id) REFERENCES public.scopes (id, owner_kind, owner_id),
          CHECK (thread_id IS NULL OR (legacy_summary AND source_kind = 'conversation')),
          CHECK (input_through_message_id IS NULL AND through_message_id IS NULL OR
            (input_through_message_id IS NOT NULL AND through_message_id IS NOT NULL AND
              input_through_message_id >= through_message_id)),
          CHECK (legacy_summary OR through_message_id IS NOT DISTINCT FROM
            message_ids[pg_catalog.cardinality(message_ids)])
        );
        CREATE INDEX episodes_owner_scope_idx ON public.episodes (owner_id, scope_id, ended_at DESC, id DESC);
        CREATE INDEX episodes_owner_source_idx ON public.episodes
          (owner_id, source_kind, source_id, through_message_id DESC NULLS LAST) WHERE thread_id IS NULL;
        CREATE INDEX episodes_search_idx ON public.episodes USING gin (search);
        CREATE INDEX episodes_messages_idx ON public.episodes USING gin (message_ids);

        CREATE TABLE public.episode_embeddings (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          episode_id uuid NOT NULL,
          model text NOT NULL CHECK (model ~ '^[A-Za-z0-9_.:/-]{1,128}$'),
          dim integer NOT NULL CHECK (dim BETWEEN 1 AND 4096),
          embedding public.vector NOT NULL CHECK (public.vector_dims(embedding) = dim),
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, episode_id, model),
          FOREIGN KEY (episode_id, owner_kind, owner_id)
            REFERENCES public.episodes (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX episode_embeddings_1024_idx ON public.episode_embeddings
          USING hnsw ((embedding::public.vector(1024)) public.vector_cosine_ops) WHERE dim = 1024;
    """)
    for table in ("episodes", "episode_embeddings"):
        enable_tenant_rls(table)
        allow_group_writes(table)
        protect_owner(table)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.episodes TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.episode_embeddings TO mantle_app")
    op.execute("GRANT SELECT, INSERT ON public.episodes TO mantle_maintenance")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_ENQUEUE} TO mantle_maintenance")
    with maintenance():
        _backfill_summaries()
    op.execute("REVOKE INSERT ON public.episodes FROM mantle_maintenance")
    op.execute(f"REVOKE EXECUTE ON FUNCTION admin.{_ENQUEUE} FROM mantle_maintenance")
    _add_discovery()
    _add_deferral()
    _add_invalidation()


def _add_invalidation() -> None:
    op.execute("""
        CREATE FUNCTION public.invalidate_episodes() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
          source record;
          revision bigint;
          tail_id uuid;
          available_at timestamptz;
          after_id uuid;
        BEGIN
          -- The existing summary trigger increments the revision for text and status changes.
          IF OLD.text IS NOT DISTINCT FROM NEW.text AND OLD.status = NEW.status THEN
            UPDATE public.conversations SET summary_revision = summary_revision + 1
            WHERE (owner_id, owner_kind, id) = (OLD.owner_id, OLD.owner_kind, OLD.conversation_id);
            DELETE FROM public.summaries WHERE (owner_id, owner_kind, conversation_id) =
              (OLD.owner_id, OLD.owner_kind, OLD.conversation_id) AND upto_message_id >= OLD.id;
          END IF;
          SELECT c.summary_revision INTO revision FROM public.conversations AS c
          WHERE (c.owner_id, c.owner_kind, c.id) = (OLD.owner_id, OLD.owner_kind, OLD.conversation_id)
          FOR NO KEY UPDATE;
          DELETE FROM public.episodes AS e
          WHERE (e.owner_id, e.owner_kind) = (OLD.owner_id, OLD.owner_kind) AND (
            (e.source_kind = 'conversation' AND e.source_id = OLD.conversation_id
              AND e.input_through_message_id >= OLD.id AND (e.thread_id IS NULL OR e.thread_id = OLD.thread_id)
            ) OR (e.source_kind = 'import' AND e.message_ids @> ARRAY[OLD.id])
          );
          FOR source IN
            SELECT DISTINCT e.source_kind, e.source_id, r.bot_id, r.ended_at,
              r.checkpoint->>'acp_session' AS session_id
            FROM public.episodes AS e JOIN public.runs AS r ON
              (r.owner_id, r.owner_kind, r.id) = (e.owner_id, e.owner_kind, e.source_id)
            WHERE (e.owner_id, e.owner_kind) = (OLD.owner_id, OLD.owner_kind)
              AND e.source_kind IN ('run', 'agent_session') AND e.message_ids @> ARRAY[OLD.id]
          LOOP
            tail_id := source.source_id;
            available_at := source.ended_at;
            IF source.source_kind = 'run' THEN
              DELETE FROM public.episodes AS e WHERE (e.owner_id, e.owner_kind, e.source_id) =
                (OLD.owner_id, OLD.owner_kind, source.source_id)
                AND e.source_kind = 'run' AND e.input_through_message_id >= OLD.id;
            ELSE
              DELETE FROM public.episodes AS e USING public.runs AS r, public.tasks AS t
              WHERE (e.owner_id, e.owner_kind) = (OLD.owner_id, OLD.owner_kind)
                AND (r.owner_id, r.owner_kind, r.id) = (e.owner_id, e.owner_kind, e.source_id)
                AND (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
                AND e.source_kind = 'agent_session'
                AND t.conversation_id = OLD.conversation_id AND r.bot_id = source.bot_id
                AND r.checkpoint->>'acp_session' = source.session_id;
              SELECT r.id, r.ended_at + INTERVAL '30 minutes' INTO tail_id, available_at
              FROM public.runs AS r JOIN public.tasks AS t ON
                (t.owner_id, t.owner_kind, t.id) = (r.owner_id, r.owner_kind, r.task_id)
              WHERE (r.owner_id, r.owner_kind) = (OLD.owner_id, OLD.owner_kind)
                AND t.conversation_id = OLD.conversation_id AND r.bot_id = source.bot_id
                AND r.ended_at IS NOT NULL AND r.checkpoint->>'acp_session' = source.session_id
              ORDER BY r.ended_at DESC, r.id DESC LIMIT 1;
            END IF;
            SELECT e.through_message_id INTO after_id FROM public.episodes AS e
            WHERE (e.owner_id, e.owner_kind, e.source_id) = (OLD.owner_id, OLD.owner_kind, tail_id)
              AND e.source_kind = source.source_kind
            ORDER BY e.through_message_id DESC NULLS LAST LIMIT 1;
            IF tail_id IS NOT NULL AND available_at IS NOT NULL THEN
              PERFORM admin.enqueue('background', 'episode.close', OLD.owner_id,
                pg_catalog.jsonb_strip_nulls(pg_catalog.jsonb_build_object('source_kind', source.source_kind,
                  'source_id', tail_id, 'after_id', after_id, 'revision', revision::text)),
                0, available_at, 10, 'episode.close:' || source.source_kind || ':' || tail_id::text ||
                COALESCE(':' || after_id::text, '') || ':rev:' || revision::text, pg_catalog.statement_timestamp());
            END IF;
          END LOOP;
          RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION public.invalidate_episodes() FROM PUBLIC;
        -- The existing summary trigger locks the conversation first, fencing in-flight episode saves.
        CREATE TRIGGER messages_purge_episodes AFTER UPDATE OF text, status, trust, provenance ON public.messages
        FOR EACH ROW WHEN (OLD.status = 'complete' AND (OLD.text IS DISTINCT FROM NEW.text
          OR OLD.status IS DISTINCT FROM NEW.status OR OLD.trust IS DISTINCT FROM NEW.trust
          OR OLD.provenance IS DISTINCT FROM NEW.provenance)) EXECUTE FUNCTION public.invalidate_episodes();
    """)


def _backfill_summaries() -> None:
    op.execute(r"""
        WITH copied AS (
          INSERT INTO public.episodes (
            id, owner_kind, owner_id, scope_id, source_kind, source_id, thread_id,
            through_message_id, input_through_message_id, legacy_summary, started_at, ended_at, title, summary,
            message_ids, trust, provenance, created_at, updated_at
          )
          SELECT s.id, s.owner_kind, s.owner_id, c.scope_id, 'conversation', c.id, s.thread_id,
            s.upto_message_id, s.upto_message_id, true, COALESCE(coverage.first_at, boundary.created_at),
            GREATEST(COALESCE(coverage.last_at, boundary.created_at), coverage.first_at),
            COALESCE(NULLIF(pg_catalog.left(pg_catalog.btrim(pg_catalog.split_part(s.content, chr(10), 1)), 120), ''),
                'Conversation summary'),
            COALESCE(NULLIF(pg_catalog.btrim(pg_catalog.left(clipped.content, COALESCE(NULLIF(
              pg_catalog.regexp_instr(clipped.content,
                U&'[\3040-\30ff\3400-\9fff]|(?:(?![\3040-\30ff\3400-\9fff])[[:alnum:]])+', 1, 301) - 1, -1),
              4000))), ''), 'Conversation summary'),
            COALESCE(coverage.ids, ARRAY[]::uuid[]), GREATEST(s.trust, coverage.lowest_trust),
            CASE WHEN s.provenance ? 'kind' AND s.provenance ? 'ref' THEN s.provenance
              ELSE pg_catalog.jsonb_build_object('kind', 'unknown', 'ref', 'summary:' || s.id::text) END,
            s.created_at, s.created_at
          FROM public.summaries AS s
          JOIN public.conversations AS c ON (c.owner_id, c.owner_kind, c.id) = (s.owner_id, s.owner_kind, s.conversation_id)
          JOIN public.messages AS boundary ON (boundary.owner_id, boundary.owner_kind, boundary.id) = (
            s.owner_id, s.owner_kind, s.upto_message_id)
          CROSS JOIN LATERAL (SELECT pg_catalog.left(pg_catalog.btrim(s.content), 4000) AS content) AS clipped
          CROSS JOIN LATERAL (
            SELECT pg_catalog.array_agg(m.id ORDER BY m.id) AS ids,
              pg_catalog.min(m.created_at) AS first_at, pg_catalog.max(m.created_at) AS last_at,
              pg_catalog.max(m.trust::public.trust_level) AS lowest_trust
            FROM public.messages AS m
            WHERE (m.owner_id, m.owner_kind, m.conversation_id) = (s.owner_id, s.owner_kind, s.conversation_id)
              AND (s.thread_id IS NULL OR m.thread_id = s.thread_id) AND m.id <= s.upto_message_id
              AND m.status = 'complete' AND m.text <> ''
          ) AS coverage
          RETURNING id, owner_id, created_at
        )
        SELECT admin.enqueue('interactive', 'memory.embed', owner_id,
          pg_catalog.jsonb_build_object('episode_id', id), 0, created_at, 10,
          'memory.embed:episode:' || id::text, created_at) FROM copied;
    """)


def _add_discovery() -> None:
    op.execute("""
        CREATE FUNCTION admin.due_conversation_episodes(p_before timestamptz, p_limit integer)
        RETURNS TABLE (owner_id uuid, conversation_id uuid, revision bigint, after_id uuid, through_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT c.owner_id, c.id, c.summary_revision, previous.through_message_id, boundary.id
          FROM public.conversations AS c
          LEFT JOIN LATERAL (
            SELECT e.through_message_id FROM public.episodes AS e
            WHERE (e.owner_id, e.owner_kind, e.source_id) = (c.owner_id, c.owner_kind, c.id)
              AND e.source_kind = 'conversation' AND e.thread_id IS NULL
            ORDER BY e.through_message_id DESC NULLS LAST LIMIT 1
          ) AS previous ON true
          CROSS JOIN LATERAL (
            SELECT m.id FROM public.messages AS m
            WHERE (m.owner_id, m.owner_kind, m.conversation_id) = (c.owner_id, c.owner_kind, c.id)
              AND m.status = 'complete' AND m.text <> ''
              AND (previous.through_message_id IS NULL OR m.id > previous.through_message_id)
              AND NOT EXISTS (
                SELECT FROM public.messages AS pending
                WHERE (pending.owner_id, pending.owner_kind, pending.conversation_id) = (c.owner_id, c.owner_kind, c.id)
                  AND pending.status = 'streaming' AND pending.id <= m.id
              )
            ORDER BY m.id DESC LIMIT 1
          ) AS boundary
          WHERE c.owner_kind = 'user' AND c.archived_at IS NULL AND c.last_message_at <= p_before
            AND NOT EXISTS (SELECT FROM admin.jobs AS j WHERE j.idempotency_key = (
              'episode.close:conversation:' || c.id::text || ':' || c.summary_revision::text || ':' ||
              COALESCE(previous.through_message_id::text, 'start') || ':' || boundary.id::text
            ))
          ORDER BY c.last_message_at, c.id LIMIT LEAST(GREATEST(p_limit, 1), 100)
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
    """)
    op.execute(f"ALTER FUNCTION admin.{_DUE} OWNER TO mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_DUE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_DUE} TO mantle_app")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")


def _add_deferral() -> None:
    op.execute("""
        CREATE FUNCTION admin.defer_episode_job(p_id bigint, p_attempt integer, p_now timestamptz, p_after timestamptz)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH original AS (
            DELETE FROM admin.jobs AS j WHERE j.id = p_id AND j.attempts = p_attempt
              AND j.owner_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
              AND j.completed_at IS NULL AND j.locked_until > p_now AND p_after > p_now
              AND (j.kind = 'episode.close' OR (j.kind = 'memory.embed' AND j.payload ? 'episode_id'))
            RETURNING *
          ), replacement AS (
            INSERT INTO admin.jobs (lane, kind, owner_id, payload, priority, run_after,
              max_attempts, idempotency_key, created_at)
            SELECT lane, kind, owner_id, payload, priority, p_after,
              max_attempts - attempts + 1, idempotency_key, created_at FROM original RETURNING id
          )
          SELECT EXISTS (SELECT FROM replacement)
        $$;
    """)
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_DEFER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_DEFER} TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TRIGGER messages_purge_episodes ON public.messages")
    op.execute("DROP FUNCTION public.invalidate_episodes()")
    op.execute(f"DROP FUNCTION admin.{_DEFER}")
    op.execute(f"DROP FUNCTION admin.{_DUE}")
    op.execute(
        "DELETE FROM admin.jobs WHERE kind = 'episode.close' OR (kind = 'memory.embed' AND payload ? 'episode_id')"
    )
    op.execute("DROP TABLE public.episode_embeddings")
    op.execute("DROP TABLE public.episodes")
    op.execute("ALTER TABLE public.runs DROP COLUMN episode_request")
