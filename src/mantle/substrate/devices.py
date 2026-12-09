"""PostgreSQL device registry accessed through tenant transactions."""

from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID

import asyncpg

from mantle.core.device_pki import CertificateRegistration
from mantle.core.tenancy import TenantContext

from .database import Connection, Database
from .devices_protocol import (
    CapabilityAd,
    Device,
    DeviceIdentity,
    Enrollment,
    EnrollmentCandidate,
    EnrollmentHints,
    EnrollmentToken,
    device_event,
    make_device,
    require_unique_ads,
    verify_token_draft,
)
from .events import PostgresEventLog
from .protocol import InvalidUnitOfWork, UnitOfWork, require_tenant, validate_scope_limit
from .registry import tenant_query

_FIELDS = """
    id, owner_id, name, labels, projects, inventory, inventory_hash, excluded, public_key,
    cert_serial, cert_expires_at, enrolled_at, last_inventory_at, protocol_version,
    client_version, status, last_seen_at, revoked_at
"""
_GET = f"SELECT {_FIELDS} FROM public.devices WHERE id = $1"
_LIST = f"""
    SELECT {_FIELDS} FROM public.devices WHERE ($1::uuid IS NULL OR id < $1)
    ORDER BY id DESC LIMIT $2
"""


def _device(row: asyncpg.Record) -> Device:
    fields = dict(row)
    for name in ("labels", "projects", "excluded"):
        fields[name] = tuple(fields[name])
    return Device(**fields)


def _token(row: asyncpg.Record) -> EnrollmentToken:
    suggested = row["suggested"]
    return EnrollmentToken(
        row["id"],
        row["owner_id"],
        EnrollmentHints(
            suggested["name"],
            tuple(suggested["labels"]),
            tuple(UUID(project) for project in suggested["projects"]),
        ),
        row["expires_at"],
    )


class PostgresDeviceRegistry:
    def __init__(self, database: Database, events: PostgresEventLog) -> None:
        self._database = database
        self._events = events

    @tenant_query
    async def create_enrollment(
        self,
        ctx: TenantContext | None,
        token: EnrollmentToken,
        digest: bytes,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> None:
        tenant = require_tenant(ctx)
        verify_token_draft(tenant, token, digest, now)
        suggested = {
            "name": token.hints.name,
            "labels": list(token.hints.labels),
            "projects": [str(project) for project in token.hints.projects],
        }
        async with self._database.unit_of_work(tenant, work) as unit:
            connection = unit.connection_for(self._database, tenant)
            await connection.execute(
                """
                INSERT INTO public.device_enrollment_tokens
                    (id, owner_kind, owner_id, token_hash, suggested, created_at, expires_at)
                VALUES ($1, 'user', $2, $3, $4, $5, $6)
                """,
                token.id,
                token.owner_id,
                digest,
                suggested,
                now,
                token.expires_at,
            )
            await self._events.append(
                tenant,
                device_event(token.owner_id, "device.enrollment_token.created", token.id),
                uow=unit,
            )

    async def enroll(
        self,
        digest: bytes,
        now: datetime,
        build: Callable[[EnrollmentToken], EnrollmentCandidate],
        *,
        work: UnitOfWork | None = None,
    ) -> Enrollment | None:
        if len(digest) != 32:
            return None
        async with self._database.unscoped_transaction(work) as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM public.mantle_claim_enrollment($1, $2)", digest, now
            )
            if row is None:
                return None
            token = _token(row)
            candidate = build(token)
            device = make_device(token, candidate, now)
            # The atomic claim supplies the owner for these writes only.
            bound = await conn.fetchval(
                """
                SELECT pg_catalog.set_config('mantle.user_id', $1, true)
                WHERE NULLIF(pg_catalog.current_setting('mantle.user_id', true), '') IS NULL
                """,
                str(token.owner_id),
            )
            if bound is None:
                raise InvalidUnitOfWork("Enrollment requires an unscoped transaction")
            await self._insert(conn, device)
            await conn.execute(
                "UPDATE public.device_enrollment_tokens SET device_id = $1 WHERE id = $2",
                device.id,
                token.id,
            )
            await self._events._insert(
                conn, device_event(token.owner_id, "device.enrolled", device.id)
            )
            await conn.fetchval("SELECT pg_catalog.set_config('mantle.user_id', '', true)")
            return Enrollment(device, candidate.certificate.pem)

    @staticmethod
    async def _insert(conn: Connection, device: Device) -> None:
        await conn.execute(
            """
            INSERT INTO public.devices
                (id, owner_kind, owner_id, name, labels, projects, inventory, inventory_hash,
                 excluded, public_key, cert_serial, cert_expires_at, enrolled_at, last_inventory_at,
                 protocol_version, client_version)
            VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $12, $13, $14)
            """,
            device.id,
            device.owner_id,
            device.name,
            device.labels,
            device.projects,
            device.inventory,
            device.inventory_hash,
            device.excluded,
            device.public_key,
            device.cert_serial,
            device.cert_expires_at,
            device.enrolled_at,
            device.protocol_version,
            device.client_version,
        )

    @tenant_query
    async def get(self, ctx: TenantContext | None, device_id: UUID) -> Device | None:
        async with self._database.tenant_transaction(ctx) as conn:
            row = await conn.fetchrow(_GET, device_id)
        return _device(row) if row is not None else None

    @tenant_query
    async def list_devices(
        self, ctx: TenantContext | None, *, limit: int = 50, before: UUID | None = None
    ) -> list[Device]:
        validate_scope_limit(limit)
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(_LIST, before, limit)
        return [_device(row) for row in rows]

    async def identity(self, device_id: UUID) -> DeviceIdentity | None:
        async with self._database.unscoped_transaction() as conn:
            row = await conn.fetchrow("SELECT * FROM public.mantle_device_identity($1)", device_id)
        if row is None:
            return None
        return DeviceIdentity(
            CertificateRegistration(
                row["id"], row["owner_id"], row["public_key"], row["cert_serial"], row["revoked_at"]
            ),
            row["cert_expires_at"],
        )

    @tenant_query
    async def list_ads(self, ctx: TenantContext | None, device_id: UUID) -> list[CapabilityAd]:
        async with self._database.tenant_transaction(ctx) as conn:
            rows = await conn.fetch(
                """
                SELECT capability, version, attributes, policy, health, updated_at
                FROM public.capability_ads WHERE device_id = $1 ORDER BY capability
                """,
                device_id,
            )
        return [CapabilityAd(**dict(row)) for row in rows]

    @tenant_query
    async def replace_ads(
        self, ctx: TenantContext | None, device_id: UUID, ads: Sequence[CapabilityAd]
    ) -> bool:
        tenant = require_tenant(ctx)
        require_unique_ads(ads)
        async with self._database.tenant_transaction(tenant) as conn:
            locked = await conn.fetchval(
                """
                SELECT id FROM public.devices WHERE id = $1 AND owner_id = $2
                AND owner_kind = 'user' AND revoked_at IS NULL FOR UPDATE
                """,
                device_id,
                tenant.user_id,
            )
            if locked is None:
                return False
            await conn.execute("DELETE FROM public.capability_ads WHERE device_id = $1", device_id)
            await conn.executemany(
                """
                INSERT INTO public.capability_ads
                    (device_id, owner_kind, owner_id, capability, version, attributes, policy, health,
                     updated_at)
                VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8)
                """,
                [
                    (
                        device_id,
                        tenant.user_id,
                        ad.capability,
                        ad.version,
                        ad.attributes,
                        ad.policy,
                        ad.health,
                        ad.updated_at,
                    )
                    for ad in ads
                ],
            )
            return True
