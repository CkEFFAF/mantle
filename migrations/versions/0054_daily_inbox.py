"""Daily inbox: bot captures waiting for the user, and routing rules (m34 §2.1, D-02)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

_TABLES = ("daily_captures", "daily_route_rules")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.daily_captures (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('todo','event','goal_progress','memory')),
          text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 300),
          proposal jsonb NOT NULL CHECK (jsonb_typeof(proposal) = 'object'),
          quote text CHECK (quote IS NULL OR char_length(quote) <= 300),
          source jsonb NOT NULL CHECK (jsonb_typeof(source) = 'object'),
          bot_id uuid,
          trust text NOT NULL CHECK (trust IN ('internal','untrusted')),
          explicit boolean NOT NULL DEFAULT false,
          state text NOT NULL CHECK (state IN ('pending','accepted','edited','dismissed','expired')),
          result jsonb CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
          decided_by text CHECK (decided_by IS NULL OR decided_by IN ('user','rule')),
          dedupe_key text NOT NULL CHECK (char_length(dedupe_key) BETWEEN 1 AND 200),
          expires_at timestamptz NOT NULL,
          decided_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id),
          FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id) ON DELETE SET NULL (bot_id)
        );
        CREATE INDEX daily_captures_owner_state_idx
          ON public.daily_captures (owner_id, state, created_at DESC);
        CREATE UNIQUE INDEX daily_captures_owner_dedupe_idx
          ON public.daily_captures (owner_id, dedupe_key) WHERE state = 'pending';

        CREATE TABLE public.daily_route_rules (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          match jsonb NOT NULL CHECK (jsonb_typeof(match) = 'object'),
          action text NOT NULL CHECK (action IN ('suggest','auto_accept','ignore')),
          target jsonb CHECK (target IS NULL OR jsonb_typeof(target) = 'object'),
          builtin text CHECK (builtin IS NULL
            OR builtin IN ('explicit_note','calendar_invite','learning_result')),
          enabled boolean NOT NULL DEFAULT true,
          hits integer NOT NULL DEFAULT 0,
          last_hit_at timestamptz,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX daily_route_rules_owner_builtin_idx
          ON public.daily_route_rules (owner_id, builtin) WHERE builtin IS NOT NULL;
    """)
    for table in _TABLES:
        enable_tenant_rls(table)
        protect_owner(table)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO mantle_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
