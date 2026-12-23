"""Keep one private learning memory per connected point (m31 §4.13)."""

from alembic import op
from sqlalchemy import text

from mantle.core.ids import UUID7Source
from mantle.core.protocol import IdSource
from mantle.core.sensitivity import classify
from migrations.memory_privileges import PROJECT, WITHDRAW, backfill_access

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def _backfill(ids: IdSource) -> None:
    """Read in bounded pages, using the same projection and classifier as live edits."""
    conn = op.get_bind()
    after = None
    while True:
        owners = (
            conn.execute(
                text("""
                SELECT DISTINCT owner_id FROM public.learn_nodes
                WHERE CAST(:after AS uuid) IS NULL OR owner_id>CAST(:after AS uuid)
                ORDER BY owner_id LIMIT 100
            """),
                {"after": after},
            )
            .scalars()
            .all()
        )
        if not owners:
            break
        for user in owners:
            cursor = None
            while True:
                keys = (
                    conn.execute(
                        text("""
                        SELECT id FROM public.learn_nodes WHERE owner_id=:owner
                          AND (CAST(:cursor AS uuid) IS NULL OR id>CAST(:cursor AS uuid))
                        ORDER BY id LIMIT 250
                    """),
                        {"owner": user, "cursor": cursor},
                    )
                    .scalars()
                    .all()
                )
                if not keys:
                    break
                rows = conn.execute(
                    text("""
                        SELECT * FROM public.learning_knowledge(:owner, CAST(:keys AS uuid[]))
                    """),
                    {"owner": user, "keys": keys},
                ).all()
                if rows:
                    conn.execute(
                        text("""
                            INSERT INTO public.memory_items AS m
                                (owner_id,owner_kind,id,scope_id,kind,content,trust,provenance,
                                 tier,created_at,updated_at,sensitivity)
                            VALUES (:owner,'user',:id,:scope,'knowledge',:body,'untrusted',
                                    jsonb_build_object('kind','system','source',CAST(:source AS text),
                                                       'ref',CAST(:ref AS text)),
                                    'tentative',:at,:at,:sensitivity)
                            ON CONFLICT (owner_id,(provenance->>'source')) WHERE kind='knowledge'
                            DO UPDATE SET status='active',content=excluded.content,
                                version=m.version+1,updated_at=greatest(m.updated_at,excluded.updated_at),
                                sensitivity=CASE WHEN m.sensitivity='sensitive' THEN m.sensitivity
                                    ELSE excluded.sensitivity END
                            WHERE m.status='expired' AND m.scope_id=excluded.scope_id
                        """),
                        [
                            {
                                "id": ids(),
                                "owner": user,
                                "scope": f"user:{user}/domain:learning/project:hub",
                                "body": row.body,
                                "source": f"learn.node:{row.node_id}",
                                "ref": f"learn_node:{row.node_id}",
                                "at": row.modified,
                                "sensitivity": classify(row.body),
                            }
                            for row in rows
                        ],
                    )
                cursor = keys[-1]
        after = owners[-1]


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.learn_nodes ADD COLUMN knowledge_suppressed boolean NOT NULL DEFAULT false;
        CREATE UNIQUE INDEX memory_items_knowledge_node_idx
          ON public.memory_items (owner_id,(provenance->>'source')) WHERE kind='knowledge';

        -- References use IDs, never the other node's private label, gist or notes.
        -- A common space is mandatory even if both endpoints have other memberships.
        CREATE FUNCTION public.learning_knowledge(person uuid, requested uuid[])
        RETURNS TABLE(node_id uuid,body text,modified timestamptz)
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
            SELECT n.id,concat_ws(chr(10),n.label,nullif(n.sense,''),nullif(n.gist,''),
                    string_agg(edges.line,chr(10) ORDER BY edges.id)),
                   greatest(n.updated_at,max(edges.modified))
            FROM public.learn_nodes n
            JOIN LATERAL (
                SELECT l.id,l.updated_at AS modified,
                    CASE WHEN l.src=n.id THEN l.type||' → '||l.dst::text
                         ELSE l.src::text||' → '||l.type END AS line
                FROM public.learn_links l
                WHERE (l.owner_id,l.owner_kind)=(n.owner_id,n.owner_kind)
                    AND (l.src=n.id OR l.dst=n.id) AND l.verified
                    AND l.status='accepted' AND l.type<>'undecided'
                    AND EXISTS (
                        SELECT FROM public.learn_memberships m
                        JOIN public.learn_memberships other
                          ON (m.owner_id,m.owner_kind,m.space_id) =
                            (other.owner_id,other.owner_kind,other.space_id)
                        WHERE (m.owner_id,m.owner_kind,m.node_id)=(n.owner_id,n.owner_kind,n.id)
                          AND m.state='joined'
                          AND other.node_id=CASE WHEN l.src=n.id THEN l.dst ELSE l.src END
                    )
                ORDER BY l.id LIMIT 5
            ) edges ON true
            WHERE n.owner_id=person AND n.owner_kind='user' AND NOT n.knowledge_suppressed
                AND (requested IS NULL OR n.id=ANY(requested))
                AND EXISTS (
                    SELECT FROM public.scopes s WHERE s.owner_id=person AND s.owner_kind='user'
                     AND s.id='user:'||person::text||'/domain:learning/project:hub'
                )
            GROUP BY n.owner_id,n.owner_kind,n.id
        $$;
        REVOKE ALL ON FUNCTION public.learning_knowledge(uuid,uuid[]) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.learning_knowledge(uuid,uuid[]) TO mantle_app;

        -- Owner withdrawal survives the normal purge of deleted memory items.
        CREATE FUNCTION public.suppress_learning_knowledge() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            UPDATE public.learn_nodes SET knowledge_suppressed=true
            WHERE owner_id=OLD.owner_id AND owner_kind=OLD.owner_kind
              AND 'learn.node:'||id::text=OLD.provenance->>'source';
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION public.suppress_learning_knowledge() FROM PUBLIC;
        CREATE TRIGGER learning_knowledge_suppressed AFTER UPDATE ON public.memory_items
          FOR EACH ROW WHEN (OLD.kind='knowledge' AND OLD.status<>'deleted' AND NEW.status='deleted')
          EXECUTE FUNCTION public.suppress_learning_knowledge();

        GRANT EXECUTE ON FUNCTION public.learning_knowledge(uuid,uuid[]) TO mantle_maintenance;
    """)
    with backfill_access(WITHDRAW + PROJECT):
        _backfill(UUID7Source())
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.learning_knowledge(uuid,uuid[]) FROM mantle_maintenance"
    )


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER learning_knowledge_suppressed ON public.memory_items;
        DROP FUNCTION public.suppress_learning_knowledge();
        DROP FUNCTION public.learning_knowledge(uuid,uuid[]);
        DROP INDEX public.memory_items_knowledge_node_idx;
        ALTER TABLE public.learn_nodes DROP COLUMN knowledge_suppressed;
    """)
    with backfill_access(WITHDRAW):
        op.execute("""
            UPDATE public.memory_items SET status='expired',content='[withdrawn]',version=version+1
            WHERE kind='knowledge' AND status<>'deleted'
        """)
