"""Synthetic owner-scoped fixtures for the research storage contracts."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_group_store import OWNER, STRANGER

from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_protocol import Idea, Variant


def uid(n: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 68000 + n)


ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 19, tzinfo=UTC)
LATER = NOW + timedelta(minutes=1)
SCOPE = f"user:{OWNER}/project:research"
IDEA, VARIANT, RUN, SECOND, DEVICE = (uid(i) for i in range(5))


@pytest.fixture
async def research_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    try:
        archive = PostgresResearchStore(group_db)
        await archive.save_idea(ME, Idea(IDEA, SCOPE, "tail", "Tail recall"), NOW)
        await archive.save_variant(ME, Variant(VARIANT, IDEA, "v1", "Baseline"), NOW)
        for run in (RUN, SECOND):
            draft = ExperimentDraft(run, "vision", "seed", {}, ())
            await PostgresExperimentStore(group_db).create(ME, draft, NOW)
        async with group_db.tenant_transaction(ME) as conn:
            await conn.execute(
                """
                INSERT INTO public.devices (
                    id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
                    excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
                    last_inventory_at,protocol_version,client_version
                ) VALUES ($1,'user',$2,'GPU','{}','{}','{}',$3,'{}',$4,'ab68',$5,$6,$6,4,'0.1.0')
                """,
                DEVICE,
                OWNER,
                b"h" * 32,
                b"k" * 32,
                NOW + timedelta(days=30),
                NOW,
            )
        yield group_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for stmt in (
                "DELETE FROM public.research_citations WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_cited_files WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.library_items WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_baselines WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_findings WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_claims WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_events WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_error_classes WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_ideas WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.research_queues WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.experiments WHERE owner_id=ANY(%s::uuid[])",
                "DELETE FROM public.devices WHERE owner_id=ANY(%s::uuid[])",
            ):
                conn.execute(stmt, ([OWNER, STRANGER],))
