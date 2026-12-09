"""Keep pending email changes separate from registration and password reset."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE auth.one_time_tokens DROP CONSTRAINT one_time_tokens_purpose_check, "
        "ADD COLUMN email_target public.citext, "
        "ADD CONSTRAINT one_time_tokens_purpose_check "
        "CHECK (purpose IN ('verify_email', 'reset_password', 'change_email')), "
        "ADD CONSTRAINT one_time_tokens_email_target_check "
        "CHECK ((purpose = 'change_email') = (email_target IS NOT NULL) "
        "AND (email_target IS NULL OR length(email_target::text) BETWEEN 3 AND 254))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM auth.one_time_tokens WHERE purpose = 'change_email'")
    op.execute(
        "ALTER TABLE auth.one_time_tokens DROP CONSTRAINT one_time_tokens_email_target_check, "
        "DROP CONSTRAINT one_time_tokens_purpose_check, DROP COLUMN email_target, "
        "ADD CONSTRAINT one_time_tokens_purpose_check "
        "CHECK (purpose IN ('verify_email', 'reset_password'))"
    )
