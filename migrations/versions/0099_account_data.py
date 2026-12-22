"""Export of one account's rows, and account deletion after a waiting period (m16 §5)."""

from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None

_PURGE = (
    "mantle_close_account(uuid, timestamptz)",
    "mantle_purge_account(uuid, timestamptz)",
)


def upgrade() -> None:
    op.execute("""
        ALTER TABLE auth.users ADD COLUMN delete_after timestamptz;
        CREATE INDEX users_delete_after_idx ON auth.users (delete_after)
          WHERE delete_after IS NOT NULL;
        GRANT UPDATE (delete_after) ON auth.users TO mantle_app;
        GRANT SELECT (owner_id), DELETE ON admin.jobs TO mantle_maintenance;
    """)
    # Runs with the caller's rights: row-level security and column grants still apply.
    # Binary, vector and search columns never leave the database, so no key does either.
    op.execute("""
        CREATE FUNCTION public.mantle_export_rows(p_table text)
        RETURNS SETOF jsonb
        LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            picked text;
            target oid;
        BEGIN
            SELECT c.oid INTO target FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = p_table AND c.relkind IN ('r', 'p')
              AND NOT c.relispartition;
            SELECT string_agg(format('t.%I', a.attname), ', ' ORDER BY a.attnum) INTO picked
            FROM pg_attribute AS a
            WHERE a.attrelid = target AND a.attnum > 0 AND NOT a.attisdropped
              AND a.attname NOT IN ('owner_kind', 'owner_id')
              AND a.atttypid <> 'bytea'::regtype AND a.atttypid <> 'tsvector'::regtype
              AND a.atttypid <> 'public.vector'::regtype;
            IF picked IS NULL THEN
                RAISE undefined_table;
            END IF;
            RETURN QUERY EXECUTE format(
                'SELECT to_jsonb(x) FROM (SELECT %s FROM public.%I AS t '
                'WHERE t.owner_kind = ''user'' AND t.owner_id = $1) AS x', picked, p_table)
            USING NULLIF(current_setting('mantle.user_id', true), '')::uuid;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_close_account(p_user uuid, p_now timestamptz)
        RETURNS TABLE (sha256 text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            UPDATE auth.users AS u SET status = 'deleted', deleted_at = p_now, updated_at = p_now
            WHERE u.id = p_user AND u.delete_after <= p_now
              AND (NOT u.is_admin OR EXISTS (
                SELECT FROM auth.users AS o
                WHERE o.id <> u.id AND o.is_admin AND o.status = 'active'));
            IF NOT FOUND THEN
                RAISE EXCEPTION 'account is not due for deletion' USING ERRCODE = 'MA404';
            END IF;
            DELETE FROM auth.login_sessions WHERE user_id = p_user;
            RETURN QUERY SELECT b.sha256 FROM public.blobs AS b
                WHERE b.owner_kind = 'user' AND b.owner_id = p_user;
        END
        $$
    """)
    # Tables reference one another, so each pass removes what nothing else still needs.
    op.execute("""
        CREATE FUNCTION public.mantle_purge_account(p_user uuid, p_now timestamptz)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            waiting text[];
            blocked text[];
            relation text;
            gone uuid[];
        BEGIN
            PERFORM FROM auth.users
            WHERE id = p_user AND status = 'deleted' AND delete_after <= p_now FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'account is not due for deletion' USING ERRCODE = 'MA404';
            END IF;
            DELETE FROM public.group_members WHERE user_id = p_user;
            SELECT coalesce(array_agg(g.owner_id), '{}') INTO gone FROM public.groups AS g
            WHERE g.created_by = p_user AND NOT EXISTS (
                SELECT FROM public.group_members AS m WHERE m.group_id = g.id);
            SELECT array_agg(c.relname::text ORDER BY c.relname) INTO waiting
            FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
              AND EXISTS (SELECT FROM pg_attribute AS a
                          WHERE a.attrelid = c.oid AND a.attname = 'owner_kind');
            WHILE array_length(waiting, 1) > 0 LOOP
                blocked := '{}';
                FOREACH relation IN ARRAY waiting LOOP
                    BEGIN
                        EXECUTE format(
                            'DELETE FROM public.%I WHERE (owner_kind = ''user'' AND owner_id = $1) '
                            'OR (owner_kind = ''group'' AND owner_id = ANY($2))', relation)
                        USING p_user, gone;
                    EXCEPTION WHEN foreign_key_violation THEN
                        blocked := blocked || relation;
                    END;
                END LOOP;
                IF array_length(blocked, 1) = array_length(waiting, 1) THEN
                    RAISE EXCEPTION 'account rows still referenced: %', blocked;
                END IF;
                waiting := blocked;
            END LOOP;
            DELETE FROM admin.jobs WHERE owner_id = p_user;
            DELETE FROM auth.users WHERE id = p_user;
        END
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.mantle_export_rows(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.mantle_export_rows(text) TO mantle_app")
    op.execute("GRANT CREATE ON SCHEMA public TO mantle_maintenance")
    for signature in _PURGE:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO mantle_app")
        op.execute(f"ALTER FUNCTION public.{signature} OWNER TO mantle_maintenance")
    op.execute("REVOKE CREATE ON SCHEMA public FROM mantle_maintenance")


def downgrade() -> None:
    for signature in _PURGE:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("""
        DROP FUNCTION public.mantle_export_rows(text);
        REVOKE SELECT (owner_id), DELETE ON admin.jobs FROM mantle_maintenance;
        DROP INDEX auth.users_delete_after_idx;
        ALTER TABLE auth.users DROP COLUMN delete_after;
    """)
