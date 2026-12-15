"""PostgreSQL device registry accessed through tenant transactions."""

import asyncio
import hmac
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import asyncpg

from mantle.core.device_pki import CertificateIdentity, CertificateRegistration
from mantle.core.tenancy import TenantContext

from .database import Connection, Database, _verify_app_role, asyncpg_dsn
from .devices_protocol import (
    CapabilityAd,
    Device,
    DeviceIdentity,
    DeviceLink,
    Enrollment,
    EnrollmentCandidate,
    EnrollmentHints,
    EnrollmentRelay,
    EnrollmentToken,
    InventoryUpdate,
    LinkAction,
    RelayUnavailable,
    device_event,
    make_device,
    require_unique_ads,
    verify_token_draft,
)
from .events import PostgresEventLog, _event
from .events_protocol import Event, validate_page
from .protocol import UnitOfWork, require_tenant, validate_scope_limit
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
_LINKS = "mantle_device_links"
_UPDATE_DEVICE = f"""
    UPDATE public.devices SET name = COALESCE($3, name), labels = COALESCE($4, labels)
    WHERE id = $1 AND owner_id = $2 AND owner_kind = 'user'
    RETURNING {_FIELDS}
"""


def _device(row: asyncpg.Record) -> Device:
    fields = dict(row)
    for name in ("labels", "projects", "excluded"):
        fields[name] = tuple(fields[name])
    return Device(**fields)


def _token(row: asyncpg.Record) -> EnrollmentToken:
    suggested = row["suggested"]
    via = suggested.get("relay")
    return EnrollmentToken(
        row["id"],
        row["owner_id"],
        EnrollmentHints(
            suggested["name"],
            tuple(suggested["labels"]),
            tuple(UUID(project) for project in suggested["projects"]),
            EnrollmentRelay(UUID(via["device"]), UUID(via["link"])) if via else None,
        ),
        row["expires_at"],
    )


@dataclass(frozen=True, slots=True)
class DeviceOption:
    id: UUID
    labels: tuple[str, ...]
    live_features: frozenset[str]
    ads: list[CapabilityAd] = field(default_factory=list)


async def _reserve_relay(conn: Connection, owner: UUID, relay: EnrollmentRelay) -> None:
    # Serialize redemption against a competing token, removal, or revocation.
    if not await conn.fetchval(
        """
        SELECT l.id FROM public.device_links l
        JOIN public.devices d ON d.owner_id=l.owner_id AND d.id=l.from_device
        WHERE l.owner_id=$1 AND l.id=$2 AND l.from_device=$3 AND l.kind='ssh'
          AND l.to_device IS NULL AND d.revoked_at IS NULL
        FOR SHARE OF d FOR UPDATE OF l
        """,
        owner,
        relay.link,
        relay.device,
    ):
        raise RelayUnavailable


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
        suggested: dict[str, object] = {
            "name": token.hints.name,
            "labels": list(token.hints.labels),
            "projects": [str(project) for project in token.hints.projects],
        }
        async with self._database.unit_of_work(tenant, work) as unit:
            connection = unit.connection_for(self._database, tenant)
            if relay := token.hints.relay:
                await _reserve_relay(connection, tenant.user_id, relay)
                suggested["relay"] = {"device": str(relay.device), "link": str(relay.link)}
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
            async with self._database.claimed_user(conn, token.owner_id):
                relay = token.hints.relay
                if relay:
                    await _reserve_relay(conn, token.owner_id, relay)
                await self._insert(conn, device)
                if relay and not await conn.fetchval(
                    """
                    UPDATE public.device_links SET to_device=$4, status='pending'
                    WHERE owner_id=$1 AND id=$2 AND from_device=$3 AND to_device IS NULL
                    RETURNING id
                    """,
                    token.owner_id,
                    relay.link,
                    relay.device,
                    device.id,
                ):
                    raise RelayUnavailable
                await conn.execute(
                    "UPDATE public.device_enrollment_tokens SET device_id = $1 WHERE id = $2",
                    device.id,
                    token.id,
                )
                await self._events._insert(
                    conn, device_event(token.owner_id, "device.enrolled", device.id)
                )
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
    async def placement_options(
        self,
        ctx: TenantContext,
        ids: tuple[UUID, ...],
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> list[DeviceOption]:
        """One scoped lookup, without loading potentially large inventory documents."""
        async with self._database.unit_of_work(ctx, work) as unit:
            conn = unit.connection_for(self._database, ctx)
            rows = await conn.fetch(
                """
                SELECT d.id,d.labels, CASE WHEN d.status='online' AND d.last_seen_at>$3
                    THEN d.job_features ELSE '{}'::text[] END AS features,a.capability,a.version,a.attributes,a.policy,a.health,a.updated_at
                FROM public.devices d LEFT JOIN public.capability_ads a
                  ON a.device_id=d.id AND a.owner_id=d.owner_id
                 AND a.capability IN ('shell.exec','compute.job')
                WHERE d.id=ANY($1::uuid[]) AND d.revoked_at IS NULL AND d.cert_expires_at>$2
            """,
                list(ids),
                now,
                now - timedelta(seconds=75),
            )
        result: dict[UUID, DeviceOption] = {}
        for row in rows:
            key = row["id"]
            ads = result.setdefault(
                key, DeviceOption(key, tuple(row["labels"]), frozenset(row["features"]))
            ).ads
            if row["capability"] is not None:
                ads.append(
                    CapabilityAd(
                        row["capability"],
                        row["version"],
                        row["attributes"],
                        row["policy"],
                        row["health"],
                        row["updated_at"],
                    )
                )
        return list(result.values())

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
            row = await conn.fetchrow(
                """
                SELECT active.*, pending.public_key AS next_key, pending.cert_serial AS next_serial,
                       pending.cert_expires_at AS next_expiry
                FROM public.mantle_device_identity($1) AS active
                LEFT JOIN public.mantle_pending_device_identity($1) AS pending ON TRUE
                """,
                device_id,
            )
        if row is None:
            return None
        pending = None
        if row["next_serial"] is not None:
            pending = DeviceIdentity(
                CertificateRegistration(
                    row["id"], row["owner_id"], row["next_key"], row["next_serial"], None
                ),
                row["next_expiry"],
            )
        return DeviceIdentity(
            CertificateRegistration(
                row["id"], row["owner_id"], row["public_key"], row["cert_serial"], row["revoked_at"]
            ),
            row["cert_expires_at"],
            pending,
        )

    async def change_link(self, link: DeviceLink, action: LinkAction, now: datetime) -> bool:
        async with self._database.unscoped_transaction() as conn:
            result = await conn.fetchrow(
                "SELECT * FROM public.mantle_device_link($1, $2, $3, $4, $5)",
                link.device_id,
                link.serial,
                link.connection_id,
                action,
                now,
            )
            if result is None:
                return False
            if result["changed"]:
                owner = result["owner_id"]
                kind: Literal["device.online", "device.offline"] = (
                    "device.online" if result["status"] == "online" else "device.offline"
                )
                async with self._database.claimed_user(conn, owner):
                    await self._events._insert(conn, device_event(owner, kind, link.device_id))
            if action == "attach":
                async with self._database.claimed_user(conn, result["owner_id"]):
                    await conn.execute(
                        "UPDATE public.devices SET job_features=$3 WHERE id=$1 AND connection_id=$2",
                        link.device_id,
                        link.connection_id,
                        list(link.job_features),
                    )
                await conn.execute(
                    "SELECT pg_catalog.pg_notify($1, $2)", _LINKS, str(link.device_id)
                )
            return True

    async def current_link(self, link: DeviceLink) -> bool:
        async with self._database.unscoped_transaction() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT public.mantle_current_device_link($1, $2)",
                    link.device_id,
                    link.connection_id,
                )
            )

    async def stage_certificate(
        self, link: DeviceLink, certificate: CertificateIdentity, now: datetime
    ) -> bool:
        if certificate.device_id != link.device_id:
            return False
        async with self._database.unscoped_transaction() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT public.mantle_stage_device_certificate($1, $2, $3, $4, $5, $6, $7)",
                    link.device_id,
                    link.serial,
                    link.connection_id,
                    certificate.serial,
                    certificate.public_key,
                    certificate.expires_at,
                    now,
                )
            )

    async def update_inventory(
        self, link: DeviceLink, now: datetime, prepare: Callable[[Device], InventoryUpdate]
    ) -> bool:
        async with self._database.unscoped_transaction() as conn:
            claimed = await conn.fetchrow(
                "SELECT * FROM public.mantle_device_link($1, $2, $3, 'touch', $4)",
                link.device_id,
                link.serial,
                link.connection_id,
                now,
            )
            if claimed is None:
                return False
            owner = claimed["owner_id"]
            async with self._database.claimed_user(conn, owner):
                row = await conn.fetchrow(_GET, link.device_id)
                if row is None:
                    return False
                previous = _device(row)
                snapshot = prepare(previous)
                changed = not hmac.compare_digest(snapshot.digest, previous.inventory_hash)
                await conn.execute(
                    """
                    UPDATE public.devices SET inventory = $2, inventory_hash = $3,
                        excluded = $4, last_inventory_at = $5 WHERE id = $1
                    """,
                    link.device_id,
                    snapshot.data,
                    snapshot.digest,
                    snapshot.excluded,
                    now,
                )
                if changed or not await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM public.capability_ads WHERE device_id = $1)",
                    link.device_id,
                ):
                    await self._write_ads(conn, owner, link.device_id, snapshot.ads)
                if changed:
                    await self._events._insert(
                        conn, device_event(owner, "device.inventory_changed", link.device_id)
                    )
            return True

    @tenant_query
    async def update_device(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        name: str | None,
        labels: tuple[str, ...] | None,
    ) -> Device | None:
        tenant = require_tenant(ctx)
        async with self._database.unit_of_work(tenant) as unit:
            conn = unit.connection_for(self._database, tenant)
            row = await conn.fetchrow(_UPDATE_DEVICE, device_id, tenant.user_id, name, labels)
            if row is None:
                return None
            await self._events.append(
                tenant, device_event(tenant.user_id, "device.updated", device_id), uow=unit
            )
            return _device(row)

    @tenant_query
    async def list_device_events(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        *,
        after: int | None = None,
        limit: int = 50,
    ) -> list[Event]:
        tenant = require_tenant(ctx)
        validate_page(after, limit)
        async with self._database.tenant_transaction(tenant) as conn:
            rows = await conn.fetch(
                """
                SELECT id, ts, owner_kind, owner_id, scope_id, actor, type, payload,
                       trust, request_id, provenance
                FROM public.events
                WHERE owner_kind = 'user' AND owner_id = $1
                  AND type LIKE 'device.%' AND payload->>'device_id' = $2
                  AND ($3::bigint IS NULL OR id > $3)
                ORDER BY id LIMIT $4
                """,
                tenant.user_id,
                str(device_id),
                after,
                limit,
            )
        return [_event(row) for row in rows]

    @tenant_query
    async def revoke(
        self,
        ctx: TenantContext | None,
        device_id: UUID,
        now: datetime,
        *,
        work: UnitOfWork | None = None,
    ) -> bool:
        tenant = require_tenant(ctx)
        async with self._database.unit_of_work(tenant, work) as unit:
            conn = unit.connection_for(self._database, tenant)
            revoked = await conn.fetchval(
                """
                WITH prior AS (
                    SELECT id, status FROM public.devices
                    WHERE id = $1 AND owner_id = $2 AND owner_kind = 'user' AND revoked_at IS NULL
                    FOR UPDATE
                )
                UPDATE public.devices AS d
                SET revoked_at = $3, status = 'offline', connection_id = NULL,
                    next_public_key = NULL, next_cert_serial = NULL, next_cert_expires_at = NULL
                FROM prior WHERE d.id = prior.id
                RETURNING prior.status
                """,
                device_id,
                tenant.user_id,
                now,
            )
            if revoked is None:
                return False
            if revoked == "online":
                await self._events.append(
                    tenant, device_event(tenant.user_id, "device.offline", device_id), uow=unit
                )
            await self._events.append(
                tenant, device_event(tenant.user_id, "device.revoked", device_id), uow=unit
            )
            await conn.execute("SELECT pg_catalog.pg_notify($1, $2)", _LINKS, str(device_id))
            return True

    @tenant_query
    async def list_ads(
        self, ctx: TenantContext | None, device_id: UUID, *, work: UnitOfWork | None = None
    ) -> list[CapabilityAd]:
        tenant = require_tenant(ctx)
        async with self._database.unit_of_work(tenant, work) as unit:
            conn = unit.connection_for(self._database, tenant)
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
            await self._write_ads(conn, tenant.user_id, device_id, ads)
            return True

    @staticmethod
    async def _write_ads(
        conn: Connection, owner_id: UUID, device_id: UUID, ads: Sequence[CapabilityAd]
    ) -> None:
        require_unique_ads(ads)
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
                    owner_id,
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


@asynccontextmanager
async def device_link_notifications(dsn: str) -> AsyncIterator[asyncio.Queue[UUID | None]]:
    """Listen on a separate application-role connection so requests keep the pool capacity."""
    connection = await asyncpg.connect(asyncpg_dsn(dsn), timeout=5, command_timeout=5)
    notices: asyncio.Queue[UUID | None] = asyncio.Queue(maxsize=1024)

    def put(notice: UUID | None) -> None:
        if notices.full():
            notices.get_nowait()
        notices.put_nowait(notice)

    def receive(_conn: object, _pid: int, _channel: str, payload: object) -> None:
        if not isinstance(payload, str):
            return
        try:
            device_id = UUID(payload)
        except ValueError:
            return
        put(device_id)

    try:
        await _verify_app_role(connection)
        connection.add_termination_listener(lambda _conn: put(None))
        await connection.add_listener(_LINKS, receive)
        yield notices
    finally:
        await connection.close(timeout=2)
