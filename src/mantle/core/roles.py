"""Database role names shared by the bootstrap script, migrations and runtime checks."""

APP_ROLE = "mantle_app"
OWNER_ROLE = "mantle_owner"
MAINTENANCE_ROLE = "mantle_maintenance"
BACKUP_ROLE = "mantle_backup"

# The Alembic revision this build of Mantle expects. A unit test keeps it equal to the
# head of migrations/versions, and readiness fails while the database is behind it.
SCHEMA_HEAD = "0041e"
