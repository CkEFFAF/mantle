"""Read linked episode summaries only if the Bot can still read their evidence."""

from alembic import op


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.memory_episode_readable(e public.episodes, bot uuid, run uuid)
        RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
            SELECT bot IS NULL OR NOT EXISTS (
                SELECT FROM (
                    SELECT id AS memory_id FROM public.memory_items
                      WHERE owner_id=e.owner_id AND owner_kind=e.owner_kind AND episode_id=e.id
                    UNION ALL
                    SELECT memory_id FROM public.memory_lineage
                      WHERE owner_id=e.owner_id AND owner_kind=e.owner_kind AND episode_id=e.id
                    UNION ALL
                    SELECT memory_id FROM public.import_memory_sources
                      WHERE owner_id=e.owner_id AND owner_kind=e.owner_kind AND episode_id=e.id
                ) evidence
                JOIN public.memory_items m ON m.owner_id=e.owner_id AND m.owner_kind=e.owner_kind
                    AND m.id=evidence.memory_id
                WHERE m.status='deleted' OR NOT public.memory_bot_readable(m,bot,run)
            )
        $$;
        REVOKE ALL ON FUNCTION public.memory_episode_readable(public.episodes,uuid,uuid)
            FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.memory_episode_readable(public.episodes,uuid,uuid)
            TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.memory_episode_readable(public.episodes,uuid,uuid)")
