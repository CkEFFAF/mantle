"""Pin a local MCP reference to one device of the connector owner (W-05)."""

from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.connectors
            DROP CONSTRAINT connectors_transport_check,
            ALTER COLUMN url DROP NOT NULL,
            ADD COLUMN device_id uuid,
            ADD COLUMN command_ref text,
            ADD CONSTRAINT connectors_endpoint_check CHECK (
                (transport='http' AND url IS NOT NULL AND device_id IS NULL AND command_ref IS NULL)
                OR (transport='device_stdio' AND url IS NULL AND device_id IS NOT NULL
                    AND command_ref IS NOT NULL AND auth_kind='none'
                    AND command_ref COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
            ),
            ADD CONSTRAINT connectors_device_fk FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE;
        CREATE INDEX connectors_device_idx ON public.connectors (device_id,owner_kind,owner_id)
            WHERE device_id IS NOT NULL;
    """)


def downgrade() -> None:
    # Do not silently drop user grants or turn device references into HTTP endpoints.
    op.execute("""
        ALTER TABLE public.connectors
            ALTER COLUMN url SET NOT NULL,
            ADD CONSTRAINT connectors_transport_check CHECK (transport='http'),
            DROP CONSTRAINT connectors_endpoint_check,
            DROP CONSTRAINT connectors_device_fk,
            DROP COLUMN command_ref,
            DROP COLUMN device_id;
    """)
