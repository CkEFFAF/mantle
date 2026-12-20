"""Learning exams: questions, sessions, attempts (m31 §2.7, L-11). Exam plans follow later."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None

_TABLES = ("learn_questions", "learn_sessions", "learn_attempts")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_questions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          book_id uuid NOT NULL,
          chapter_idx integer NOT NULL CHECK (chapter_idx BETWEEN -1 AND 49),
          node_id uuid,
          type text NOT NULL CHECK (type IN ('hot','blank','order','match','grid','tf','single',
            'multi','crash','short','case')),
          body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object' AND octet_length(body::text) <= 16384),
          answer jsonb,
          hints text[] NOT NULL DEFAULT '{}' CHECK (cardinality(hints) <= 3),
          explain text NOT NULL DEFAULT '' CHECK (char_length(explain) <= 800),
          status text NOT NULL CHECK (status IN ('draft','approved','retired')),
          source jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(source) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE SET NULL (node_id)
        );
        CREATE INDEX learn_questions_owner_book_idx
          ON public.learn_questions (owner_id, book_id, chapter_idx, status);

        CREATE TABLE public.learn_sessions (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('chapter','comprehensive','periodic','retry')),
          book_id uuid,
          question_ids uuid[] NOT NULL CHECK (cardinality(question_ids) BETWEEN 1 AND 30),
          config jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(config) = 'object'),
          state text NOT NULL CHECK (state IN ('running','finished','abandoned')),
          score real,
          report jsonb,
          started_at timestamptz NOT NULL,
          finished_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, book_id)
            REFERENCES public.learn_books (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_sessions_owner_started_idx ON public.learn_sessions (owner_id, started_at DESC);

        CREATE TABLE public.learn_attempts (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          session_id uuid NOT NULL,
          question_id uuid NOT NULL,
          sub_idx integer NOT NULL DEFAULT 0 CHECK (sub_idx BETWEEN 0 AND 3),
          response jsonb,
          tries integer NOT NULL CHECK (tries BETWEEN 1 AND 2),
          hints_used integer NOT NULL DEFAULT 0 CHECK (hints_used BETWEEN 0 AND 3),
          gave_up boolean NOT NULL DEFAULT false,
          part real NOT NULL DEFAULT 0,
          score real NOT NULL DEFAULT 0,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, session_id)
            REFERENCES public.learn_sessions (owner_id, owner_kind, id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id, owner_kind, question_id)
            REFERENCES public.learn_questions (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_attempts_owner_slot_idx
          ON public.learn_attempts (owner_id, session_id, question_id, sub_idx);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
