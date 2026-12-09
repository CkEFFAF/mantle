"""Create tenant-scoped device registrations and one-time enrollment claims."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.devices (
            id uuid PRIMARY KEY,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            labels text[] NOT NULL CHECK (cardinality(labels) <= 32),
            projects uuid[] NOT NULL CHECK (cardinality(projects) <= 32),
            inventory jsonb NOT NULL CHECK (jsonb_typeof(inventory) = 'object'),
            inventory_hash bytea NOT NULL CHECK (octet_length(inventory_hash) = 32),
            excluded text[] NOT NULL CHECK (cardinality(excluded) <= 32),
            public_key bytea NOT NULL CHECK (octet_length(public_key) = 32),
            cert_serial text COLLATE "C" NOT NULL UNIQUE
                CHECK (cert_serial ~ '^[1-9a-f][0-9a-f]{0,39}$'),
            cert_expires_at timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'offline' CHECK (status IN ('offline', 'online')),
            last_seen_at timestamptz,
            revoked_at timestamptz,
            enrolled_at timestamptz NOT NULL,
            last_inventory_at timestamptz NOT NULL,
            protocol_version integer NOT NULL CHECK (protocol_version > 0),
            client_version text NOT NULL CHECK (length(client_version) BETWEEN 1 AND 128),
            UNIQUE (id, owner_kind, owner_id)
        )
    """)
    op.execute("""
        CREATE TABLE public.device_enrollment_tokens (
            id uuid PRIMARY KEY,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
            token_hash bytea UNIQUE NOT NULL CHECK (octet_length(token_hash) = 32),
            suggested jsonb NOT NULL CHECK (jsonb_typeof(suggested) = 'object'),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL
                CHECK (expires_at > created_at AND expires_at <= created_at + interval '24 hours'),
            used_at timestamptz,
            device_id uuid,
            CHECK (device_id IS NULL OR used_at IS NOT NULL),
            FOREIGN KEY (device_id, owner_kind, owner_id)
                REFERENCES public.devices(id, owner_kind, owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.capability_ads (
            device_id uuid NOT NULL,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL,
            capability text NOT NULL CHECK (length(capability) BETWEEN 1 AND 100),
            version integer NOT NULL CHECK (version > 0),
            attributes jsonb NOT NULL CHECK (jsonb_typeof(attributes) = 'object'),
            policy jsonb NOT NULL CHECK (jsonb_typeof(policy) = 'object'),
            health text NOT NULL CHECK (health IN ('ok', 'degraded', 'unavailable')),
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (device_id, capability),
            FOREIGN KEY (device_id, owner_kind, owner_id)
                REFERENCES public.devices(id, owner_kind, owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX devices_owner_idx ON public.devices (owner_id, id DESC)")
    op.execute("CREATE INDEX devices_owner_status_idx ON public.devices (owner_id, status, id)")
    op.execute("""
        CREATE INDEX device_tokens_owner_idx ON public.device_enrollment_tokens (owner_id, id)
    """)
    op.execute("""
        CREATE INDEX capability_ads_owner_idx ON public.capability_ads (owner_id, device_id)
    """)
    for table in ("devices", "device_enrollment_tokens", "capability_ads"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT, INSERT,
            UPDATE (name, labels, inventory, inventory_hash, excluded, public_key, cert_serial,
                    cert_expires_at, status, last_seen_at, revoked_at, last_inventory_at)
            ON public.devices TO mantle_app
    """)
    op.execute("""
        GRANT SELECT (id, owner_kind, owner_id),
            INSERT (id, owner_kind, owner_id, token_hash, suggested, created_at, expires_at),
            UPDATE (device_id) ON public.device_enrollment_tokens TO mantle_app
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON public.capability_ads TO mantle_app")
    op.execute("""
        CREATE POLICY enrollment_claim_select ON public.device_enrollment_tokens
        FOR SELECT TO mantle_owner USING (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE POLICY enrollment_claim_update ON public.device_enrollment_tokens
        FOR UPDATE TO mantle_owner USING (session_user = 'mantle_app')
        WITH CHECK (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_claim_enrollment(p_token_hash bytea, p_now timestamptz)
        RETURNS TABLE (id uuid, owner_id uuid, suggested jsonb, expires_at timestamptz)
        LANGUAGE sql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          UPDATE public.device_enrollment_tokens AS t
          SET used_at = p_now
          FROM auth.users AS u
          WHERE t.token_hash = p_token_hash AND pg_catalog.octet_length(p_token_hash) = 32
            AND t.owner_id = u.id AND u.status = 'active'
            AND t.used_at IS NULL AND t.created_at <= p_now AND p_now < t.expires_at
          RETURNING t.id, t.owner_id, t.suggested, t.expires_at
        $$
    """)
    op.execute("""
        CREATE POLICY device_identity_lookup ON public.devices
        FOR SELECT TO mantle_owner USING (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_device_identity(p_id uuid)
        RETURNS TABLE (
            id uuid, owner_id uuid, public_key bytea, cert_serial text,
            cert_expires_at timestamptz, revoked_at timestamptz
        )
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT d.id, d.owner_id, d.public_key, d.cert_serial, d.cert_expires_at, d.revoked_at
          FROM public.devices AS d
          JOIN auth.users AS u ON u.id = d.owner_id AND u.status = 'active'
          WHERE d.id = p_id
        $$
    """)
    op.execute(
        "REVOKE ALL ON FUNCTION public.mantle_claim_enrollment(bytea, timestamptz) FROM PUBLIC"
    )
    op.execute("REVOKE ALL ON FUNCTION public.mantle_device_identity(uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.mantle_claim_enrollment(bytea, timestamptz) TO mantle_app"
    )
    op.execute("GRANT EXECUTE ON FUNCTION public.mantle_device_identity(uuid) TO mantle_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.mantle_device_identity(uuid)")
    op.execute("DROP FUNCTION public.mantle_claim_enrollment(bytea, timestamptz)")
    op.execute("DROP TABLE public.capability_ads")
    op.execute("DROP TABLE public.device_enrollment_tokens")
    op.execute("DROP TABLE public.devices")
