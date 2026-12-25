"""What a background command trains, how far it is, and bots revising the archive (0023)."""

from alembic import op

revision = "0118"
down_revision = "0117"
branch_labels = None
depends_on = None

_TOOLS = (
    "'research.idea.create','research.variant.derive','research.finding.add',"
    "'research.finding.update','research.claim.update','research.queue.submit',"
    "'research.queue.reorder','research.run.stop','research.baseline.register',"
    "'research.test_eval.request','research.board.design','research.snapshot.create',"
    "'research.doc.draft'"
)
_NEW = "'research.idea.update','research.variant.update'"


def _check(tools: str) -> None:
    op.execute(
        "ALTER TABLE public.research_candidates DROP CONSTRAINT research_candidates_tool_check;"
        "ALTER TABLE public.research_candidates ADD CONSTRAINT research_candidates_tool_check"
        f" CHECK (tool IN ({tools}))"
    )


def upgrade() -> None:
    _check(f"{_TOOLS},{_NEW}")
    op.execute("""
        ALTER TABLE public.background_commands
            ADD COLUMN variant_id uuid,
            ADD COLUMN run_id uuid,
            ADD COLUMN log_path text CHECK (char_length(log_path) BETWEEN 1 AND 1024),
            ADD COLUMN epoch integer CHECK (epoch >= 0),
            ADD COLUMN epochs integer CHECK (epochs > 0),
            ADD COLUMN epoch_at timestamptz,
            ADD COLUMN first_epoch integer CHECK (first_epoch >= 0),
            ADD COLUMN first_epoch_at timestamptz,
            ADD FOREIGN KEY (owner_id,owner_kind,variant_id)
                REFERENCES public.research_variants (owner_id,owner_kind,id)
                ON DELETE SET NULL (variant_id),
            ADD FOREIGN KEY (run_id,owner_kind,owner_id)
                REFERENCES public.experiments (id,owner_kind,owner_id) ON DELETE SET NULL (run_id);
        CREATE INDEX background_commands_run_idx
            ON public.background_commands (owner_id,run_id) WHERE run_id IS NOT NULL;
        CREATE INDEX background_commands_variant_idx
            ON public.background_commands (owner_id,variant_id) WHERE variant_id IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.background_commands
            DROP COLUMN first_epoch_at, DROP COLUMN first_epoch, DROP COLUMN epoch_at,
            DROP COLUMN epochs, DROP COLUMN epoch, DROP COLUMN log_path, DROP COLUMN run_id,
            DROP COLUMN variant_id
    """)
    op.execute(f"DELETE FROM public.research_candidates WHERE tool IN ({_NEW})")
    _check(_TOOLS)
