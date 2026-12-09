"""Bind invitation redemption to the authenticated transaction tenant."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

_GRANTEE_GUARD = """
            IF p_grantee IS DISTINCT FROM
                NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid
            THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::jsonb;
                RETURN;
            END IF;
"""


def _replace_redeemer(guard: str) -> None:
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.mantle_redeem_invitation(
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
            {guard}
            IF NOT EXISTS (
                SELECT 1 FROM auth.users WHERE id = p_grantee AND status = 'active'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::jsonb;
                RETURN;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(bucket, 0));
            IF EXISTS (
                SELECT 1 FROM auth.rate_buckets
                WHERE key = bucket AND window_start = window_at AND hits >= 10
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


def upgrade() -> None:
    _replace_redeemer(_GRANTEE_GUARD)


def downgrade() -> None:
    _replace_redeemer("")
