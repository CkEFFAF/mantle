"""What bots and the owner know about a device, shared by every bot that may use it (0011 §3.1)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.device_notes (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            device_id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN
                ('software','environment','storage','network','issue','other')),
            title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
            body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4000),
            trust text NOT NULL CHECK (trust IN ('trusted','untrusted')),
            author_bot_id uuid,
            author_name text CHECK (char_length(author_name) BETWEEN 1 AND 100),
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            created_at timestamptz NOT NULL,
            checked_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX device_notes_title_idx
            ON public.device_notes (owner_id,device_id,lower(title));
    """)
    enable_tenant_rls("device_notes")
    protect_owner("device_notes")
    op.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON public.device_notes TO mantle_app")


def downgrade() -> None:
    # The older version has no place for these notes.
    op.execute("DROP TABLE public.device_notes")
