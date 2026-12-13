"""Private templates, immutable instantiated copies and cross-device layouts."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0042"
down_revision = "0041i"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.templates (
            owner_kind public.owner_kind NOT NULL, owner_id uuid NOT NULL,
            id uuid NOT NULL, name text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
            kind text NOT NULL CHECK (kind IN ('bot','workflow','record_schema','layout','prompt')),
            version bigint NOT NULL CHECK (version>0), body jsonb NOT NULL,
            source text NOT NULL, PRIMARY KEY (owner_id,id),
            CHECK (jsonb_typeof(body)='object' AND octet_length(body::text)<=65536),
            CHECK ((owner_kind='global' AND source='builtin') OR
                   (owner_kind='user' AND source IN ('user','plugin')))
        )
    """)
    # Seed before enabling forced RLS. Role templates remain independently versioned.
    op.execute("""
        INSERT INTO public.templates(owner_kind,owner_id,id,kind,name,version,body,source)
        SELECT 'global','00000000-0000-0000-0000-000000000000',id::uuid,kind,name,1,body::jsonb,'builtin'
        FROM (VALUES
          ('00000000-0000-0000-0000-000000004201','bot','整理助手','{"role":"general","version": 1,"instructions":"提炼结论，列出待确认事项和下一步。"}'),
          ('00000000-0000-0000-0000-000000004202','workflow','每周回顾','{"steps":["整理本周进展","标出阻塞","拟定下周计划"]}'),
          ('00000000-0000-0000-0000-000000004203','record_schema','会议记录','{"fields":["议题","决策","负责人","截止日期"]}'),
          ('00000000-0000-0000-0000-000000004204','layout','任务与资料','{"tree":{"type":"split","dir":"row","sizes":[55,45],"children":[{"type":"group","tabs":["tasks"],"active":"tasks"},{"type":"group","tabs":["library"],"active":"library"}]}}'),
          ('00000000-0000-0000-0000-000000004205','prompt','进展摘要','{"text":"请总结已完成的工作、存在的风险和下一步行动。"}')
        ) AS seed(id,kind,name,body)
    """)
    enable_tenant_rls("templates")
    protect_owner("templates")
    op.execute(
        "GRANT SELECT,INSERT,DELETE,UPDATE(name,body,version) ON public.templates TO mantle_app"
    )
    # An instance outlives its template. Origin IDs are historical values, never grants.
    op.execute("""
        CREATE TABLE public.template_instances (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'), owner_id uuid NOT NULL,
            id uuid NOT NULL, template_id uuid NOT NULL, version bigint NOT NULL,
            name text NOT NULL, kind text NOT NULL, body jsonb NOT NULL,
            created_at timestamptz NOT NULL, PRIMARY KEY (owner_id,id)
        )
    """)
    enable_tenant_rls("template_instances")
    protect_owner("template_instances")
    op.execute("GRANT SELECT,INSERT,DELETE ON public.template_instances TO mantle_app")
    op.execute("""
        CREATE TABLE public.device_handoffs (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'), owner_id uuid NOT NULL,
            id uuid NOT NULL, device_id uuid NOT NULL, packet jsonb NOT NULL,
            created_at timestamptz NOT NULL, PRIMARY KEY (owner_id,id),
            FOREIGN KEY (device_id,owner_kind,owner_id)
                REFERENCES public.devices(id,owner_kind,owner_id) ON DELETE CASCADE,
            CHECK (jsonb_typeof(packet)='object' AND octet_length(packet::text)<=131072)
        )
    """)
    enable_tenant_rls("device_handoffs")
    protect_owner("device_handoffs")
    op.execute("GRANT SELECT,INSERT,DELETE ON public.device_handoffs TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.device_handoffs,public.template_instances,public.templates")
