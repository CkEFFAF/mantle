"""Require a dedicated migration connection for DDL."""

import os

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def migration_url() -> str:
    dsn = os.environ.get("MANTLE_MIGRATION_DATABASE_URL")
    if not dsn:
        raise RuntimeError("MANTLE_MIGRATION_DATABASE_URL is required for Alembic")
    try:
        url = make_url(dsn)
    except (ArgumentError, ValueError):
        raise RuntimeError("MANTLE_MIGRATION_DATABASE_URL must be a valid PostgreSQL URL") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise RuntimeError("Mantle migrations require a PostgreSQL URL")
    return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def run_migrations() -> None:
    url = migration_url()
    if context.is_offline_mode():
        context.configure(url=url, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
