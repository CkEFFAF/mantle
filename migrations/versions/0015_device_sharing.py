"""Store scoped invitations, grant states and narrow guest device projections."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.device_invitations (
            id uuid PRIMARY KEY,
            device_id uuid NOT NULL,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL,
            code_hash bytea UNIQUE NOT NULL CHECK (octet_length(code_hash) = 32),
            permissions jsonb NOT NULL CHECK (jsonb_typeof(permissions) = 'object'),
            created_at timestamptz NOT NULL,
            code_expires_at timestamptz NOT NULL CHECK (code_expires_at > created_at),
            access_ends_at timestamptz CHECK (access_ends_at > created_at),
            max_uses integer NOT NULL CHECK (max_uses BETWEEN 1 AND 32),
            uses integer NOT NULL DEFAULT 0 CHECK (uses BETWEEN 0 AND max_uses),
            requires_confirmation boolean NOT NULL,
            UNIQUE (id, device_id, owner_kind, owner_id),
            FOREIGN KEY (device_id, owner_kind, owner_id)
                REFERENCES public.devices(id, owner_kind, owner_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE public.device_grants (
            id uuid PRIMARY KEY,
            device_id uuid NOT NULL,
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
            owner_id uuid NOT NULL,
            grantee_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
            invitation_id uuid NOT NULL,
            permissions jsonb NOT NULL CHECK (jsonb_typeof(permissions) = 'object'),
            state text NOT NULL CHECK (state IN ('active', 'pending_confirmation', 'rejected')),
            created_at timestamptz NOT NULL,
            starts_at timestamptz,
            ends_at timestamptz,
            revoked_at timestamptz,
            grace_seconds integer NOT NULL DEFAULT 600 CHECK (grace_seconds BETWEEN 0 AND 3600),
            UNIQUE (invitation_id, grantee_id),
            CHECK (owner_id <> grantee_id),
            CHECK ((state = 'active') = (starts_at IS NOT NULL)),
            FOREIGN KEY (invitation_id, device_id, owner_kind, owner_id)
                REFERENCES public.device_invitations(id, device_id, owner_kind, owner_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE INDEX device_invitations_owner_idx
        ON public.device_invitations(owner_id, device_id, id)
    """)
    op.execute("""
        CREATE INDEX device_grants_owner_idx ON public.device_grants(owner_id, device_id, id)
    """)
    op.execute("""
        CREATE INDEX device_grants_guest_idx ON public.device_grants(grantee_id, device_id)
        WHERE revoked_at IS NULL
    """)
    for table in ("device_invitations", "device_grants"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT (id, device_id, owner_kind, owner_id, created_at, permissions, code_expires_at,
                      access_ends_at, max_uses, uses, requires_confirmation),
              INSERT (id, device_id, owner_kind, owner_id, code_hash, permissions, created_at,
                      code_expires_at, access_ends_at, max_uses, requires_confirmation)
        ON public.device_invitations TO mantle_app
    """)
    op.execute("""
        GRANT SELECT, UPDATE (permissions, state, starts_at, ends_at, revoked_at, grace_seconds)
        ON public.device_grants TO mantle_app
    """)
    op.execute("""
        CREATE POLICY device_grant_recipient ON public.device_grants FOR SELECT TO mantle_app
        USING (grantee_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid)
    """)
    op.execute("""
        CREATE POLICY device_invite_claim ON public.device_invitations FOR ALL TO mantle_owner
        USING (session_user = 'mantle_app') WITH CHECK (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE POLICY device_grant_claim ON public.device_grants FOR ALL TO mantle_owner
        USING (session_user = 'mantle_app') WITH CHECK (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE POLICY guest_capability_lookup ON public.capability_ads FOR SELECT TO mantle_owner
        USING (session_user = 'mantle_app')
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_redeem_invitation(
            p_code_hash bytea, p_grant uuid, p_grantee uuid, p_now timestamptz
        ) RETURNS TABLE (outcome text, grant_data jsonb)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            selected public.device_invitations%ROWTYPE;
            created public.device_grants%ROWTYPE;
            window_at timestamptz := date_trunc('hour', p_now AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
            bucket text := 'device:invite:' || p_grantee::text;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM auth.users WHERE id = p_grantee AND status = 'active'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::jsonb;
                RETURN;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(bucket, 0));
            IF EXISTS (
                SELECT 1 FROM auth.rate_buckets WHERE key = bucket AND window_start = window_at AND hits >= 10
            ) THEN
                RETURN QUERY SELECT 'rate_limited'::text, NULL::jsonb;
                RETURN;
            END IF;
            SELECT i.* INTO selected
            FROM public.device_invitations AS i
            JOIN public.devices AS d ON d.id = i.device_id AND d.owner_id = i.owner_id
            JOIN auth.users AS owner ON owner.id = i.owner_id AND owner.status = 'active'
            WHERE i.code_hash = p_code_hash AND i.owner_id <> p_grantee AND d.revoked_at IS NULL
              AND i.created_at <= p_now AND i.code_expires_at > p_now AND i.uses < i.max_uses
              AND (i.access_ends_at IS NULL OR i.access_ends_at > p_now)
            FOR UPDATE OF i, d;
            IF NOT FOUND OR EXISTS (
                SELECT 1 FROM public.device_grants AS g WHERE g.grantee_id = p_grantee
                  AND (g.invitation_id = selected.id OR (
                       g.device_id = selected.device_id AND g.revoked_at IS NULL
                       AND g.state IN ('active', 'pending_confirmation')
                       AND (g.ends_at IS NULL OR g.ends_at > p_now)
                  ))
            ) THEN
                INSERT INTO auth.rate_buckets AS b (key, window_start, hits)
                VALUES (bucket, window_at, 1)
                ON CONFLICT (key, window_start) DO UPDATE SET hits = b.hits + 1;
                RETURN QUERY SELECT 'not_found'::text, NULL::jsonb;
                RETURN;
            END IF;
            UPDATE public.device_invitations SET uses = uses + 1 WHERE id = selected.id;
            INSERT INTO public.device_grants (
                id, device_id, owner_kind, owner_id, grantee_id, invitation_id, permissions,
                state, created_at, starts_at, ends_at
            ) VALUES (
                p_grant, selected.device_id, 'user', selected.owner_id, p_grantee, selected.id,
                selected.permissions,
                CASE WHEN selected.requires_confirmation THEN 'pending_confirmation' ELSE 'active' END,
                p_now, CASE WHEN NOT selected.requires_confirmation THEN p_now END,
                selected.access_ends_at
            ) RETURNING * INTO created;
            RETURN QUERY SELECT 'claimed'::text, to_jsonb(created);
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_guest_devices(
            p_guest uuid, p_at timestamptz, p_id uuid, p_before uuid, p_limit integer
        ) RETURNS TABLE (
            id uuid, owner_id uuid, name text, status text, last_seen_at timestamptz,
            permissions jsonb, inventory jsonb, inventory_hash bytea,
            excluded text[], last_inventory_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT d.id, d.owner_id, d.name, d.status, d.last_seen_at, g.permissions,
                 CASE WHEN g.permissions->'device.manage' = 'true'::jsonb THEN d.inventory END,
                 CASE WHEN g.permissions->'device.manage' = 'true'::jsonb THEN d.inventory_hash END,
                 CASE WHEN g.permissions->'device.manage' = 'true'::jsonb THEN d.excluded END,
                 CASE WHEN g.permissions->'device.manage' = 'true'::jsonb THEN d.last_inventory_at END
          FROM public.device_grants AS g
          JOIN public.devices AS d ON d.id = g.device_id AND d.owner_id = g.owner_id
          JOIN auth.users AS owner ON owner.id = d.owner_id AND owner.status = 'active'
          WHERE g.grantee_id = p_guest
            AND p_guest = NULLIF(current_setting('mantle.user_id', true), '')::uuid
            AND g.state = 'active' AND g.revoked_at IS NULL AND d.revoked_at IS NULL
            AND g.starts_at <= p_at AND (g.ends_at IS NULL OR g.ends_at > p_at)
            AND (g.permissions->'device.view' = 'true'::jsonb OR g.permissions->'device.manage' = 'true'::jsonb)
            AND (p_id IS NULL OR d.id = p_id) AND (p_before IS NULL OR d.id < p_before)
          ORDER BY d.id DESC
          LIMIT greatest(1, least(p_limit, 200))
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_guest_capabilities(p_guest uuid, p_device uuid, p_at timestamptz)
        RETURNS TABLE (
            capability text, version integer, attributes jsonb, policy jsonb,
            health text, updated_at timestamptz
        )
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT a.capability, a.version, a.attributes, a.policy, a.health, a.updated_at
          FROM public.mantle_guest_devices(p_guest, p_at, p_device, NULL, 1) AS allowed
          JOIN public.capability_ads AS a ON a.device_id = allowed.id AND a.owner_id = allowed.owner_id
          ORDER BY a.capability
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_edit_shared_device(
            p_guest uuid, p_device uuid, p_at timestamptz, p_name text, p_labels text[]
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            target_owner uuid;
            changed uuid;
        BEGIN
            SELECT g.owner_id INTO target_owner
            FROM public.device_grants AS g
            JOIN auth.users AS owner ON owner.id = g.owner_id AND owner.status = 'active'
            WHERE g.grantee_id = p_guest AND g.device_id = p_device
              AND p_guest = NULLIF(current_setting('mantle.user_id', true), '')::uuid
              AND g.state = 'active' AND g.revoked_at IS NULL
              AND g.starts_at <= p_at AND (g.ends_at IS NULL OR g.ends_at > p_at)
              AND g.permissions->'device.manage' = 'true'::jsonb
            FOR UPDATE OF g;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;
            UPDATE public.devices AS d
            SET name = COALESCE(p_name, d.name), labels = COALESCE(p_labels, d.labels)
            WHERE d.id = p_device AND d.owner_id = target_owner AND d.revoked_at IS NULL
            RETURNING d.owner_id INTO changed;
            RETURN changed;
        END
        $$
    """)
    for signature in (
        "mantle_redeem_invitation(bytea, uuid, uuid, timestamptz)",
        "mantle_guest_devices(uuid, timestamptz, uuid, uuid, integer)",
        "mantle_guest_capabilities(uuid, uuid, timestamptz)",
        "mantle_edit_shared_device(uuid, uuid, timestamptz, text, text[])",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO mantle_app")


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION public.mantle_edit_shared_device(uuid, uuid, timestamptz, text, text[])"
    )
    op.execute("DROP FUNCTION public.mantle_guest_capabilities(uuid, uuid, timestamptz)")
    op.execute("DROP FUNCTION public.mantle_guest_devices(uuid, timestamptz, uuid, uuid, integer)")
    op.execute("DROP FUNCTION public.mantle_redeem_invitation(bytea, uuid, uuid, timestamptz)")
    op.execute("DROP POLICY guest_capability_lookup ON public.capability_ads")
    op.execute("DROP TABLE public.device_grants")
    op.execute("DROP TABLE public.device_invitations")
