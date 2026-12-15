"""Private delivery destinations, per-owner key envelopes and digest watermarks."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.notification_settings
        ADD COLUMN channel_kid text,
        ADD COLUMN channel_dek bytea,
        ADD COLUMN channel_window timestamptz,
        ADD COLUMN channel_attempts integer NOT NULL DEFAULT 0,
        ADD COLUMN digest_counts bigint[] NOT NULL DEFAULT '{0,0,0,0}',
        ADD COLUMN away_counts bigint[] NOT NULL DEFAULT '{0,0,0,0}',
        ADD COLUMN last_activity timestamptz,
        ADD COLUMN last_digest timestamptz,
        ADD COLUMN next_digest timestamptz,
        ADD COLUMN digest_zone text NOT NULL DEFAULT 'UTC',
        ADD COLUMN digest_hour integer NOT NULL DEFAULT 8 CHECK(digest_hour BETWEEN 0 AND 23),
        ADD COLUMN away_hours integer NOT NULL DEFAULT 6 CHECK(away_hours BETWEEN 1 AND 168),
        ADD CONSTRAINT channel_key_pair CHECK ((channel_dek IS NULL)=(channel_kid IS NULL))
    """)
    op.execute("""GRANT UPDATE(digest_counts,away_counts,channel_kid,channel_dek,channel_window,channel_attempts,
        last_activity,last_digest,next_digest,digest_zone,digest_hour,away_hours)
        ON public.notification_settings TO mantle_app""")
    op.execute("""
        CREATE TABLE public.notification_channels (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL, id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('email','telegram','qq','webhook','web_push')),
            name text NOT NULL CHECK(length(name) BETWEEN 1 AND 60),
            minimum text NOT NULL CHECK (minimum IN ('normal','high','urgent')),
            enabled boolean NOT NULL DEFAULT false, verified_at timestamptz,
            generation integer NOT NULL DEFAULT 1 CHECK (generation>0),
            version integer NOT NULL DEFAULT 1 CHECK (version>0),
            destination bytea NOT NULL CHECK(octet_length(destination)<=16384),
            requested_at timestamptz NOT NULL,
            failures integer NOT NULL DEFAULT 0,
            last_result text CHECK (last_result IN ('sent','retrying','failed')),
            last_attempt timestamptz,
            PRIMARY KEY (owner_id,id),
            CHECK(NOT enabled OR verified_at IS NOT NULL)
        )
    """)
    enable_tenant_rls("notification_channels")
    protect_owner("notification_channels")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.notification_channels TO mantle_app")
    op.execute("GRANT SELECT ON public.notification_channels TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP TABLE public.notification_channels")
    op.execute("""
        ALTER TABLE public.notification_settings
        DROP COLUMN digest_counts,DROP COLUMN away_counts,
        DROP COLUMN channel_kid, DROP COLUMN channel_dek, DROP COLUMN channel_window,
        DROP COLUMN channel_attempts, DROP COLUMN last_activity, DROP COLUMN last_digest,
        DROP COLUMN next_digest, DROP COLUMN digest_zone, DROP COLUMN digest_hour, DROP COLUMN away_hours
    """)
