"""Wire the offline operator CLI to the PostgreSQL diagnostics."""

from mantle.importer.octopus import export_octopus
from mantle.ops.admin import run_admin
from mantle.substrate.backup import PostgresBackupDatabase
from mantle.substrate.database import check_database


def main() -> int:
    return run_admin(
        check_database, octopus_export=export_octopus, backup_database=PostgresBackupDatabase()
    )
