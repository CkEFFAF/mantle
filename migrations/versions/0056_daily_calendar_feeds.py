"""Calendar subscription feeds (m34 §3.2, §5.3; D-06): a revocable secret URL per account.
Also the weekly goal check-ins (0010 DS-2-7).

Only an HMAC of the secret is stored. Calendar apps fetch without a session, so the owner is
found through a SECURITY DEFINER function, the same way webhook triggers are (0044).
"""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.daily_calendar_feeds (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          id uuid NOT NULL,
          secret_hash bytea NOT NULL CHECK (octet_length(secret_hash) = 32),
          created_at timestamptz NOT NULL,
          last_used_at timestamptz,
          revoked_at timestamptz,
          PRIMARY KEY (owner_id, owner_kind, id)
        );
        CREATE UNIQUE INDEX daily_calendar_feeds_owner_active_idx
          ON public.daily_calendar_feeds (owner_id) WHERE revoked_at IS NULL;
    """)
    enable_tenant_rls("daily_calendar_feeds")
    protect_owner("daily_calendar_feeds")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.daily_calendar_feeds TO mantle_app")
    op.execute("""
        CREATE TABLE public.daily_goal_checkins (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          week date NOT NULL CHECK (extract(isodow FROM week) = 1),
          text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 1000),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, week)
        );
    """)
    enable_tenant_rls("daily_goal_checkins")
    protect_owner("daily_goal_checkins")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.daily_goal_checkins TO mantle_app")
    op.execute("""
        CREATE FUNCTION public.mantle_calendar_feed(p_id uuid)
        RETURNS TABLE(owner_id uuid, digest bytea)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          SELECT f.owner_id, f.secret_hash FROM public.daily_calendar_feeds f
          JOIN auth.users u ON u.id = f.owner_id AND u.status = 'active'
          WHERE f.id = p_id AND f.revoked_at IS NULL
        $$
    """)
    signature = "public.mantle_calendar_feed(uuid)"
    op.execute("GRANT CREATE ON SCHEMA public TO mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO mantle_app")
    op.execute(f"ALTER FUNCTION {signature} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA public FROM mantle_maintenance")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.mantle_calendar_feed(uuid)")
    op.execute("DROP TABLE public.daily_goal_checkins")
    op.execute("DROP TABLE public.daily_calendar_feeds")
