"""Operator commands for a single Mantle installation."""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import SecretError, init_secrets, load_secrets
from mantle.core.settings import Settings
from mantle.substrate.backup_protocol import BackupDatabase

type DatabaseCheck = Callable[[str], Awaitable[bool]]
type RevisionReader = Callable[[str], Awaitable[str | None]]


class OctopusExport(Protocol):
    def __call__(
        self,
        dsn: str,
        owner: int,
        output: Path,
        *,
        memory_source: str | None,
        memory_dsn: str | None,
        agents: tuple[str, ...],
        report: Path | None,
    ) -> None: ...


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


def run_admin(
    check_database: DatabaseCheck,
    argv: Sequence[str] | None = None,
    *,
    octopus_export: OctopusExport | None = None,
    backup_database: BackupDatabase | None = None,
    read_revision: RevisionReader | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="mantle-admin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-secrets", help="Generate any missing identity keys")
    commands.add_parser(
        "init-device-ca", help="Initialize the instance device certificate authority"
    )
    commands.add_parser("doctor", help="Check the configured keys and database")
    upgrade = commands.add_parser(
        "upgrade",
        help="Check the installed upgrade candidate without making changes",
        allow_abbrev=False,
    )
    upgrade.add_argument("--dry-run", action="store_true", required=True, help="Read-only check")
    upgrade.add_argument("--to", help="Expected installed candidate version")
    upgrade.add_argument("--from", dest="source", type=Path, required=True, help="Local backups")
    upgrade.add_argument("--run", help="Backup run ID (default: latest)")
    upgrade.add_argument(
        "--work-dir", type=Path, default=Path("."), help="Local staging filesystem"
    )
    upgrade.add_argument(
        "--min-free-bytes",
        type=int,
        help="Local free space required (default: report available space)",
    )
    imports = commands.add_parser("import", help="Build an offline import bundle")
    old = imports.add_subparsers(dest="recipe", required=True).add_parser(
        "octopus", help="Export one Octopus account"
    )
    old.add_argument(
        "--dsn",
        default=os.getenv("MANTLE_OCTOPUS_DSN"),
        help="Source PostgreSQL DSN (prefer MANTLE_OCTOPUS_DSN)",
    )
    old.add_argument("--user-id", type=int, required=True, help="Numeric account ID in Octopus")
    old.add_argument("--output", type=Path, required=True, help="New private JSONL file")
    old.add_argument(
        "--memory-source",
        choices=("shared", "separate"),
        help="Include private octop_memory atoms from the main or a separate PostgreSQL database",
    )
    old.add_argument(
        "--memory-agent",
        action="append",
        default=[],
        help="Limit memory to this private agent ID (repeatable, required for separate databases)",
    )
    old.add_argument("--report", type=Path, help="Private migration counts and review fingerprints")
    backup = commands.add_parser("backup", help="Back up the instance to a folder")
    actions = backup.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="Dump the database, copy files, seal the secrets")
    create.add_argument("--to", type=Path, required=True, help="Backup destination folder")
    create.add_argument(
        "--without-secrets",
        action="store_true",
        help="Leave the secrets folder out (devices cannot reconnect after restore)",
    )
    for name, text in (("verify", "Check a backup run"), ("list", "List backup runs")):
        action = actions.add_parser(name, help=text)
        action.add_argument("--from", dest="source", type=Path, required=True)
        if name == "verify":
            action.add_argument("--run", help="Run ID (default: the latest)")
    restore = commands.add_parser("restore", help="Restore a backup into a new instance")
    restore.add_argument("--from", dest="source", type=Path, required=True)
    restore.add_argument("--run", help="Run ID (default: the latest)")
    restore.add_argument(
        "--without-secrets", action="store_true", help="Keep the current secrets folder"
    )
    for command in (create, restore):
        command.add_argument(
            "--storage",
            type=Path,
            required=True,
            help="Explicit local storage root of the offline instance",
        )
    args = parser.parse_args(argv)
    if args.command in ("backup", "restore"):
        if backup_database is None:
            print("No backup database adapter configured.", file=sys.stderr)
            return 2
        return _backup_command(args, backup_database)
    if args.command == "import":
        if not args.dsn or args.user_id <= 0 or octopus_export is None:
            print("Provide the source DSN and a positive Octopus user ID.", file=sys.stderr)
            return 2
        separate = args.memory_source == "separate"
        memory_dsn = os.getenv("MANTLE_OCTOPUS_MEMORY_DSN") if separate else None
        if (args.memory_source and not args.report) or (
            args.memory_agent and not args.memory_source
        ):
            print("Memory export needs --memory-source and --report.", file=sys.stderr)
            return 2
        if separate and (not memory_dsn or not args.memory_agent):
            print("Provide MANTLE_OCTOPUS_MEMORY_DSN and --memory-agent.", file=sys.stderr)
            return 2
        try:
            octopus_export(
                args.dsn,
                args.user_id,
                args.output,
                memory_source=args.memory_source,
                memory_dsn=memory_dsn,
                agents=tuple(args.memory_agent),
                report=args.report,
            )
        except FileExistsError:
            print("Output already exists. Choose another file.", file=sys.stderr)
            return 1
        except Exception:
            print(
                "Cannot export that account. Check source access, schema, data and output.",
                file=sys.stderr,
            )
            return 1
        print("Created a private Octopus import bundle. Review it before uploading.")
        if args.report:
            print("Keep the review report separate. Use it on the completed import page.")
        return 0
    try:
        settings = Settings()
    except ValidationError:
        print("Mantle configuration is invalid.", file=sys.stderr)
        return 1
    if args.command == "doctor":
        return asyncio.run(_doctor(settings, check_database))
    if args.command == "upgrade":
        return asyncio.run(_upgrade_command(args, settings, read_revision))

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


async def _upgrade_command(
    args: argparse.Namespace, settings: Settings, read_revision: RevisionReader | None
) -> int:
    import json
    from dataclasses import asdict
    from importlib.metadata import version

    from .upgrade import PreflightError, check_upgrade

    if read_revision is None or settings.database_url is None:
        print("Configure MANTLE_DATABASE_URL for the application role.", file=sys.stderr)
        return 2
    if settings.s3_endpoint is not None:
        print("This check requires a local storage backup.", file=sys.stderr)
        return 2
    try:
        revision = await read_revision(settings.database_url.get_secret_value())
        plan = check_upgrade(
            revision=revision,
            installed=version("mantle"),
            requested=args.to,
            destination=args.source,
            run_id=args.run,
            keys=settings.secrets_dir,
            require_device_ca=settings.device_endpoint is not None,
            passphrase=os.getenv("MANTLE_BACKUP_PASSPHRASE", ""),
            work_dir=args.work_dir,
            minimum_free_bytes=args.min_free_bytes,
            clock=SystemClock(),
        )
    except PreflightError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("Upgrade check failed. Verify the installation and configuration.", file=sys.stderr)
        return 1
    print(json.dumps(asdict(plan), sort_keys=True))
    return 0


def _backup_command(args: argparse.Namespace, database: BackupDatabase) -> int:
    import tarfile
    from importlib.metadata import PackageNotFoundError, version

    from mantle.core.roles import SCHEMA_HEAD
    from mantle.core.secrets import DEVICE_CA_FILE

    from .backup import BackupError, create_backup, restore_backup, runs, verify_backup

    try:
        settings = Settings()
    except ValidationError:
        print("Mantle configuration is invalid.", file=sys.stderr)
        return 1
    passphrase = os.environ.get("MANTLE_BACKUP_PASSPHRASE") or None
    try:
        if args.command == "backup" and args.action == "list":
            for run in runs(args.source):
                print(run)
            return 0
        if args.command == "backup" and args.action == "verify":
            manifest = verify_backup(args.source, args.run)
            print(f"Backup {manifest['run_id']} is complete ({len(manifest['blobs'])} files).")
            return 0
        if settings.s3_endpoint is not None:
            raise BackupError("Offline backup and restore require local storage")
        if args.command == "backup":
            url = os.environ.get("MANTLE_BACKUP_DATABASE_URL")
            if not url:
                print("Set MANTLE_BACKUP_DATABASE_URL (the mantle_backup role).", file=sys.stderr)
                return 2
            try:
                current = version("mantle")
            except PackageNotFoundError:
                current = "unknown"
            if (
                settings.device_endpoint is not None
                and not args.without_secrets
                and not (settings.secrets_dir / DEVICE_CA_FILE).is_file()
            ):
                raise BackupError("The configured device CA is missing")
            result = create_backup(
                database=database,
                database_url=url,
                storage=args.storage,
                secrets_dir=None if args.without_secrets else settings.secrets_dir,
                destination=args.to,
                passphrase=passphrase,
                schema_head=SCHEMA_HEAD,
                version=current,
            )
            print(
                f"Backup {result.run_id}: {result.blobs} files ({result.new_blobs} new), "
                f"{result.size} bytes in the run folder."
            )
            return 0
        url = os.environ.get("MANTLE_RESTORE_DATABASE_URL")
        if not url:
            print(
                "Set MANTLE_RESTORE_DATABASE_URL (the PostgreSQL superuser on the new, "
                "bootstrapped database).",
                file=sys.stderr,
            )
            return 2
        manifest = restore_backup(
            destination=args.source,
            run_id=args.run,
            database=database,
            superuser_url=url,
            storage=args.storage,
            secrets_dir=None if args.without_secrets else settings.secrets_dir,
            passphrase=passphrase,
        )
        print(
            f"Restored backup {manifest['run_id']} (schema {manifest['schema_head']}). "
            "Run the migrations, then start Mantle."
        )
        return 0
    except BackupError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, tarfile.TarError):
        print(
            "Backup operation failed. Check configuration, paths and archive integrity.",
            file=sys.stderr,
        )
        return 1
