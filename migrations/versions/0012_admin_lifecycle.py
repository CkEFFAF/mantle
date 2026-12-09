"""Add paged invite administration and narrow administrative token retirement."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

_FUNCTIONS = (
    "list_invites(integer,uuid)",
    "issue_invite(uuid,bytea,uuid,timestamptz,timestamptz)",
    "revoke_invite(uuid,timestamptz)",
    "retire_account_tokens(uuid,uuid,timestamptz)",
)


def upgrade() -> None:
    op.execute("CREATE INDEX users_status_id_idx ON auth.users (status, id DESC)")
    op.execute("""
        CREATE FUNCTION admin.list_invites(p_limit integer, p_before uuid)
        RETURNS TABLE (
            id uuid, created_by uuid, created_at timestamptz, expires_at timestamptz,
            used_at timestamptz, used_by uuid, revoked_at timestamptz
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT i.id, i.created_by, i.created_at, i.expires_at, i.used_at, i.used_by, i.revoked_at
          FROM admin.invite_codes AS i
          WHERE p_before IS NULL OR i.id < p_before
          ORDER BY i.id DESC LIMIT greatest(0, least(p_limit, 200))
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.issue_invite(
            p_id uuid, p_hash bytea, p_actor uuid, p_now timestamptz, p_expires_at timestamptz
        )
        RETURNS TABLE (
            id uuid, created_by uuid, created_at timestamptz, expires_at timestamptz,
            used_at timestamptz, used_by uuid, revoked_at timestamptz
        )
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          INSERT INTO admin.invite_codes AS i (id, code_hash, created_by, created_at, expires_at)
          VALUES (p_id, p_hash, p_actor, p_now, p_expires_at)
          RETURNING i.id, i.created_by, i.created_at, i.expires_at, i.used_at, i.used_by, i.revoked_at
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.revoke_invite(p_id uuid, p_now timestamptz)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
          UPDATE admin.invite_codes SET revoked_at = p_now
          WHERE id = p_id AND used_at IS NULL AND revoked_at IS NULL;
          RETURN FOUND;
        END
        $$
    """)
    op.execute("""
        CREATE POLICY retire_account_tokens ON public.access_tokens
        FOR UPDATE TO mantle_owner
        USING (
          session_user = 'mantle_app' AND owner_kind = 'user'
          AND owner_id = NULLIF(current_setting('mantle.admin_token_target', true), '')::uuid
        )
        WITH CHECK (
          session_user = 'mantle_app' AND owner_kind = 'user' AND revoked_at IS NOT NULL
          AND owner_id = NULLIF(current_setting('mantle.admin_token_target', true), '')::uuid
        )
    """)
    op.execute("""
        CREATE FUNCTION admin.retire_account_tokens(p_session uuid, p_target uuid, p_now timestamptz)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE previous_target text := current_setting('mantle.admin_token_target', true);
        BEGIN
          IF NOT EXISTS (
              SELECT FROM auth.login_sessions AS s JOIN auth.users AS a ON a.id = s.user_id
              WHERE s.id = p_session
                AND s.user_id = NULLIF(current_setting('mantle.user_id', true), '')::uuid
                AND a.is_admin AND a.status = 'active'
                AND NOT s.mfa_pending AND s.revoked_at IS NULL
                AND s.idle_expires_at > p_now AND s.absolute_expires_at > p_now
                AND s.step_up_at BETWEEN p_now - interval '10 minutes' AND p_now
          ) OR NOT EXISTS (SELECT FROM auth.users AS u WHERE u.id = p_target AND NOT u.is_admin)
          THEN
            RAISE EXCEPTION 'Account token retirement requires an administrator session'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          PERFORM set_config('mantle.admin_token_target', p_target::text, true);
          UPDATE public.access_tokens SET revoked_at = p_now
          WHERE owner_kind = 'user' AND owner_id = p_target AND revoked_at IS NULL;
          PERFORM set_config('mantle.admin_token_target', coalesce(previous_target, ''), true);
        END
        $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")


def downgrade() -> None:
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION admin.{signature}")
    op.execute("DROP POLICY retire_account_tokens ON public.access_tokens")
    op.execute("DROP INDEX auth.users_status_id_idx")
