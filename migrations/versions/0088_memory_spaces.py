"""Add group memory space rules, proposals and Bot reader policy."""

from migrations import memory_space_access, memory_spaces

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    memory_spaces.upgrade()
    memory_space_access.upgrade()


def downgrade() -> None:
    memory_spaces.check_downgrade()
    memory_space_access.downgrade()
    memory_spaces.downgrade()
