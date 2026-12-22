"""Bots may draft a project document for the owner to accept (m32 §4.21)."""

from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.research_candidates DROP CONSTRAINT research_candidates_tool_check;
        ALTER TABLE public.research_candidates ADD CONSTRAINT research_candidates_tool_check
            CHECK (tool IN (
                'research.idea.create','research.variant.derive','research.finding.add',
                'research.finding.update','research.claim.update','research.queue.submit',
                'research.queue.reorder','research.run.stop','research.baseline.register',
                'research.test_eval.request','research.board.design','research.snapshot.create',
                'research.doc.draft'
            ));
    """)


def downgrade() -> None:
    # The older schema has no name for these suggestions; accepted ones already became documents.
    op.execute("""
        DELETE FROM public.research_candidates WHERE tool='research.doc.draft';
        ALTER TABLE public.research_candidates DROP CONSTRAINT research_candidates_tool_check;
        ALTER TABLE public.research_candidates ADD CONSTRAINT research_candidates_tool_check
            CHECK (tool IN (
                'research.idea.create','research.variant.derive','research.finding.add',
                'research.finding.update','research.claim.update','research.queue.submit',
                'research.queue.reorder','research.run.stop','research.baseline.register',
                'research.test_eval.request','research.board.design','research.snapshot.create'
            ));
    """)
