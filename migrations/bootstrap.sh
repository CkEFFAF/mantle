#!/bin/sh
(
set -eu

: "${POSTGRES_USER:?Set POSTGRES_USER}"
: "${POSTGRES_DB:?Set POSTGRES_DB}"
: "${MANTLE_APP_PASSWORD:?Set MANTLE_APP_PASSWORD}"
: "${MANTLE_OWNER_PASSWORD:?Set MANTLE_OWNER_PASSWORD}"
: "${MANTLE_BACKUP_PASSWORD:?Set MANTLE_BACKUP_PASSWORD}"

psql --no-psqlrc --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv database POSTGRES_DB
\getenv app_password MANTLE_APP_PASSWORD
\getenv owner_password MANTLE_OWNER_PASSWORD
\getenv backup_password MANTLE_BACKUP_PASSWORD

-- Owns the schema and runs migrations. Forced row-level security applies to it.
CREATE ROLE mantle_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD :'owner_password';
-- The application. Every query runs under the tenant policies.
CREATE ROLE mantle_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  PASSWORD :'app_password';
-- Data migrations across tenants. Reachable only by SET ROLE from mantle_owner.
CREATE ROLE mantle_maintenance NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS;
GRANT mantle_maintenance TO mantle_owner WITH INHERIT FALSE, SET TRUE;
-- Read-only logical backups (pg_dump turns row security off and needs BYPASSRLS).
CREATE ROLE mantle_backup LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS
  PASSWORD :'backup_password';

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
ALTER DATABASE :"database" OWNER TO mantle_owner;
REVOKE CONNECT, TEMPORARY ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO mantle_app, mantle_backup;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO mantle_app, mantle_maintenance, mantle_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mantle_maintenance;
ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO mantle_maintenance;
ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
  GRANT SELECT ON TABLES TO mantle_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE mantle_owner IN SCHEMA public
  GRANT SELECT ON SEQUENCES TO mantle_backup;
SQL
)
