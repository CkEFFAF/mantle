"""Learning practice: FSRS reviews, Feynman checks, interviews, mastery evidence (m31 §2.5, L-10)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

_TABLES = ("learn_reviews", "learn_feynman", "learn_interviews", "learn_evidence")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.learn_reviews (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          node_id uuid NOT NULL,
          stability real NOT NULL DEFAULT 0,
          difficulty real NOT NULL DEFAULT 0,
          last_review_at timestamptz,
          due_at timestamptz,
          reps integer NOT NULL DEFAULT 0,
          lapses integer NOT NULL DEFAULT 0,
          history jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(history) = 'array'
            AND jsonb_array_length(history) <= 50),
          PRIMARY KEY (owner_id, owner_kind, node_id),
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_reviews_owner_due_idx ON public.learn_reviews (owner_id, due_at);

        CREATE TABLE public.learn_feynman (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          node_id uuid NOT NULL,
          question text NOT NULL CHECK (char_length(question) BETWEEN 1 AND 200),
          chain jsonb NOT NULL CHECK (jsonb_typeof(chain) = 'array' AND jsonb_array_length(chain) <= 8),
          attempts jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(attempts) = 'array'
            AND jsonb_array_length(attempts) <= 20),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX learn_feynman_owner_node_idx ON public.learn_feynman (owner_id, node_id);

        CREATE TABLE public.learn_interviews (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          node_id uuid NOT NULL,
          question text NOT NULL CHECK (char_length(question) BETWEEN 1 AND 200),
          chain jsonb NOT NULL CHECK (jsonb_typeof(chain) = 'array'),
          turns jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(turns) = 'array'
            AND jsonb_array_length(turns) <= 12),
          covered integer[] NOT NULL DEFAULT '{}',
          passed boolean,
          finished_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_interviews_owner_node_idx ON public.learn_interviews (owner_id, node_id);

        CREATE TABLE public.learn_evidence (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          node_id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('link_confirmed','angles','feynman_pass','review',
            'interview_pass','exam_pass','exam_fail')),
          ref jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(ref) = 'object'),
          at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, node_id)
            REFERENCES public.learn_nodes (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX learn_evidence_owner_node_idx ON public.learn_evidence (owner_id, node_id, at);
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
