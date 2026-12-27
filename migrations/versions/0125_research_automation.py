"""How much of research goes on by itself, and what was started for it (0026)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0125"
down_revision = "0124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_automation (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          level text NOT NULL CHECK (level IN ('standard','high')),
          analyst_id uuid,
          reviewer_id uuid,
          review_at smallint NOT NULL DEFAULT 0 CHECK (review_at BETWEEN 0 AND 1439),
          zone text CHECK (char_length(zone) BETWEEN 1 AND 64),
          look_at integer[] NOT NULL DEFAULT '{}'
            CHECK (cardinality(look_at) <= 12 AND 0 < ALL (look_at)),
          since timestamptz NOT NULL,
          version integer NOT NULL DEFAULT 1,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind),
          FOREIGN KEY (analyst_id, owner_kind, owner_id)
            REFERENCES public.bots(id, owner_kind, owner_id) ON DELETE SET NULL (analyst_id),
          FOREIGN KEY (reviewer_id, owner_kind, owner_id)
            REFERENCES public.bots(id, owner_kind, owner_id) ON DELETE SET NULL (reviewer_id)
        );
        CREATE TABLE public.research_automation_work (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL CHECK (char_length(scope_id) <= 1024),
          kind text NOT NULL CHECK (kind IN ('analysis','review','look')),
          key text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 64),
          outcome text NOT NULL CHECK (outcome IN ('sent','empty','limited')),
          task_id uuid,
          at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, scope_id, kind, key),
          CHECK ((outcome = 'sent') = (task_id IS NOT NULL)),
          FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes(id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX research_automation_work_at_idx
          ON public.research_automation_work (owner_id, at DESC);
        GRANT SELECT, INSERT, UPDATE ON public.research_automation TO mantle_app;
        GRANT SELECT, INSERT ON public.research_automation_work TO mantle_app;
        ALTER TABLE public.research_queue_items ADD COLUMN course jsonb
          CHECK (jsonb_typeof(course) = 'object' AND octet_length(course::text) <= 2048);
        ALTER TABLE public.research_candidates
          ADD COLUMN auto boolean NOT NULL DEFAULT false,
          ADD CONSTRAINT research_candidates_auto_check CHECK (NOT auto OR status = 'accepted');
        GRANT UPDATE (auto) ON public.research_candidates TO mantle_app;
    """)
    for table in ("research_automation", "research_automation_work"):
        enable_tenant_rls(table)
        protect_owner(table)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.research_candidates
          DROP CONSTRAINT research_candidates_auto_check, DROP COLUMN auto;
        ALTER TABLE public.research_queue_items DROP COLUMN course;
        DROP TABLE public.research_automation_work;
        DROP TABLE public.research_automation;
    """)
