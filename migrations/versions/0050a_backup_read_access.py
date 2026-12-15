"""Let the read-only backup role read every table and sequence pg_dump must copy (M7-05)."""

from alembic import op

revision = "0050a"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT ON admin.record_schemas TO mantle_backup")
    op.execute("GRANT SELECT ON SEQUENCE admin.jobs_id_seq TO mantle_backup")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON SEQUENCE admin.jobs_id_seq FROM mantle_backup")
    op.execute("REVOKE SELECT ON admin.record_schemas FROM mantle_backup")
