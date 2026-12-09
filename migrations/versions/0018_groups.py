"""Add groups, their members and the membership functions behind group principals.

The application only reads these tables. Every change goes through a SECURITY DEFINER
function owned by ``mantle_maintenance``: the tenant write policies admit any group
editor, which would otherwise let an editor promote itself to owner. Each function binds
the caller to ``mantle.user_id`` of the current transaction and checks the caller's role.
"""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_CALLER = "NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid"
_ACTIVE_CALLER = f"""
            caller := {_CALLER};
            IF caller IS NULL OR NOT EXISTS (
                SELECT 1 FROM auth.users WHERE id = caller AND status = 'active'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
"""
_FUNCTIONS = (
    "mantle_memberships(uuid)",
    "mantle_create_group(uuid, text, timestamptz)",
    "mantle_rename_group(uuid, text, timestamptz)",
    "mantle_group_members(uuid)",
    "mantle_set_group_member(uuid, text, text, timestamptz)",
    "mantle_remove_group_member(uuid, uuid, timestamptz)",
)
# A principal carries every membership in transaction settings, so both are bounded.
MAX_MEMBERSHIPS = 200
MAX_MEMBERS = 500


def _create_tables() -> None:
    op.execute(
        """
        CREATE TABLE public.groups (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL DEFAULT 'group'
            CHECK (owner_kind = 'group'),
          owner_id uuid NOT NULL CHECK (owner_id = id),
          name text NOT NULL
            CHECK (pg_catalog.char_length(name) BETWEEN 1 AND 80
                   AND name = pg_catalog.btrim(name)),
          created_by uuid NOT NULL,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT groups_owner_key UNIQUE (id, owner_kind, owner_id)
        )
        """
    )
    enable_tenant_rls("groups")
    protect_owner("groups")
    op.execute(
        """
        CREATE TABLE public.group_members (
          owner_kind public.owner_kind NOT NULL DEFAULT 'group'
            CHECK (owner_kind = 'group'),
          owner_id uuid NOT NULL,
          group_id uuid NOT NULL CHECK (group_id = owner_id),
          user_id uuid NOT NULL REFERENCES auth.users ON DELETE CASCADE,
          role text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
          added_by uuid NOT NULL,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, user_id),
          CONSTRAINT group_members_group_fkey FOREIGN KEY (group_id, owner_kind, owner_id)
            REFERENCES public.groups (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    # Principals are built from a user's memberships before any tenant context exists.
    op.execute("CREATE INDEX group_members_user_idx ON public.group_members (user_id)")
    enable_tenant_rls("group_members")
    protect_owner("group_members")
    op.execute("GRANT SELECT ON public.groups, public.group_members TO mantle_app")


def _create_functions() -> None:
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_memberships(p_user uuid)
        RETURNS TABLE (group_id uuid, role text)
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT m.group_id, m.role FROM public.group_members AS m
            JOIN auth.users AS u ON u.id = m.user_id AND u.status = 'active'
            WHERE m.user_id = p_user
            ORDER BY m.group_id
            LIMIT {MAX_MEMBERSHIPS}
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_create_group(p_group uuid, p_name text, p_now timestamptz)
        RETURNS TABLE (outcome text, member_id uuid, member_role text)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            caller uuid;
        BEGIN
            {_ACTIVE_CALLER}
            PERFORM pg_advisory_xact_lock(hashtextextended('group:member:' || caller::text, 0));
            IF (SELECT count(*) FROM public.group_members WHERE user_id = caller)
                >= {MAX_MEMBERSHIPS} THEN
                RETURN QUERY SELECT 'limit'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            INSERT INTO public.groups (id, owner_id, name, created_by, created_at, updated_at)
            VALUES (p_group, p_group, p_name, caller, p_now, p_now);
            INSERT INTO public.group_members (
                owner_id, group_id, user_id, role, added_by, created_at, updated_at
            ) VALUES (p_group, p_group, caller, 'owner', caller, p_now, p_now);
            INSERT INTO public.scopes (id, owner_kind, owner_id, kind, title, created_at, updated_at)
            VALUES ('group:' || p_group::text, 'group', p_group, 'group', p_name, p_now, p_now);
            RETURN QUERY SELECT 'created'::text, caller, 'owner'::text;
        END $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_rename_group(p_group uuid, p_name text, p_now timestamptz)
        RETURNS TABLE (outcome text, member_id uuid, member_role text)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            caller uuid;
        BEGIN
            {_ACTIVE_CALLER}
            PERFORM 1 FROM public.groups WHERE id = p_group FOR UPDATE;
            IF NOT EXISTS (
                SELECT 1 FROM public.group_members
                WHERE owner_id = p_group AND user_id = caller AND role = 'owner'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            UPDATE public.groups SET name = p_name, updated_at = p_now WHERE id = p_group;
            UPDATE public.scopes SET title = p_name, updated_at = p_now
            WHERE id = 'group:' || p_group::text AND owner_kind = 'group' AND owner_id = p_group;
            RETURN QUERY SELECT 'renamed'::text, caller, 'owner'::text;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.mantle_group_members(p_group uuid)
        RETURNS TABLE (
            user_id uuid, username text, role text, added_by uuid,
            created_at timestamptz, updated_at timestamptz
        )
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT m.user_id, u.username::text, m.role, m.added_by, m.created_at, m.updated_at
            FROM public.group_members AS m
            JOIN auth.users AS u ON u.id = m.user_id
            WHERE m.owner_id = p_group
              AND EXISTS (
                SELECT 1 FROM public.group_members AS me
                WHERE me.owner_id = p_group
                  AND me.user_id = NULLIF(
                    pg_catalog.current_setting('mantle.user_id', true), '')::uuid
              )
            ORDER BY m.created_at, m.user_id
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_set_group_member(
            p_group uuid, p_username text, p_role text, p_now timestamptz
        ) RETURNS TABLE (outcome text, member_id uuid, member_role text)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            caller uuid;
            target uuid;
            previous text;
        BEGIN
            {_ACTIVE_CALLER}
            IF p_role NOT IN ('owner', 'editor', 'viewer') THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            PERFORM 1 FROM public.groups WHERE id = p_group FOR UPDATE;
            IF NOT EXISTS (
                SELECT 1 FROM public.group_members
                WHERE owner_id = p_group AND user_id = caller AND role = 'owner'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            SELECT id INTO target FROM auth.users
            WHERE username OPERATOR(public.=) p_username::public.citext AND status = 'active';
            IF target IS NULL THEN
                RETURN QUERY SELECT 'no_user'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('group:member:' || target::text, 0));
            SELECT role INTO previous FROM public.group_members
            WHERE owner_id = p_group AND user_id = target;
            IF previous IS NULL THEN
                IF (SELECT count(*) FROM public.group_members WHERE owner_id = p_group)
                       >= {MAX_MEMBERS}
                   OR (SELECT count(*) FROM public.group_members WHERE user_id = target)
                       >= {MAX_MEMBERSHIPS} THEN
                    RETURN QUERY SELECT 'limit'::text, NULL::uuid, NULL::text;
                    RETURN;
                END IF;
                INSERT INTO public.group_members (
                    owner_id, group_id, user_id, role, added_by, created_at, updated_at
                ) VALUES (p_group, p_group, target, p_role, caller, p_now, p_now);
                RETURN QUERY SELECT 'added'::text, target, p_role;
                RETURN;
            END IF;
            IF previous = p_role THEN
                RETURN QUERY SELECT 'unchanged'::text, target, p_role;
                RETURN;
            END IF;
            IF previous = 'owner' AND NOT EXISTS (
                SELECT 1 FROM public.group_members
                WHERE owner_id = p_group AND role = 'owner' AND user_id <> target
            ) THEN
                RETURN QUERY SELECT 'last_owner'::text, target, previous;
                RETURN;
            END IF;
            UPDATE public.group_members SET role = p_role, updated_at = p_now
            WHERE owner_id = p_group AND user_id = target;
            RETURN QUERY SELECT 'changed'::text, target, p_role;
        END $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_remove_group_member(
            p_group uuid, p_user uuid, p_now timestamptz
        ) RETURNS TABLE (outcome text, member_id uuid, member_role text)
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            caller uuid;
            previous text;
        BEGIN
            {_ACTIVE_CALLER}
            PERFORM 1 FROM public.groups WHERE id = p_group FOR UPDATE;
            IF caller <> p_user AND NOT EXISTS (
                SELECT 1 FROM public.group_members
                WHERE owner_id = p_group AND user_id = caller AND role = 'owner'
            ) THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            SELECT role INTO previous FROM public.group_members
            WHERE owner_id = p_group AND user_id = p_user;
            IF previous IS NULL THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::text;
                RETURN;
            END IF;
            IF previous = 'owner' AND NOT EXISTS (
                SELECT 1 FROM public.group_members
                WHERE owner_id = p_group AND role = 'owner' AND user_id <> p_user
            ) THEN
                RETURN QUERY SELECT 'last_owner'::text, p_user, previous;
                RETURN;
            END IF;
            DELETE FROM public.group_members WHERE owner_id = p_group AND user_id = p_user;
            RETURN QUERY SELECT 'removed'::text, p_user, previous;
        END $$
        """
    )
    # A BYPASSRLS owner lets each function see the rows its own checks select, without
    # broad policies that every other function owned by mantle_owner would inherit.
    # Privileges are granted while mantle_owner still owns each function and carry over.
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO mantle_app")
    op.execute("GRANT CREATE ON SCHEMA public TO mantle_maintenance")
    for signature in _FUNCTIONS:
        op.execute(f"ALTER FUNCTION public.{signature} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA public FROM mantle_maintenance")


def upgrade() -> None:
    _create_tables()
    _create_functions()


def downgrade() -> None:
    with maintenance():
        for signature in _FUNCTIONS:
            op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("DROP TABLE public.group_members")
    op.execute("DROP TABLE public.groups")
