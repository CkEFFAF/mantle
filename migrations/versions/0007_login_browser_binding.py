"""Store browser binding digests alongside login sessions."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE auth.login_sessions ADD COLUMN browser_binding_hash bytea "
        "CHECK (octet_length(browser_binding_hash) = 32)"
    )
    op.execute(
        "CREATE INDEX login_sessions_browser_idx ON auth.login_sessions (user_id, browser_binding_hash) "
        "WHERE browser_binding_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX auth.login_sessions_browser_idx")
    op.execute("ALTER TABLE auth.login_sessions DROP COLUMN browser_binding_hash")
