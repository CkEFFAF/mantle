"""Read-only checks for the installed upgrade candidate (m15)."""

import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from packaging.version import InvalidVersion, Version

from mantle.core.protocol import Clock
from mantle.core.roles import SCHEMA_HEAD
from mantle.core.secrets import DEVICE_CA_FILE

from .backup import verify_instance_backup

# Only advertise paths exercised on populated databases. Never infer a
# migration sequence by ordering revision strings or loading code from cwd.
TESTED_TRANSITIONS = frozenset(
    {
        ("0050a", "0050b"),
        ("0052", "0053"),
        ("0053", "0054"),
        ("0054", "0055"),
        ("0055", "0056"),
        ("0056", "0057"),
        ("0057", "0058"),
        ("0058", "0059"),
        ("0059", "0060"),
        ("0060", "0061"),
        ("0061", "0062"),
        ("0062", "0063"),
        ("0063", "0064"),
        ("0064", "0065"),
        ("0065", "0066"),
        ("0066", "0067"),
        ("0067", "0068"),
        ("0068", "0069"),
        ("0069", "0070"),
        ("0070", "0071"),
        ("0071", "0072"),
        ("0072", "0073"),
        ("0073", "0074"),
        ("0074", "0075"),
        ("0075", "0076"),
        ("0076", "0077"),
        ("0077", "0078"),
        ("0078", "0079"),
        ("0079", "0080"),
        ("0080", "0081"),
        ("0081", "0082"),
        ("0082", "0083"),
        ("0083", "0084"),
        ("0084", "0085"),
        ("0085", "0086"),
        ("0086", "0087"),
        ("0087", "0088"),
        ("0088", "0089"),
        ("0089", "0090"),
        ("0090", "0091"),
        ("0091", "0092"),
        ("0092", "0093"),
        ("0093", "0094"),
        ("0094", "0095"),
        ("0095", "0096"),
        ("0096", "0097"),
        ("0097", "0098"),
        ("0098", "0099"),
        ("0099", "0100"),
        ("0100", "0101"),
        ("0101", "0102"),
        ("0102", "0103"),
        ("0103", "0104"),
        ("0104", "0105"),
        ("0105", "0106"),
        ("0106", "0107"),
        ("0107", "0108"),
        ("0108", "0109"),
        ("0109", "0110"),
        ("0110", "0111"),
        ("0111", "0112"),
        ("0112", "0113"),
        ("0113", "0114"),
        ("0114", "0115"),
        ("0115", "0116"),
        ("0116", "0117"),
        ("0117", "0118"),
        ("0118", "0119"),
        ("0119", "0120"),
        ("0120", "0121"),
        ("0121", "0122"),
        ("0122", "0123"),
        ("0123", "0124"),
        ("0124", "0125"),
        ("0125", "0126"),
        ("0126", "0127"),
    }
)


# End-to-end restore, migration and mTLS reconnect drills (test_backup_reconnect).
# Deliberately pin both endpoints. Never infer support by traversing adjacent steps.
REHEARSED_UPGRADES = frozenset({("0050a", "0127"), ("0056", "0127")})


class PreflightError(Exception):
    """Fixed messages suitable for the operator console."""


@dataclass(frozen=True, slots=True)
class UpgradePlan:
    backup_run: str
    backup_version: str
    target_version: str
    source_revision: str
    target_revision: str
    backup_age_seconds: int
    free_bytes: int
    minimum_free_bytes: int | None
    dry_run: bool = True


def check_upgrade(
    *,
    revision: str | None,
    installed: str,
    requested: str | None,
    destination: Path,
    run_id: str | None,
    keys: Path,
    require_device_ca: bool,
    passphrase: str,
    work_dir: Path,
    minimum_free_bytes: int | None,
    clock: Clock,
) -> UpgradePlan:
    """Validate an offline local backup and the planned database transition."""
    if not revision:
        raise PreflightError("Cannot read a single database revision as mantle_app.")
    if revision != SCHEMA_HEAD and (revision, SCHEMA_HEAD) not in (
        TESTED_TRANSITIONS | REHEARSED_UPGRADES
    ):
        raise PreflightError(
            "No tested direct upgrade from this schema. Check intermediate releases."
        )
    try:
        target = Version(installed)
        if requested is not None and Version(requested) != target:
            raise PreflightError("Run this check with the requested Mantle version installed.")
    except InvalidVersion:
        raise PreflightError("Invalid target or installed version.") from None

    if minimum_free_bytes is not None and minimum_free_bytes < 1:
        raise PreflightError("The free space threshold must be positive.")
    if not work_dir.is_dir() or not os.access(work_dir, os.W_OK):
        raise PreflightError("Select an existing writable work directory.")
    try:
        free = shutil.disk_usage(work_dir).free
    except OSError:
        raise PreflightError("Cannot read free space in the work directory.") from None
    if free <= 0 or (minimum_free_bytes is not None and free < minimum_free_bytes):
        raise PreflightError("Insufficient free space in the work directory.")

    if not passphrase:
        raise PreflightError("Set MANTLE_BACKUP_PASSPHRASE to verify the encrypted key archive.")
    if require_device_ca and not (keys / DEVICE_CA_FILE).is_file():
        raise PreflightError("The configured device CA is missing.")
    try:
        manifest = verify_instance_backup(destination, run_id, keys, passphrase)
        created = datetime.fromisoformat(manifest["created_at"])
        if created.tzinfo is None:
            raise ValueError("Missing UTC offset")
        created = created.astimezone(UTC)
        backup_version = Version(manifest["mantle_version"])
        backup_id = str(manifest["run_id"])
        schema = manifest["schema_head"]
    except Exception:
        # Neither raw archive metadata nor database/crypto diagnostics are operator output.
        raise PreflightError(
            "Cannot verify the complete local backup, passphrase and instance keys."
        ) from None
    if schema != revision:
        raise PreflightError("Backup revision does not match the database.")
    if backup_version > target:
        raise PreflightError("The backup is from a newer release.")
    if not backup_id.startswith(created.strftime("%Y%m%dT%H%M%SZ-")):
        raise PreflightError("Backup timestamp does not match its run ID.")
    age = clock.now() - created
    if not timedelta() <= age < timedelta(hours=24):
        raise PreflightError("Select a backup from the last 24 hours or create a new one.")
    return UpgradePlan(
        backup_run=backup_id,
        backup_version=str(backup_version),
        target_version=str(target),
        source_revision=revision,
        target_revision=SCHEMA_HEAD,
        backup_age_seconds=int(age.total_seconds()),
        free_bytes=free,
        minimum_free_bytes=minimum_free_bytes,
    )
