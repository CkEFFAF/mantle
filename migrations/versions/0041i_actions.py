"""Private action history, undo state and durable pin revisions."""

from alembic import op

from migrations.rls import allow_group_writes, enable_tenant_rls, protect_owner

revision = "0041i"
down_revision = "0041h"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.action_log (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL, id uuid NOT NULL,
            scope_id text NOT NULL, target_owner_id uuid NOT NULL,
            actor jsonb NOT NULL, action text NOT NULL, target jsonb NOT NULL,
            before jsonb NOT NULL, after jsonb NOT NULL, undo jsonb,
            undoable boolean NOT NULL, sensitive boolean NOT NULL,
            undone_at timestamptz, run_id uuid, created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            CHECK (undoable = (undo IS NOT NULL)),
            CHECK (octet_length(undo::text) <= 524288),
            CHECK (undoable OR undone_at IS NULL)
        )
    """)
    op.execute("CREATE INDEX action_page ON public.action_log(owner_id,created_at DESC,id DESC)")
    op.execute("""CREATE INDEX action_scope_page ON public.action_log(
                  owner_id,scope_id,created_at DESC,id DESC)""")
    op.execute("""CREATE INDEX action_actor_page ON public.action_log(
                  owner_id,(actor->>'kind'),created_at DESC,id DESC)""")
    op.execute("""CREATE INDEX action_lineage ON public.action_log(
                  owner_id,(undo->>'lineage_id')) WHERE action LIKE 'memory.%'""")
    enable_tenant_rls("action_log")
    protect_owner("action_log")
    op.execute("GRANT SELECT,INSERT,UPDATE(undone_at) ON public.action_log TO mantle_app")
    # A pin can be deleted then recreated. Keep its counter across removals.
    op.execute("""
        CREATE TABLE public.pin_revisions (
            owner_kind public.owner_kind NOT NULL, owner_id uuid NOT NULL,
            scope_id text NOT NULL, ref_id uuid NOT NULL, version bigint NOT NULL,
            PRIMARY KEY (owner_id,scope_id,ref_id),
            FOREIGN KEY (ref_id,owner_kind,owner_id) REFERENCES public.refs(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (scope_id,owner_kind,owner_id) REFERENCES public.scopes(id,owner_kind,owner_id) ON DELETE CASCADE
        )
    """)
    enable_tenant_rls("pin_revisions")
    allow_group_writes("pin_revisions")
    protect_owner("pin_revisions")
    op.execute("GRANT SELECT,INSERT,UPDATE(version) ON public.pin_revisions TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.pin_revisions,public.action_log")
