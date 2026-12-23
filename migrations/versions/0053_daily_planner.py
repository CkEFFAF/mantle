"""Personal daily planner: events, to-dos, goals, milestones, key results and day marks (m34 §2.3, D-05)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

_TABLES = (
    "daily_events",
    "daily_goals",
    "daily_todos",
    "daily_milestones",
    "daily_key_results",
    "daily_day_marks",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.daily_events (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
          starts_at timestamptz NOT NULL,
          ends_at timestamptz CHECK (ends_at IS NULL OR ends_at >= starts_at),
          all_day boolean NOT NULL DEFAULT false,
          kind text NOT NULL CHECK (kind IN ('meet','deadline','remind','todo','study','life')),
          location text CHECK (location IS NULL OR char_length(location) <= 200),
          remind_minutes integer[] NOT NULL DEFAULT '{}'
            CHECK (cardinality(remind_minutes) <= 4),
          source jsonb NOT NULL DEFAULT '{"kind":"user"}' CHECK (jsonb_typeof(source) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX daily_events_owner_start_idx ON public.daily_events (owner_id, starts_at);

        CREATE TABLE public.daily_goals (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
          why text NOT NULL DEFAULT '' CHECK (char_length(why) <= 300),
          due date,
          color text NOT NULL CHECK (color ~ '^#[0-9a-fA-F]{6}$'),
          state text NOT NULL CHECK (state IN ('active','done','dropped')),
          idx integer NOT NULL DEFAULT 0,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE INDEX daily_goals_owner_idx ON public.daily_goals (owner_id, idx, id);

        CREATE TABLE public.daily_todos (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
          due_at timestamptz,
          due_kind text NOT NULL CHECK (due_kind IN ('none','date','datetime')),
          priority smallint NOT NULL CHECK (priority BETWEEN 1 AND 3),
          goal_id uuid,
          state text NOT NULL CHECK (state IN ('open','done','dropped')),
          done_at timestamptz,
          source jsonb NOT NULL DEFAULT '{"kind":"user"}' CHECK (jsonb_typeof(source) = 'object'),
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          CHECK ((due_kind = 'none') = (due_at IS NULL)),
          FOREIGN KEY (owner_id, owner_kind, goal_id)
            REFERENCES public.daily_goals (owner_id, owner_kind, id) ON DELETE SET NULL (goal_id)
        );
        CREATE INDEX daily_todos_owner_state_due_idx ON public.daily_todos (owner_id, state, due_at);

        CREATE TABLE public.daily_milestones (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          goal_id uuid NOT NULL,
          title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
          due date,
          state text NOT NULL CHECK (state IN ('todo','run','done','dropped')),
          progress real NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
          progress_mode text NOT NULL CHECK (progress_mode IN ('manual','todos')),
          idx integer NOT NULL DEFAULT 0,
          version integer NOT NULL DEFAULT 1,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, goal_id)
            REFERENCES public.daily_goals (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX daily_milestones_owner_goal_idx ON public.daily_milestones (owner_id, goal_id, idx);

        CREATE TABLE public.daily_key_results (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          goal_id uuid NOT NULL,
          label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 80),
          current numeric NOT NULL DEFAULT 0 CHECK (current >= 0),
          target numeric NOT NULL CHECK (target > 0),
          unit text NOT NULL DEFAULT '' CHECK (char_length(unit) <= 16),
          version integer NOT NULL DEFAULT 1,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (owner_id, owner_kind, goal_id)
            REFERENCES public.daily_goals (owner_id, owner_kind, id) ON DELETE CASCADE
        );
        CREATE INDEX daily_key_results_owner_goal_idx ON public.daily_key_results (owner_id, goal_id);

        CREATE TABLE public.daily_day_marks (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          day date NOT NULL,
          labels text[] NOT NULL CHECK (cardinality(labels) BETWEEN 1 AND 4),
          PRIMARY KEY (owner_id, owner_kind, day)
        );
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
