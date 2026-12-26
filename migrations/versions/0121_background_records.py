"""What the experiment SDK writes in a background command (0023 §5)."""

from alembic import op

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None
_OWNERS = "background_owners()"


def _owners(where: str) -> None:
    # It belongs to another role, so it is made anew instead of replaced (as in 0116).
    op.execute(f"DROP FUNCTION admin.{_OWNERS}")
    op.execute(f"""
        CREATE FUNCTION admin.{_OWNERS} RETURNS TABLE (owner_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT DISTINCT c.owner_id FROM public.background_commands AS c
            WHERE {where}
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
    """)
    op.execute(f"ALTER FUNCTION admin.{_OWNERS} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance")
    op.execute(f"REVOKE ALL ON FUNCTION admin.{_OWNERS} FROM PUBLIC, mantle_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION admin.{_OWNERS} TO mantle_app")


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.background_commands
            ADD COLUMN records_open boolean NOT NULL DEFAULT false,
            ADD COLUMN records_at bigint NOT NULL DEFAULT 0 CHECK (records_at >= 0),
            ADD COLUMN points integer NOT NULL DEFAULT 0 CHECK (points >= 0),
            ADD COLUMN goal jsonb CHECK (jsonb_typeof(goal) = 'object'),
            ADD COLUMN alerts smallint NOT NULL DEFAULT 0 CHECK (alerts >= 0),
            ADD COLUMN asks text[] NOT NULL DEFAULT '{}' CHECK (cardinality(asks) <= 5),
            ADD COLUMN ask_at timestamptz,
            ADD COLUMN asked_at timestamptz;
        CREATE INDEX background_commands_records_idx
            ON public.background_commands (owner_id, started_at) WHERE records_open;
        GRANT SELECT (records_open) ON public.background_commands TO mantle_maintenance;
    """)
    _owners("c.told_at IS NULL OR c.records_open")


def downgrade() -> None:
    _owners("c.told_at IS NULL")
    op.execute("""
        ALTER TABLE public.background_commands
            DROP COLUMN asked_at, DROP COLUMN ask_at, DROP COLUMN asks, DROP COLUMN alerts,
            DROP COLUMN goal, DROP COLUMN points, DROP COLUMN records_at, DROP COLUMN records_open
    """)
