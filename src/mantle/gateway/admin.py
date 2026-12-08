"""Wire the offline operator CLI to the PostgreSQL diagnostics."""

from mantle.ops.admin import run_admin
from mantle.substrate.database import check_database


def main() -> int:
    return run_admin(check_database)
