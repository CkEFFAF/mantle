"""Add nullable account locale and time zone preferences."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE auth.users ADD COLUMN locale text CHECK (length(locale) BETWEEN 2 AND 63), "
        "ADD COLUMN time_zone text CHECK (length(time_zone) BETWEEN 1 AND 64)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE auth.users DROP COLUMN locale, DROP COLUMN time_zone")
