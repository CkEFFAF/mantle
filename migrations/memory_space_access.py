"""W-07. Apply the latest group policy without replacing the W-06 consent checks."""

from alembic import op


def upgrade() -> None:
    op.execute("""
        ALTER FUNCTION public.memory_bot_readable(public.memory_items,uuid,uuid)
            RENAME TO memory_item_readable_0085;

        CREATE FUNCTION public.memory_bot_readable(m public.memory_items, bot uuid, run uuid)
        RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path=pg_catalog,pg_temp AS $$
            SELECT CASE
              WHEN m.owner_kind <> 'group' THEN public.memory_item_readable_0085(m,bot,run)
              -- Existing unregistered group scopes keep their original human RLS.
              -- New publications always have a corresponding group and role.
              WHEN bot IS NULL AND m.shared_from IS NULL AND NOT EXISTS (
                SELECT FROM public.groups g WHERE g.id=m.owner_id
              ) THEN public.mantle_can_read(m.owner_kind,m.owner_id)
              WHEN public.mantle_memory_space_role(m.owner_id) IS NULL THEN false
              WHEN bot IS NULL THEN true
              WHEN NOT EXISTS (
                SELECT FROM public.memory_space_rules r JOIN public.bots b
                  ON b.owner_kind='user' AND b.id=bot AND b.status='active'
                 AND b.owner_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid
                WHERE r.owner_id=m.owner_id AND r.reader_policy='members_bots'
              ) THEN false
              ELSE public.memory_item_readable_0085(m,bot,run) END
        $$;
        REVOKE ALL ON FUNCTION public.memory_bot_readable(public.memory_items,uuid,uuid)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.memory_bot_readable(public.memory_items,uuid,uuid)
            TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION public.memory_bot_readable(public.memory_items,uuid,uuid);
        ALTER FUNCTION public.memory_item_readable_0085(public.memory_items,uuid,uuid)
            RENAME TO memory_bot_readable;
    """)
