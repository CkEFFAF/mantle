"""One ranking of metrics for every project of an owner (0024 §3.2)."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0124"
down_revision = "0123"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_scoring (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          score jsonb NOT NULL
            CHECK (jsonb_typeof(score) = 'object' AND octet_length(score::text) <= 8192),
          version integer NOT NULL DEFAULT 1,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind)
        );
        GRANT SELECT, INSERT, UPDATE ON public.research_scoring TO mantle_app;
    """)
    enable_tenant_rls("research_scoring")
    protect_owner("research_scoring")
    with maintenance():
        # The ranking made last becomes the one for all; projects that said the same follow it,
        # and keep only their gate. A project with another ranking keeps its own.
        op.execute("""
            INSERT INTO public.research_scoring (owner_kind, owner_id, score, updated_at)
            SELECT DISTINCT ON (owner_id) owner_kind, owner_id, (spec->'score') - 'gate', updated_at
            FROM public.research_records
            WHERE subject = 'project' AND jsonb_typeof(spec->'score'->'order') = 'array'
            ORDER BY owner_id, updated_at DESC, scope_id
        """)
        op.execute("""
            UPDATE public.research_records r
            SET version = r.version + 1,
                spec = CASE WHEN jsonb_typeof(r.spec->'score'->'gate') = 'object'
                    THEN jsonb_set(r.spec, '{score}', (r.spec->'score') - 'order' - 'mean')
                    ELSE r.spec - 'score' END
            FROM public.research_scoring s
            WHERE s.owner_id = r.owner_id AND s.owner_kind = r.owner_kind
              AND r.subject = 'project' AND (r.spec->'score') - 'gate' = s.score
        """)


def downgrade() -> None:
    with maintenance():
        # The version before knows no ranking for all: every project that follows it gets a copy.
        op.execute("""
            UPDATE public.research_records r
            SET version = r.version + 1,
                spec = jsonb_set(r.spec, '{score}', s.score || COALESCE(r.spec->'score', '{}'))
            FROM public.research_scoring s
            WHERE s.owner_id = r.owner_id AND s.owner_kind = r.owner_kind
              AND r.subject = 'project' AND r.spec->'score'->'order' IS NULL
        """)
    op.execute("DROP TABLE public.research_scoring")
