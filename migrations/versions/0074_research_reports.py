"""Deterministic weekly reports and snapshot invalidation receipts (m32 §4.13)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_reports (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text COLLATE "C" NOT NULL CHECK (char_length(scope_id)<=1024),
            period_start timestamptz NOT NULL,
            period_end timestamptz NOT NULL CHECK (period_end>period_start),
            template_version integer NOT NULL CHECK (template_version>0),
            body text NOT NULL CHECK (octet_length(body) BETWEEN 1 AND 1048576),
            sources jsonb NOT NULL CHECK (jsonb_typeof(sources)='array'
                                          AND jsonb_array_length(sources)<=10000),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,scope_id,period_start,template_version)
        );
        CREATE TABLE public.research_stale_snapshots (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            snapshot_id uuid NOT NULL,
            detected_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,snapshot_id),
            FOREIGN KEY (owner_id,owner_kind,snapshot_id)
                REFERENCES public.research_snapshots(owner_id,owner_kind,id) ON DELETE CASCADE
        );
    """)
    for table in ("research_reports", "research_stale_snapshots"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT,INSERT,UPDATE (period_end,body,sources,created_at)
            ON public.research_reports TO mantle_app;
        GRANT SELECT,INSERT ON public.research_stale_snapshots TO mantle_app;
        GRANT SELECT (id,owner_id,owner_kind,status,kind) ON public.scopes TO mantle_maintenance;
        GRANT SELECT (owner_id,scope_id) ON public.research_ideas,public.research_events,
            public.research_findings,public.research_claims,public.research_baselines
            TO mantle_maintenance;
        CREATE FUNCTION admin.research_report_projects(
            p_owner uuid,p_scope text,p_limit integer
        ) RETURNS TABLE(owner_id uuid,scope_id text,zone text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT s.owner_id, s.id, coalesce(u.time_zone,'UTC')
            FROM public.scopes s JOIN auth.users u ON u.id=s.owner_id
            WHERE nullif(current_setting('mantle.user_id',true),'') IS NULL
              AND s.owner_kind='user' AND s.kind='project' AND s.status='active'
              AND u.status='active'
              AND (p_owner IS NULL OR (s.owner_id,s.id)>(p_owner,p_scope COLLATE "C"))
              AND (EXISTS (SELECT FROM public.research_ideas r
                           WHERE r.owner_id=s.owner_id AND r.scope_id=s.id)
                OR EXISTS (SELECT FROM public.research_findings r
                           WHERE r.owner_id=s.owner_id AND r.scope_id=s.id)
                OR EXISTS (SELECT FROM public.research_claims r
                           WHERE r.owner_id=s.owner_id AND r.scope_id=s.id)
                OR EXISTS (SELECT FROM public.research_baselines r
                           WHERE r.owner_id=s.owner_id AND r.scope_id=s.id)
                OR EXISTS (SELECT FROM public.research_events r
                           WHERE r.owner_id=s.owner_id AND r.scope_id=s.id))
            ORDER BY s.owner_id,s.id LIMIT least(greatest(p_limit,1),200)
        $$;
        GRANT CREATE ON SCHEMA admin TO mantle_maintenance;
        ALTER FUNCTION admin.research_report_projects(uuid,text,integer) OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA admin FROM mantle_maintenance;
        REVOKE ALL ON FUNCTION admin.research_report_projects(uuid,text,integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION admin.research_report_projects(uuid,text,integer) TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION admin.research_report_projects(uuid,text,integer);
        REVOKE SELECT (owner_id,scope_id) ON public.research_ideas,public.research_events,
            public.research_findings,public.research_claims,public.research_baselines
            FROM mantle_maintenance;
        REVOKE SELECT (id,owner_id,owner_kind,status,kind) ON public.scopes FROM mantle_maintenance;
        DROP TABLE public.research_stale_snapshots;
        DROP TABLE public.research_reports;
    """)
