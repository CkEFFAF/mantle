"""Bind learning edits and additions to the revision actually reviewed (L-06)."""

from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The pre-0081 rows have no reliable revision, even when the text happens
    # to match. Keep them readable, but never infer approval from timestamps.
    op.execute("""
        ALTER TABLE public.learn_edits
          ADD COLUMN section_revision integer CHECK (section_revision > 0),
          ADD CONSTRAINT learn_edits_revision_fk
            FOREIGN KEY (owner_id, owner_kind, section_id, section_revision)
            REFERENCES public.learn_section_revisions (owner_id, owner_kind, section_id, revision)
            ON DELETE CASCADE;
        ALTER TABLE public.learn_additions
          ADD COLUMN section_revision integer CHECK (section_revision > 0),
          ADD COLUMN note_id uuid CHECK (note_id IS NULL OR state = 'note'),
          ADD CONSTRAINT learn_additions_revision_fk
            FOREIGN KEY (owner_id, owner_kind, section_id, section_revision)
            REFERENCES public.learn_section_revisions (owner_id, owner_kind, section_id, revision)
            ON DELETE CASCADE,
          ADD CONSTRAINT learn_additions_note_fk
            FOREIGN KEY (owner_id, owner_kind, note_id)
            REFERENCES public.learn_notes (owner_id, owner_kind, id)
            ON DELETE SET NULL (note_id);
        CREATE UNIQUE INDEX learn_additions_owner_note_idx
          ON public.learn_additions (owner_id, note_id) WHERE note_id IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.learn_additions DROP COLUMN note_id, DROP COLUMN section_revision;
        ALTER TABLE public.learn_edits DROP COLUMN section_revision;
    """)
