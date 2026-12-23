"""Private provenance for user-confirmed imports from owned research projects."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The object and its project must match, even for two projects of the same owner.
    # Keep the original key if an object is later deleted. Never rebind a snapshot
    # to a different object that happens to have the same key.
    op.execute("""
        CREATE UNIQUE INDEX learn_sources_research_idx
            ON public.learn_sources(owner_id,owner_kind,id,kind);
        CREATE UNIQUE INDEX research_docs_learning_idx
            ON public.research_docs(owner_id,owner_kind,scope_id,id);
        CREATE UNIQUE INDEX research_findings_learning_idx
            ON public.research_findings(owner_id,owner_kind,scope_id,id);
        CREATE TABLE public.learn_research_origins (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            source_id uuid NOT NULL,
            source_kind text NOT NULL DEFAULT 'research' CHECK (source_kind='research'),
            project_id text COLLATE "C" NOT NULL,
            scope_kind text NOT NULL DEFAULT 'project' CHECK (scope_kind='project'),
            kind text NOT NULL CHECK (kind IN ('doc','finding')),
            object_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision>0),
            snapshot_version_id uuid,
            doc_id uuid,
            finding_id uuid,
            PRIMARY KEY (owner_id,owner_kind,source_id),
            CHECK ((kind='doc')=(snapshot_version_id IS NOT NULL)),
            CHECK (doc_id IS NULL OR (kind='doc' AND doc_id=object_id)),
            CHECK (finding_id IS NULL OR (kind='finding' AND finding_id=object_id)),
            FOREIGN KEY (owner_id,owner_kind,source_id,source_kind)
              REFERENCES public.learn_sources(owner_id,owner_kind,id,kind) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,project_id,scope_kind)
              REFERENCES public.scopes(owner_id,owner_kind,id,kind) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,project_id,doc_id)
              REFERENCES public.research_docs(owner_id,owner_kind,scope_id,id)
              ON DELETE SET NULL (doc_id),
            FOREIGN KEY (owner_id,owner_kind,project_id,finding_id)
              REFERENCES public.research_findings(owner_id,owner_kind,scope_id,id)
              ON DELETE SET NULL (finding_id)
        );
        CREATE INDEX learn_research_origins_object_idx
            ON public.learn_research_origins(owner_id,project_id,kind,object_id);
        GRANT SELECT, INSERT ON public.learn_research_origins TO mantle_app;
    """)
    enable_tenant_rls("learn_research_origins")
    protect_owner("learn_research_origins")


def downgrade() -> None:
    # Imported material remains privately available in learn_sources.
    op.execute("""
        DROP TABLE public.learn_research_origins;
        DROP INDEX public.research_findings_learning_idx;
        DROP INDEX public.research_docs_learning_idx;
        DROP INDEX public.learn_sources_research_idx;
    """)
