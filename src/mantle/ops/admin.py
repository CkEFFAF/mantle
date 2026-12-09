"""Operator commands for a single Mantle installation."""

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence

from pydantic import ValidationError

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import SecretError, init_secrets, load_secrets
from mantle.core.settings import Settings

type DatabaseCheck = Callable[[str], Awaitable[bool]]


async def _doctor(settings: Settings, check_database: DatabaseCheck) -> int:
    failed = False
    try:
        load_secrets(settings.secrets_dir)
    except SecretError as error:
        print(f"Secrets: {error}", file=sys.stderr)
        failed = True
    else:
        print("Secrets: OK")

    if settings.database_url is None:
        print("Database: MANTLE_DATABASE_URL is not set.", file=sys.stderr)
        failed = True
    else:
        try:
            database_ready = await check_database(settings.database_url.get_secret_value())
        except (OSError, TimeoutError):
            database_ready = False
        if database_ready:
            print("Database: OK")
        else:
            print(
                "Database: the application role or current schema is unavailable.", file=sys.stderr
            )
            failed = True
    return int(failed)


def run_admin(check_database: DatabaseCheck, argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mantle-admin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-secrets", help="Generate any missing identity keys")
    commands.add_parser(
        "init-device-ca", help="Initialize the instance device certificate authority"
    )
    commands.add_parser("doctor", help="Check the configured keys and database")
    args = parser.parse_args(argv)
    try:
        settings = Settings()
    except ValidationError:
        print("Mantle configuration is invalid.", file=sys.stderr)
        return 1
    if args.command == "doctor":
        return asyncio.run(_doctor(settings, check_database))

    try:
        if args.command == "init-device-ca":
            initialized = init_device_ca(settings.secrets_dir, SystemClock())
            print("Device CA initialized." if initialized else "Device CA already initialized.")
            return 0
        created = init_secrets(settings.secrets_dir)
    except SecretError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"Initialized {len(created)} missing key files.")
    return 0
