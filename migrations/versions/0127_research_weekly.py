"""The weekly report the bots write: one issue a week, from a list the server picked (0027)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0127"
down_revision = "0126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_weeklies (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL CHECK (char_length(scope_id) <= 1024),
          period_start timestamptz NOT NULL,
          period_end timestamptz NOT NULL CHECK (period_end > period_start),
          data jsonb NOT NULL
            CHECK (jsonb_typeof(data) = 'object' AND octet_length(data::text) <= 524288),
          parts jsonb NOT NULL DEFAULT '{}'
            CHECK (jsonb_typeof(parts) = 'object' AND octet_length(parts::text) <= 262144),
          task_id uuid,
          started_at timestamptz,
          done_at timestamptz,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          UNIQUE (owner_id, scope_id, period_end),
          FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes(id, owner_kind, owner_id) ON DELETE CASCADE
        );
        GRANT SELECT, INSERT,
              UPDATE (period_start, data, parts, task_id, started_at, done_at, updated_at)
          ON public.research_weeklies TO mantle_app;
        ALTER TABLE public.research_automation
          ADD COLUMN weekly_day smallint DEFAULT 1 CHECK (weekly_day BETWEEN 0 AND 6),
          ADD COLUMN weekly_at smallint NOT NULL DEFAULT 1020
            CHECK (weekly_at BETWEEN 0 AND 1439);
        ALTER TABLE public.research_automation_work
          DROP CONSTRAINT research_automation_work_kind_check,
          ADD CONSTRAINT research_automation_work_kind_check
            CHECK (kind IN ('analysis','review','look','weekly'));
    """)
    enable_tenant_rls("research_weeklies")
    protect_owner("research_weeklies")


def downgrade() -> None:
    op.execute("""
        DELETE FROM public.research_automation_work WHERE kind = 'weekly';
        ALTER TABLE public.research_automation_work
          DROP CONSTRAINT research_automation_work_kind_check,
          ADD CONSTRAINT research_automation_work_kind_check
            CHECK (kind IN ('analysis','review','look'));
        ALTER TABLE public.research_automation DROP COLUMN weekly_day, DROP COLUMN weekly_at;
        DROP TABLE public.research_weeklies;
    """)
