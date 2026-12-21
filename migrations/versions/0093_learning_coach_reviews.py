"""The learning coach's grading of short answers (learning.grade, 0007 §2 / 0009 LS-3-3).

Keyword rules still give the immediate result; the coach's judgment (points with quotes and a
short feedback) is stored next to the answer and replaces its score while the session runs.
"""

from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.learn_attempts ADD COLUMN review jsonb
            CHECK (review IS NULL OR (jsonb_typeof(review) = 'object'
                                      AND octet_length(review::text) <= 16384));
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.learn_attempts DROP COLUMN review")
