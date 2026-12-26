"""A task that waits for the owner's answer leaves its place to the next one (m22 §4.4)."""

from alembic import op

revision = "0123"
down_revision = "0122"
branch_labels = None
depends_on = None

# Same owner, privileges and query as 0072. %s leaves out the runs that take no place.
_SUPERVISION = """
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        SET LOCAL ROLE mantle_maintenance;
        CREATE OR REPLACE FUNCTION admin.supervision_queued_bots(p_user_limit integer, p_limit integer)
        RETURNS TABLE (owner_id uuid, bot_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT eligible.owner_id, eligible.bot_id
            FROM (
                SELECT DISTINCT ON (due.owner_id) due.*
                FROM (
                    SELECT DISTINCT ON (t.owner_id, t.bot_id)
                        t.owner_id, t.bot_id, t.priority, t.created_at, t.id
                    FROM public.tasks AS t WHERE t.status = 'queued' AND t.kind = 'regular'
                    ORDER BY t.owner_id, t.bot_id, t.priority DESC, t.created_at, t.id
                ) AS due
                JOIN public.bots AS b ON b.owner_id = due.owner_id AND b.id = due.bot_id
                WHERE b.status = 'active'
                  AND (SELECT count(*) FROM public.runs AS r
                       WHERE r.owner_id = due.owner_id AND r.status IN ('running', 'waiting')%s) < p_user_limit
                  AND (SELECT count(*) FROM public.runs AS r
                       WHERE r.owner_id = due.owner_id AND r.bot_id = due.bot_id
                         AND r.status IN ('running', 'waiting')%s) < b.max_concurrent_runs
                ORDER BY due.owner_id, due.priority DESC, due.created_at, due.id
            ) AS eligible
            ORDER BY eligible.priority DESC, eligible.created_at, eligible.id
            LIMIT LEAST(GREATEST(p_limit, 1), 100)
        $$;
        RESET ROLE;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
"""
_ASKED = """
                         AND NOT EXISTS (
                             SELECT FROM public.tasks AS asked
                             WHERE asked.id = r.task_id AND asked.owner_id = r.owner_id
                               AND r.status = 'waiting' AND asked.waiting_on = 'user')"""


def upgrade() -> None:
    op.execute(_SUPERVISION.replace("%s", _ASKED))


def downgrade() -> None:
    op.execute(_SUPERVISION.replace("%s", ""))
