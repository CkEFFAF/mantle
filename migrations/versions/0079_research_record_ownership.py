"""Bind experiment records to a tenant's project, idea and variant (m32)."""

import sqlalchemy as sa
from alembic import op

from migrations.rls import maintenance

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A variant belongs to an idea, not directly to a project. Keep the two
    # links in the same row so independent, valid IDs cannot be mixed.
    op.execute("""
        ALTER TABLE public.research_records
            ADD COLUMN scope_kind text NOT NULL DEFAULT 'project' CHECK (scope_kind='project'),
            ADD COLUMN idea_id uuid,
            ADD COLUMN variant_id uuid;
        CREATE UNIQUE INDEX scopes_record_project_idx
            ON public.scopes (owner_id, owner_kind, id, kind);
        CREATE UNIQUE INDEX research_ideas_record_scope_idx
            ON public.research_ideas (owner_id, owner_kind, scope_id, id);
        CREATE UNIQUE INDEX research_variants_record_idea_idx
            ON public.research_variants (owner_id, owner_kind, idea_id, id);
    """)
    # Bootstrap grants the maintenance role SELECT and UPDATE across forced RLS.
    # Never cast untrusted legacy keys or discard orphan records on upgrade.
    with maintenance():
        op.execute("""
            UPDATE public.research_records r SET idea_id=i.id
            FROM public.research_ideas i
            WHERE r.subject='idea' AND i.owner_id=r.owner_id AND i.owner_kind=r.owner_kind
              AND i.scope_id=r.scope_id AND i.id::text=r.subject_key;
            UPDATE public.research_records r SET idea_id=v.idea_id, variant_id=v.id
            FROM public.research_variants v JOIN public.research_ideas i
              ON i.owner_id=v.owner_id AND i.owner_kind=v.owner_kind AND i.id=v.idea_id
            WHERE r.subject='variant' AND v.owner_id=r.owner_id AND v.owner_kind=r.owner_kind
              AND i.scope_id=r.scope_id AND v.id::text=r.subject_key;
        """)
        orphan = op.get_bind().scalar(
            sa.text("""
                SELECT EXISTS (
                    SELECT 1 FROM public.research_records r
                    WHERE (r.subject<>'project' AND r.idea_id IS NULL)
                       OR NOT EXISTS (
                           SELECT 1 FROM public.scopes s
                           WHERE s.owner_id=r.owner_id AND s.owner_kind=r.owner_kind
                             AND s.id=r.scope_id AND s.kind='project'
                       )
                )
            """)
        )
    if orphan:
        raise RuntimeError("Cannot bind orphan experiment records to their project")
    op.execute("""
        ALTER TABLE public.research_records
          ADD CONSTRAINT research_records_bound_subject_check CHECK ((
            (subject='project' AND idea_id IS NULL AND variant_id IS NULL)
            OR (subject='idea' AND subject_key=idea_id::text AND variant_id IS NULL)
            OR (subject='variant' AND subject_key=variant_id::text AND idea_id IS NOT NULL)
          ) IS TRUE),
          ADD CONSTRAINT research_records_project_fk
            FOREIGN KEY (owner_id, owner_kind, scope_id, scope_kind)
            REFERENCES public.scopes (owner_id, owner_kind, id, kind) ON DELETE CASCADE,
          ADD CONSTRAINT research_records_idea_fk
            FOREIGN KEY (owner_id, owner_kind, scope_id, idea_id)
            REFERENCES public.research_ideas (owner_id, owner_kind, scope_id, id) ON DELETE CASCADE,
          ADD CONSTRAINT research_records_variant_fk
            FOREIGN KEY (owner_id, owner_kind, idea_id, variant_id)
            REFERENCES public.research_variants (owner_id, owner_kind, idea_id, id) ON DELETE CASCADE;
        CREATE INDEX research_records_variant_idx
            ON public.research_records (owner_id, owner_kind, idea_id, variant_id);
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.research_records
            DROP CONSTRAINT research_records_variant_fk,
            DROP CONSTRAINT research_records_idea_fk,
            DROP CONSTRAINT research_records_project_fk,
            DROP CONSTRAINT research_records_bound_subject_check,
            DROP COLUMN variant_id,
            DROP COLUMN idea_id,
            DROP COLUMN scope_kind;
        DROP INDEX public.research_variants_record_idea_idx;
        DROP INDEX public.research_ideas_record_scope_idx;
        DROP INDEX public.scopes_record_project_idx;
    """)
