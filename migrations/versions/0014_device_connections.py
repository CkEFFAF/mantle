"""Track the currently authenticated connection independently of its owning process."""

from alembic import op

from migrations.rls import maintenance

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.devices
            ADD COLUMN connection_id uuid,
            ADD COLUMN next_public_key bytea CHECK (octet_length(next_public_key) = 32),
            ADD COLUMN next_cert_serial text COLLATE "C" UNIQUE
                CHECK (next_cert_serial ~ '^[1-9a-f][0-9a-f]{0,39}$'),
            ADD COLUMN next_cert_expires_at timestamptz,
            ADD CONSTRAINT device_pending_certificate_consistent CHECK (
                (next_cert_serial IS NULL AND next_public_key IS NULL AND next_cert_expires_at IS NULL)
                OR (next_cert_serial IS NOT NULL AND next_public_key IS NOT NULL AND
                    next_cert_expires_at IS NOT NULL AND next_cert_expires_at > cert_expires_at)
            )
    """)
    with maintenance():
        op.execute("UPDATE public.devices SET status = 'offline' WHERE status = 'online'")
    op.execute("""
        ALTER TABLE public.devices ADD CONSTRAINT device_connection_status
        CHECK ((status = 'online') = (connection_id IS NOT NULL))
    """)
    op.execute("""
        GRANT UPDATE (connection_id, next_public_key, next_cert_serial, next_cert_expires_at)
        ON public.devices TO mantle_app
    """)
    op.execute("""
        CREATE POLICY device_link_update ON public.devices FOR UPDATE TO mantle_owner
        USING (session_user = 'mantle_app') WITH CHECK (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_device_link(
            p_id uuid, p_serial text, p_connection uuid, p_action text, p_now timestamptz
        ) RETURNS TABLE (owner_id uuid, status text, changed boolean)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            current_row record;
            next_status text;
            activate boolean;
        BEGIN
            IF p_action NOT IN ('attach', 'touch', 'detach') THEN
                RETURN;
            END IF;
            SELECT d.owner_id, d.status, d.next_cert_serial INTO current_row
            FROM public.devices AS d JOIN auth.users AS u ON u.id = d.owner_id
            WHERE d.id = p_id AND
                (d.cert_serial = p_serial OR (p_action = 'attach' AND d.next_cert_serial = p_serial))
                AND
                (p_action = 'attach' OR d.connection_id = p_connection) AND
                (p_action = 'detach' OR (
                    d.revoked_at IS NULL AND u.status = 'active' AND
                    p_now < CASE WHEN d.next_cert_serial = p_serial THEN d.next_cert_expires_at
                                 ELSE d.cert_expires_at END
                ))
            FOR UPDATE OF d;
            IF NOT FOUND THEN
                RETURN;
            END IF;
            next_status := CASE WHEN p_action = 'detach' THEN 'offline' ELSE 'online' END;
            activate := p_action = 'attach' AND current_row.next_cert_serial = p_serial;
            UPDATE public.devices AS d SET
                public_key = CASE WHEN activate THEN d.next_public_key ELSE d.public_key END,
                cert_serial = CASE WHEN activate THEN d.next_cert_serial ELSE d.cert_serial END,
                cert_expires_at = CASE WHEN activate THEN d.next_cert_expires_at ELSE d.cert_expires_at END,
                next_public_key = CASE WHEN activate THEN NULL ELSE d.next_public_key END,
                next_cert_serial = CASE WHEN activate THEN NULL ELSE d.next_cert_serial END,
                next_cert_expires_at = CASE WHEN activate THEN NULL ELSE d.next_cert_expires_at END,
                status = next_status,
                connection_id = CASE WHEN p_action = 'detach' THEN NULL ELSE p_connection END,
                last_seen_at = CASE WHEN p_action = 'detach' THEN d.last_seen_at ELSE p_now END
            WHERE d.id = p_id;
            RETURN QUERY SELECT current_row.owner_id, next_status, current_row.status <> next_status;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_stage_device_certificate(
            p_id uuid, p_serial text, p_connection uuid, p_new_serial text, p_new_key bytea,
            p_new_expiry timestamptz, p_now timestamptz
        ) RETURNS boolean
        LANGUAGE sql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          WITH rotated AS (
            UPDATE public.devices AS d SET next_public_key = p_new_key,
                next_cert_serial = p_new_serial, next_cert_expires_at = p_new_expiry
            FROM auth.users AS u
            WHERE d.id = p_id AND d.cert_serial = p_serial AND d.connection_id = p_connection
              AND d.owner_id = u.id AND u.status = 'active' AND d.revoked_at IS NULL
              AND d.cert_expires_at - interval '30 days' <= p_now AND p_now < d.cert_expires_at
              AND p_new_expiry > d.cert_expires_at AND p_new_serial <> d.cert_serial
            RETURNING d.id
          )
          SELECT EXISTS (SELECT 1 FROM rotated)
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_current_device_link(p_id uuid, p_connection uuid)
        RETURNS boolean
        LANGUAGE sql STRICT STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT EXISTS (
              SELECT 1 FROM public.devices AS d
              WHERE d.id = p_id AND d.connection_id = p_connection AND d.revoked_at IS NULL
          )
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_pending_device_identity(p_id uuid)
        RETURNS TABLE (public_key bytea, cert_serial text, cert_expires_at timestamptz)
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT d.next_public_key, d.next_cert_serial, d.next_cert_expires_at
          FROM public.devices AS d
          JOIN auth.users AS u ON u.id = d.owner_id AND u.status = 'active'
          WHERE d.id = p_id AND d.next_cert_serial IS NOT NULL AND d.revoked_at IS NULL
        $$
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.mantle_device_link(uuid, text, uuid, text, timestamptz)
        FROM PUBLIC
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION public.mantle_stage_device_certificate(
            uuid, text, uuid, text, bytea, timestamptz, timestamptz
        ) FROM PUBLIC
    """)
    op.execute("REVOKE ALL ON FUNCTION public.mantle_current_device_link(uuid, uuid) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION public.mantle_pending_device_identity(uuid) FROM PUBLIC")
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.mantle_device_link(uuid, text, uuid, text, timestamptz)
        TO mantle_app
    """)
    op.execute("""
        GRANT EXECUTE ON FUNCTION public.mantle_stage_device_certificate(
            uuid, text, uuid, text, bytea, timestamptz, timestamptz
        ) TO mantle_app
    """)
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.mantle_current_device_link(uuid, uuid) TO mantle_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.mantle_pending_device_identity(uuid) TO mantle_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.mantle_current_device_link(uuid, uuid)")
    op.execute("DROP FUNCTION public.mantle_pending_device_identity(uuid)")
    op.execute("""
        DROP FUNCTION public.mantle_stage_device_certificate(
            uuid, text, uuid, text, bytea, timestamptz, timestamptz
        )
    """)
    op.execute("DROP FUNCTION public.mantle_device_link(uuid, text, uuid, text, timestamptz)")
    op.execute("DROP POLICY device_link_update ON public.devices")
    with maintenance():
        op.execute("""
            UPDATE public.devices SET status = 'offline', connection_id = NULL
            WHERE status = 'online'
        """)
    op.execute("ALTER TABLE public.devices DROP COLUMN connection_id")
    op.execute("""
        ALTER TABLE public.devices DROP COLUMN next_public_key,
            DROP COLUMN next_cert_serial, DROP COLUMN next_cert_expires_at
    """)
