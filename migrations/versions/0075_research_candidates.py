"""Reviewable research tool candidates. Acceptance cannot dispatch or mutate a run."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_candidates (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL CHECK (char_length(scope_id)<=1024),
            bot_id uuid NOT NULL,
            run_id uuid NOT NULL,
            tool text NOT NULL CHECK (tool IN (
                'research.idea.create','research.variant.derive','research.finding.add',
                'research.finding.update','research.claim.update','research.queue.submit',
                'research.queue.reorder','research.run.stop','research.baseline.register',
                'research.test_eval.request','research.board.design','research.snapshot.create'
            )),
            fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
            proposal jsonb NOT NULL CHECK (jsonb_typeof(proposal)='object'
                 AND proposal<>'{}'::jsonb AND octet_length(proposal::text)<=65536),
            status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected')),
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL,
            decided_at timestamptz,
            CHECK ((status='pending' AND version=1 AND decided_at IS NULL)
                OR (status<>'pending' AND version=2 AND decided_at IS NOT NULL)),
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,run_id,scope_id,tool,fingerprint),
            FOREIGN KEY (scope_id,owner_kind,owner_id)
                REFERENCES public.scopes(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (run_id,owner_kind,owner_id)
                REFERENCES public.runs(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE INDEX research_candidates_scope_idx
            ON public.research_candidates(owner_id,scope_id,created_at DESC,id DESC);
    """)
    enable_tenant_rls("research_candidates")
    protect_owner("research_candidates")
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (status,version,decided_at)
            ON public.research_candidates TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.research_candidates")
