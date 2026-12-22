"""Recurring exams: daily or weekly quiz, monthly exam and the sprint before a date (L-11)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_exam_plans (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('quiz','monthly','sprint')),
          enabled boolean NOT NULL,
          weekday integer CHECK (weekday BETWEEN 0 AND 6),
          at_time text NOT NULL CHECK (at_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
          time_zone text NOT NULL CHECK (char_length(time_zone) BETWEEN 1 AND 80),
          minutes integer NOT NULL CHECK (minutes IN (5,10,20)),
          book_id uuid,
          target_date date,
          next_due_at timestamptz,
          due_at timestamptz,
          due_count integer NOT NULL DEFAULT 0 CHECK (due_count BETWEEN 0 AND 30),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          UNIQUE (owner_id, owner_kind, kind),
          CHECK (kind <> 'sprint' OR (book_id IS NOT NULL AND target_date IS NOT NULL)),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.learn_exam_plans TO mantle_app;
    """)
    enable_tenant_rls("learn_exam_plans")
    protect_owner("learn_exam_plans")


def downgrade() -> None:
    op.execute("DROP TABLE public.learn_exam_plans")
