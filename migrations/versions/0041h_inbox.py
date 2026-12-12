"""Private in-app notifications and per-user delivery preferences."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0041h"
down_revision = "0041g"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Retain the last state transition when a title or progress edit increments version.
    op.execute("ALTER TABLE public.tasks ADD COLUMN transition_version integer NOT NULL DEFAULT 1")
    op.execute("""
        CREATE TABLE public.notification_settings (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid PRIMARY KEY,
            quiet_hours jsonb NOT NULL DEFAULT '{}',
            channels jsonb NOT NULL DEFAULT '{}',
            digest jsonb NOT NULL DEFAULT '{}',
            version integer NOT NULL DEFAULT 0 CHECK (version >= 0)
        )
    """)
    op.execute("""
        CREATE TABLE public.notifications (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            kind text NOT NULL,
            priority text NOT NULL CHECK (priority IN ('low','normal','high','urgent')),
            title text NOT NULL,
            body text NOT NULL,
            link text NOT NULL CHECK (link LIKE '/%' AND left(link,2)<>'//'),
            dedupe_key text,
            count integer NOT NULL DEFAULT 1 CHECK(count>0),
            source jsonb NOT NULL,
            read_at timestamptz,
            resolved_at timestamptz,
            snoozed_until timestamptz,
            delivered jsonb NOT NULL,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX notification_unread_key ON public.notifications(owner_id, dedupe_key)
            WHERE read_at IS NULL AND dedupe_key IS NOT NULL
    """)
    op.execute("""
        CREATE INDEX notification_page ON public.notifications(owner_id,updated_at DESC,id DESC)
    """)
    op.execute("""
        CREATE INDEX notification_active_count ON public.notifications(owner_id,snoozed_until)
        WHERE read_at IS NULL AND delivered->>'in_app'='true'
    """)
    op.execute("""
        CREATE INDEX notification_open_source ON public.notifications(owner_id,kind,
            (COALESCE(source->>'approval_id',source->>'question_id',source->>'message_id',source->>'task_id')))
        WHERE resolved_at IS NULL
    """)
    for table in ("notification_settings", "notifications"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""GRANT SELECT,INSERT,UPDATE(quiet_hours,channels,digest,version)
                  ON public.notification_settings TO mantle_app""")
    op.execute("""GRANT SELECT,INSERT,UPDATE(priority,title,body,link,dedupe_key,count,source,
                  read_at,resolved_at,snoozed_until,delivered,updated_at) ON public.notifications TO mantle_app""")


def downgrade() -> None:
    op.execute("ALTER TABLE public.tasks DROP COLUMN transition_version")
    op.execute("DROP TABLE public.notifications,public.notification_settings")
