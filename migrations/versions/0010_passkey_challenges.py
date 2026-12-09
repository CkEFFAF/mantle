"""Add single-use WebAuthn challenges and unique external credential IDs."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE auth.passkey_challenges (
            id uuid PRIMARY KEY,
            purpose text NOT NULL CHECK (purpose IN ('enroll', 'login')),
            challenge_hash bytea NOT NULL CHECK (octet_length(challenge_hash) = 32),
            binding_hash bytea NOT NULL CHECK (octet_length(binding_hash) = 32),
            expires_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX passkey_challenges_expiry_idx ON auth.passkey_challenges (expires_at)")
    op.execute("""
        CREATE UNIQUE INDEX credentials_passkey_id_idx
        ON auth.credentials ((public_data->>'credential_id'))
        WHERE kind = 'passkey' AND confirmed_at IS NOT NULL
    """)
    op.execute(
        "GRANT SELECT, INSERT, DELETE ON auth.passkey_challenges TO mantle_app, mantle_maintenance"
    )
    op.execute("GRANT SELECT ON auth.passkey_challenges TO mantle_backup")


def downgrade() -> None:
    op.execute("DROP INDEX auth.credentials_passkey_id_idx")
    op.execute("DROP TABLE auth.passkey_challenges")
