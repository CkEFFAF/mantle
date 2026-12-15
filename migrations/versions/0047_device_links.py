"""Tenant-scoped device paths. SSH secrets and host configuration stay local."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.device_links(
          owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'),
          owner_id uuid NOT NULL, id uuid NOT NULL,
          from_device uuid NOT NULL, to_device uuid,
          kind text NOT NULL CHECK(kind IN ('ssh','lan','relay')),
          alias text NOT NULL CHECK(alias ~ '^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$'),
          created_at timestamptz NOT NULL, last_probe_at timestamptz,
          rtt_ms double precision CHECK(rtt_ms BETWEEN 0 AND 60000),
          bandwidth_mbps double precision CHECK(bandwidth_mbps>0 AND bandwidth_mbps<=1000000),
          status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','online','unavailable')),
          CHECK(from_device<>to_device),
          PRIMARY KEY(owner_id,id),
          UNIQUE(owner_id,from_device,kind,alias),
          FOREIGN KEY(from_device,owner_kind,owner_id)
            REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
          FOREIGN KEY(to_device,owner_kind,owner_id)
            REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX device_links_to ON public.device_links(owner_id,to_device)")
    enable_tenant_rls("device_links")
    protect_owner("device_links")
    op.execute(
        "GRANT SELECT,INSERT,DELETE,UPDATE(to_device,last_probe_at,rtt_ms,bandwidth_mbps,status) ON public.device_links TO mantle_app"
    )
    op.execute("GRANT SELECT ON public.device_links TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP TABLE public.device_links")
