"""What came back after a review council's opinions were adopted (0018 §8)."""

from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.review_councils
            ADD COLUMN previous_id uuid,
            ADD COLUMN redo_id uuid,
            ADD COLUMN redone_id uuid,
            ADD COLUMN redo_failed boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT review_councils_previous_fkey FOREIGN KEY (owner_id,previous_id)
                REFERENCES public.review_councils(owner_id,id) ON DELETE SET NULL (previous_id),
            ADD CONSTRAINT review_councils_redo_fkey FOREIGN KEY (redo_id,owner_kind,owner_id)
                REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE SET NULL (redo_id),
            ADD CONSTRAINT review_councils_redo_adopted CHECK
                (status='adopted' OR (redo_id IS NULL AND redone_id IS NULL AND NOT redo_failed)),
            ADD CONSTRAINT review_councils_redo_one_end CHECK (redone_id IS NULL OR NOT redo_failed);
        CREATE INDEX review_councils_previous_idx
            ON public.review_councils (owner_id,previous_id) WHERE previous_id IS NOT NULL;
        CREATE INDEX review_councils_redo_idx
            ON public.review_councils (owner_id,redo_id) WHERE redo_id IS NOT NULL;
        CREATE INDEX review_councils_redone_idx
            ON public.review_councils (owner_id,kind,redone_id) WHERE redone_id IS NOT NULL;
    """)


def downgrade() -> None:
    # Councils and what was adopted stay. Only the link to the new version is lost.
    op.execute("""
        DROP INDEX public.review_councils_redone_idx;
        DROP INDEX public.review_councils_redo_idx;
        DROP INDEX public.review_councils_previous_idx;
        ALTER TABLE public.review_councils
            DROP CONSTRAINT review_councils_redo_one_end,
            DROP CONSTRAINT review_councils_redo_adopted,
            DROP CONSTRAINT review_councils_redo_fkey,
            DROP CONSTRAINT review_councils_previous_fkey,
            DROP COLUMN redo_failed,
            DROP COLUMN redone_id,
            DROP COLUMN redo_id,
            DROP COLUMN previous_id;
    """)
