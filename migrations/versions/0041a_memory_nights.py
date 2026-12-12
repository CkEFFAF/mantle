"""Keep bounded per-owner nightly checkpoints and real retrieval counts."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0041a"
down_revision = "0041"
branch_labels = None
depends_on = None

# The 0041 policy is restrictive and is ANDed with the existing tenant policy.
_IMPORT = """
    owner_kind='user' AND EXISTS (
        SELECT 1 FROM public.import_memory_sources s
        JOIN public.import_jobs j ON (j.owner_id,j.owner_kind,j.id)=(s.owner_id,s.owner_kind,s.job_id)
        WHERE j.status='undoing' AND s.owner_id=memory_items.owner_id AND s.memory_id=memory_items.id
          AND (memory_items.status='deleted' OR (memory_items.provenance->>'kind'='import'
               AND memory_items.provenance->>'import_job_id'=j.id::text))
          AND NOT EXISTS (SELECT 1 FROM public.import_memory_sources other
             WHERE other.owner_id=s.owner_id AND other.memory_id=s.memory_id AND other.job_id<>s.job_id)
    )
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.memory_nights (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
          owner_id uuid NOT NULL,
          local_day date NOT NULL,
          started_at timestamptz NOT NULL,
          phase text NOT NULL CHECK (phase IN ('items','episodes','done')),
          after_id uuid,
          totals jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(totals)='object'),
          PRIMARY KEY (owner_id,owner_kind)
        );
        ALTER TABLE public.memory_items
          ADD COLUMN recalled_runs integer NOT NULL DEFAULT 0 CHECK (recalled_runs >= 0),
          ADD COLUMN used_runs integer NOT NULL DEFAULT 0 CHECK (used_runs >= 0),
          ADD COLUMN nightly_demoted boolean NOT NULL DEFAULT false,
          DROP CONSTRAINT memory_items_superseded_fkey,
          ADD CONSTRAINT memory_items_superseded_fkey FOREIGN KEY (superseded_by, owner_kind, owner_id)
            REFERENCES public.memory_items (id,owner_kind,owner_id) ON DELETE SET NULL (superseded_by);
        CREATE INDEX memory_items_successor ON public.memory_items (owner_id,superseded_by)
          WHERE superseded_by IS NOT NULL;
        CREATE INDEX memory_items_night_page ON public.memory_items (owner_id,id) WHERE owner_kind='user';
        CREATE INDEX episodes_night_page ON public.episodes (owner_id,id) WHERE owner_kind='user';
        ALTER TABLE public.context_traces ADD COLUMN recalled_item_ids uuid[] NOT NULL DEFAULT '{}';
        GRANT UPDATE (recalled_item_ids) ON public.context_traces TO mantle_maintenance;
        GRANT SELECT (id,owner_id,owner_kind),UPDATE (recalled_runs,used_runs)
          ON public.memory_items TO mantle_maintenance;
    """)
    enable_tenant_rls("memory_nights")
    protect_owner("memory_nights")
    # Seed only from retained runs. Plain recall/search traffic is not confirmed usage.
    with maintenance():
        op.execute("""
            UPDATE public.context_traces t SET recalled_item_ids = ARRAY(
                SELECT DISTINCT (b->>'id')::uuid FROM jsonb_array_elements(t.blocks) b
                WHERE b->>'block'='recalled' AND b->>'kind' NOT IN ('episode','pin','message','plugin')
                  AND pg_catalog.pg_input_is_valid(b->>'id','uuid')
            );
            WITH counts AS (
                SELECT owner_id,k,count(*) AS recalled,
                  count(*) FILTER (WHERE k=ANY(used_item_ids)) AS used
                FROM public.context_traces CROSS JOIN LATERAL unnest(recalled_item_ids) k
                GROUP BY owner_id,k
            )
            UPDATE public.memory_items m SET recalled_runs=c.recalled,used_runs=c.used
            FROM counts c WHERE m.owner_kind='user' AND m.owner_id=c.owner_id AND m.id=c.k;
        """)
    op.execute(f"""
        REVOKE UPDATE (recalled_item_ids) ON public.context_traces FROM mantle_maintenance;
        REVOKE SELECT (id,owner_id,owner_kind),UPDATE (recalled_runs,used_runs)
          ON public.memory_items FROM mantle_maintenance;
        GRANT SELECT,INSERT,UPDATE ON public.memory_nights TO mantle_app;
        ALTER POLICY import_delete ON public.memory_items USING (
          ({_IMPORT}) OR (owner_kind='user' AND status='deleted' AND content='[deleted]'
            AND updated_at <= pg_catalog.statement_timestamp() - interval '30 days')
        );
    """)


def downgrade() -> None:
    op.execute(f"""
        DELETE FROM admin.jobs WHERE kind IN ('memory.nightly','memory.schedule','memory.expire_questions');
        ALTER POLICY import_delete ON public.memory_items USING ({_IMPORT});
        DROP TABLE public.memory_nights;
        DROP INDEX public.memory_items_successor;
        DROP INDEX public.memory_items_night_page;
        DROP INDEX public.episodes_night_page;
        ALTER TABLE public.context_traces DROP COLUMN recalled_item_ids;
        ALTER TABLE public.memory_items
          DROP CONSTRAINT memory_items_superseded_fkey,
          ADD CONSTRAINT memory_items_superseded_fkey FOREIGN KEY (superseded_by, owner_kind, owner_id)
            REFERENCES public.memory_items (id,owner_kind,owner_id),
          DROP COLUMN recalled_runs, DROP COLUMN used_runs, DROP COLUMN nightly_demoted;
    """)
