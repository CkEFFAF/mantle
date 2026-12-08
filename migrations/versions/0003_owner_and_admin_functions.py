"""Freeze row owners and expose instance administration through narrow functions.

The application role still has no privileges on the admin tables. PostgreSQL cannot tell
an administrator's request from any other request made as mantle_app, so table grants
would open the tables to every request. Instead the application may execute only the
functions below, each of which performs one validated operation.
"""

from alembic import op

from migrations.rls import protect_owner

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_DEFINER = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp"

FUNCTIONS = {
    "registration_policy()": f"""
        CREATE FUNCTION admin.registration_policy()
        RETURNS TABLE (registration_mode text, mfa_required text, has_admin boolean,
                       settings_version integer)
        {_DEFINER} STABLE AS $$
        BEGIN
          RETURN QUERY
          SELECT coalesce(s.settings ->> 'registration_mode', 'invite'),
                 coalesce(s.settings ->> 'mfa_required', 'none'),
                 s.settings ? 'first_admin_id',
                 s.version
          FROM admin.instance_settings AS s WHERE s.singleton;
        END $$
    """,
    "claim_first_admin(uuid)": f"""
        CREATE FUNCTION admin.claim_first_admin(p_user_id uuid) RETURNS boolean
        {_DEFINER} AS $$
        DECLARE existing jsonb;
        BEGIN
          -- The row lock makes concurrent registrations on a new instance wait here,
          -- and it is held until the caller's transaction commits or rolls back.
          SELECT settings INTO existing FROM admin.instance_settings WHERE singleton FOR UPDATE;
          IF existing ? 'first_admin_id' THEN
            RETURN false;
          END IF;
          UPDATE admin.instance_settings
          SET settings = settings || jsonb_build_object('first_admin_id', p_user_id),
              version = version + 1
          WHERE singleton;
          RETURN true;
        END $$
    """,
    "update_settings(integer,jsonb)": f"""
        CREATE FUNCTION admin.update_settings(p_expected_version integer, p_patch jsonb)
        RETURNS integer {_DEFINER} AS $$
        DECLARE setting_key text; new_version integer;
        BEGIN
          IF jsonb_typeof(p_patch) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Settings must be a JSON object' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          FOR setting_key IN SELECT jsonb_object_keys(p_patch) LOOP
            IF setting_key NOT IN ('registration_mode', 'mfa_required') THEN
              RAISE EXCEPTION 'Unknown instance setting %', setting_key
                USING ERRCODE = 'invalid_parameter_value';
            END IF;
          END LOOP;
          IF p_patch ? 'registration_mode'
             AND p_patch ->> 'registration_mode' NOT IN ('open', 'invite', 'closed') THEN
            RAISE EXCEPTION 'Invalid registration mode' USING ERRCODE = 'invalid_parameter_value';
          END IF;
          IF p_patch ? 'mfa_required'
             AND p_patch ->> 'mfa_required' NOT IN ('none', 'admins', 'all') THEN
            RAISE EXCEPTION 'Invalid second-factor requirement'
              USING ERRCODE = 'invalid_parameter_value';
          END IF;
          UPDATE admin.instance_settings
          SET settings = settings || p_patch, version = version + 1
          WHERE singleton AND version = p_expected_version
          RETURNING version INTO new_version;
          RETURN new_version;
        END $$
    """,
    "issue_invite(uuid,bytea,uuid,timestamp with time zone)": f"""
        CREATE FUNCTION admin.issue_invite(
          p_id uuid, p_code_hash bytea, p_created_by uuid, p_expires_at timestamptz
        ) RETURNS void {_DEFINER} AS $$
        BEGIN
          INSERT INTO admin.invite_codes (id, code_hash, created_by, expires_at)
          VALUES (p_id, p_code_hash, p_created_by, p_expires_at);
        END $$
    """,
    "consume_invite(bytea,uuid)": f"""
        CREATE FUNCTION admin.consume_invite(p_code_hash bytea, p_user_id uuid)
        RETURNS boolean {_DEFINER} AS $$
        BEGIN
          UPDATE admin.invite_codes SET used_at = now(), used_by = p_user_id
          WHERE code_hash = p_code_hash AND used_at IS NULL AND revoked_at IS NULL
            AND expires_at > now();
          RETURN FOUND;
        END $$
    """,
    "revoke_invite(uuid)": f"""
        CREATE FUNCTION admin.revoke_invite(p_id uuid) RETURNS boolean {_DEFINER} AS $$
        BEGIN
          UPDATE admin.invite_codes SET revoked_at = now()
          WHERE id = p_id AND used_at IS NULL AND revoked_at IS NULL;
          RETURN FOUND;
        END $$
    """,
    "list_invites(integer)": f"""
        CREATE FUNCTION admin.list_invites(p_limit integer)
        RETURNS TABLE (id uuid, created_by uuid, created_at timestamptz, expires_at timestamptz,
                       used_at timestamptz, used_by uuid, revoked_at timestamptz)
        {_DEFINER} STABLE AS $$
        BEGIN
          IF p_limit NOT BETWEEN 1 AND 200 THEN
            RAISE EXCEPTION 'Limit must be between 1 and 200'
              USING ERRCODE = 'invalid_parameter_value';
          END IF;
          RETURN QUERY
          SELECT i.id, i.created_by, i.created_at, i.expires_at, i.used_at, i.used_by,
                 i.revoked_at
          FROM admin.invite_codes AS i ORDER BY i.created_at DESC, i.id DESC LIMIT p_limit;
        END $$
    """,
}


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION public.mantle_owner_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
          IF (NEW.owner_kind IS DISTINCT FROM OLD.owner_kind
              OR NEW.owner_id IS DISTINCT FROM OLD.owner_id)
             AND current_user <> 'mantle_maintenance' THEN
            RAISE EXCEPTION 'The owner of a % row cannot change', TG_TABLE_NAME
              USING ERRCODE = 'check_violation';
          END IF;
          RETURN NEW;
        END $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.mantle_owner_immutable() FROM PUBLIC")
    protect_owner("scopes")

    op.execute("ALTER TABLE admin.invite_codes ADD COLUMN used_by uuid")
    op.execute(
        "ALTER TABLE admin.invite_codes ADD CONSTRAINT invite_codes_used_by_check "
        "CHECK ((used_at IS NULL) = (used_by IS NULL))"
    )
    for definition in FUNCTIONS.values():
        op.execute(definition)
    op.execute("GRANT USAGE ON SCHEMA admin TO mantle_app")
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION admin.{signature}")
    op.execute("REVOKE USAGE ON SCHEMA admin FROM mantle_app")
    op.execute("ALTER TABLE admin.invite_codes DROP COLUMN used_by")
    op.execute("DROP TRIGGER scopes_owner_immutable ON public.scopes")
    op.execute("DROP FUNCTION public.mantle_owner_immutable()")
