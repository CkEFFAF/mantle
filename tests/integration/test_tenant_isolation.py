"""Run every registered tenant query against two users and both implementations."""

import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

import asyncpg
import psycopg
import pytest
from conftest import (
    ALICE,
    ALICE_ROOT,
    BOB,
    BOB_ROOT,
    GLOBAL_ROOT,
    SEED_SCOPES,
    TEAM,
    TEAM_ROOT,
    DatabaseUrls,
    psycopg_url,
)

import mantle.substrate.repository as repositories
from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.account_export import PostgresAccountExport
from mantle.substrate.actions import PostgresActionStore
from mantle.substrate.agents import PostgresAgentStore
from mantle.substrate.auth import PostgresTokenStore
from mantle.substrate.automation_overview import PostgresAutomationOverviewStore
from mantle.substrate.background import PostgresBackgroundStore
from mantle.substrate.bot_connectors import PostgresBotConnectorStore
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.calendar_feeds import PostgresFeedStore
from mantle.substrate.captures import PostgresCaptureStore
from mantle.substrate.channels import PostgresChannelStore
from mantle.substrate.collections import PostgresCollectionStore
from mantle.substrate.connectors import PostgresConnectorStore
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.context_traces import PostgresContextTraceStore
from mantle.substrate.continuity import PostgresContinuityStore
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.daily import PostgresPlannerStore
from mantle.substrate.database import Database, WrongDatabaseRole, check_database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_activity import PostgresDeviceActivity
from mantle.substrate.device_notes import PostgresDeviceNoteStore
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.evaluations import PostgresEvaluationStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft, ForbiddenEventOwner
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.fakes import InMemoryScopeRepository
from mantle.substrate.groups import PostgresGroupStore
from mantle.substrate.handoff_documents import PostgresHandoffDocumentStore
from mantle.substrate.idempotency import PostgresIdempotencyStore
from mantle.substrate.idempotency_protocol import IdempotencyScope, StoredResponse
from mantle.substrate.imports import PostgresImportStore
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.layouts import PostgresLayoutStore
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_exam import PostgresExamStore
from mantle.substrate.learning_exam_plans import PostgresExamPlanStore
from mantle.substrate.learning_marks import PostgresMarkStore
from mantle.substrate.learning_practice import PostgresPracticeStore
from mantle.substrate.learning_research import PostgresLearningResearchStore
from mantle.substrate.learning_sites import PostgresSiteStore
from mantle.substrate.learning_visuals import PostgresVisualStore
from mantle.substrate.library import PostgresLibraryStore, PostgresLibraryUnit
from mantle.substrate.library_copies import PostgresLibraryCopies
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_audit import PostgresMemoryAudit
from mantle.substrate.memory_grants import PostgresMemoryGrantStore
from mantle.substrate.memory_policy import PostgresMemoryPolicyStore
from mantle.substrate.memory_spaces import PostgresMemorySpaceStore
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.nightly import PostgresNightStore
from mantle.substrate.panels import PostgresPanelStore
from mantle.substrate.papers import PostgresPaperStore
from mantle.substrate.paths import PostgresPathStore
from mantle.substrate.protected_memory import PostgresProtectedMemory
from mantle.substrate.protocol import MissingTenantContext, Owner, ScopeRepository
from mantle.substrate.providers import PostgresProviderStore
from mantle.substrate.records import PostgresRecordStore
from mantle.substrate.refs import PostgresRefStore
from mantle.substrate.registry import TENANT_QUERIES, TENANT_QUERY_MARKER
from mantle.substrate.reminders import PostgresReminderStore
from mantle.substrate.repository import PostgresScopeRepository
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_auto import PostgresAutoStore
from mantle.substrate.research_automation import PostgresAutomationStore
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_citations import PostgresCitationStore
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_lookup import PostgresResearchLookup
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_refs import PostgresResearchRefs
from mantle.substrate.research_reports import PostgresReportStore
from mantle.substrate.research_results import PostgresResultStore
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_weekly import PostgresWeeklyStore
from mantle.substrate.reviews import PostgresReviewStore
from mantle.substrate.rooms import PostgresRoomStore
from mantle.substrate.routing import PostgresRoutingStore
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.search import PostgresDirectory
from mantle.substrate.shares import PostgresSharingStore
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.transfers import PostgresTransferStore
from mantle.substrate.triggers import PostgresTriggerStore
from mantle.substrate.usage import PostgresUsageStore
from mantle.substrate.workflows import PostgresWorkflowStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

ALICE_CONTEXT = TenantContext(user_id=ALICE, group_ids=(TEAM,))
BOB_CONTEXT = TenantContext(user_id=BOB, group_ids=())
ALICE_VIEW = sorted([ALICE_ROOT, GLOBAL_ROOT, TEAM_ROOT])
BOB_VIEW = sorted([BOB_ROOT, GLOBAL_ROOT])

# One cross-tenant case per registered query, keyed by the query's qualified name.
TENANT_READS: dict[str, Callable[[ScopeRepository, TenantContext], Awaitable[list[str]]]] = {
    "PostgresScopeRepository.list_ids": lambda repository, context: repository.list_ids(context),
}
TENANT_EVENT_READS = {"PostgresEventLog.list"}
TENANT_WRITES = {"PostgresEventLog.append"}
TENANT_IDEMPOTENCY = {"PostgresIdempotencyStore.hold"}
TENANT_TOKEN_QUERIES = {
    "PostgresTokenStore.authorize_token",
    "PostgresTokenStore.list_tokens",
    "PostgresTokenStore.create_token",
    "PostgresTokenStore.revoke_token",
    "PostgresTokenStore.touch_token",
    "PostgresTokenStore.record_access_denied",
}
# The fake/PostgreSQL cases for these methods live in test_device_store.py.
TENANT_DEVICE_QUERIES = {
    "PostgresTransferStore.create",
    "PostgresTransferStore.get",
    "PostgresTransferStore.recent",
    "PostgresTransferStore.change",
    "PostgresDeviceSync.arm",
    "PostgresDeviceSync.receive",
    "PostgresDeviceSync.outcome",
    "PostgresDeviceSync.late",
    "PostgresDeviceSync.adopt",
    "PostgresHandoffDocumentStore.add",  # test_handoff_documents.py
    "PostgresHandoffDocumentStore.get",
    "PostgresHandoffDocumentStore.of_task",
    *(
        f"PostgresReviewStore.{name}"  # test_review_store.py
        for name in (
            *("open", "get", "latest", "planned", "replan", "start", "retry", "settle"),
            *("stop", "adopt", "history", "lenses", "keep", "forget", "answered", "handed"),
        )
    ),
    "PostgresRunLimitStore.get",  # test_run_limits.py
    "PostgresRunLimitStore.save",
    *(
        f"PostgresBackgroundStore.{name}"  # test_background_store.py
        for name in (
            *("start", "abandon", "get", "of_bot", "of_chat", "of_project", "open"),
            *("stopping", "finish", "tell", "checked", "wakes", "track", "reached", "uses"),
            *("recording", "record", "recorded", "asked", "course", "ask"),
        )
    ),
    *(
        f"PostgresDeviceNoteStore.{name}"  # test_device_note_store.py
        for name in ("of_device", "counts", "confirmed", "observe", "add", "edit", "remove")
    ),
    "PostgresAgentStore.refresh",
    "PostgresAgentStore.installs",
    "PostgresAgentStore.start",
    "PostgresAgentStore.finish",
    "PostgresAgentStore.sessions",
    # test_account_data.py
    "PostgresAccountExport.size",
    "PostgresAccountExport.files",
    "PostgresAccountExport.rows",
    # test_device_activity.py
    "PostgresDeviceActivity.recent",
    "PostgresDeviceActivity.link_changes",
    "PostgresDeviceActivity.running",
    "PostgresPathStore.links",
    "PostgresPathStore.add",
    "PostgresPathStore.probe",
    "PostgresPathStore.rate",
    "PostgresPathStore.remove",
    "PostgresDeviceRegistry.create_enrollment",
    "PostgresDeviceRegistry.get",
    "PostgresDeviceRegistry.list_devices",
    "PostgresDeviceRegistry.list_ads",
    "PostgresDeviceRegistry.placement_options",
    "PostgresDeviceRegistry.replace_ads",
    "PostgresDeviceRegistry.revoke",
    "PostgresDeviceRegistry.update_device",
    "PostgresDeviceRegistry.list_device_events",
}
TENANT_SHARING_QUERIES = {
    f"PostgresSharingStore.{name}"
    for name in (
        "invite",
        "redeem",
        "confirm",
        "change",
        "revoke",
        "grants",
        "grantee_names",
        "shared_devices",
        "shared_capabilities",
        "guest_history",
        "guest_job",
        "edit_shared",
    )
}

# The fake/PostgreSQL cases for these methods live in test_group_store.py.
TENANT_GROUP_QUERIES = {
    f"PostgresGroupStore.{name}"
    for name in (
        "create",
        "list_groups",
        "get",
        "rename",
        "list_members",
        "set_member",
        "remove_member",
    )
}
# The fake/PostgreSQL cases for these methods live in test_scope_store.py.
TENANT_SCOPE_QUERIES = {
    f"PostgresScopeStore.{name}" for name in ("roots", "get", "children", "create", "update")
}
# The fake/PostgreSQL cases for these methods live in test_record_store.py.
TENANT_RECORD_QUERIES = {
    f"PostgresRecordStore.{name}"
    for name in (
        "create",
        "get",
        "query",
        "update",
        "delete",
        "history",
        "link",
        "unlink",
        "links",
        "search",
    )
}
# The fake/PostgreSQL cases for these methods live in test_memory_store.py.
TENANT_MEMORY_QUERIES = {"PostgresMemoryPolicyStore.get", "PostgresMemoryPolicyStore.save"} | {
    f"PostgresMemoryStore.{name}"
    for name in (
        "remember",
        "get",
        "list_items",
        "active_count",
        "waiting_embeddings",
        "browse",
        "update",
        "retract",
        "feedback",
        "store_embedding",
        "recall",
        "search",
    )
}
TENANT_EPISODE_QUERIES = {
    f"PostgresEpisodeStore.{name}"
    for name in (
        "batch",
        "save_batch",
        "get",
        "page",
        "evidence",
        "store_embedding",
        "waiting_embeddings",
    )
}
TENANT_MEMORY_WRITER_QUERIES = {
    f"PostgresMemoryWriterStore.{name}"
    for name in (
        "finish",
        "postpone",
        "questions",
        "answer",
        "lineage",
        "undo",
        "written_in",
        "read_elsewhere",
    )
}
# See test_personal_evaluations.py for the owner and stranger contract.
TENANT_IMPORT_QUERIES = {
    f"PostgresImportStore.{name}"
    for name in (
        "create",
        "recent",
        "get",
        "review",
        "change",
        "parsed",
        "apply",
        "fail",
        "undo_batch",
    )
}
# Exercised by the two-owner contracts in test_library.py and test_office.py.
TENANT_LIBRARY_QUERIES = {"PostgresLibraryStore.transaction"} | {
    f"PostgresLibraryUnit.{name}"
    for name in (
        "scope",
        "catalog",
        "items",
        "item",
        "save",
        "versions",
        "version",
        "append",
        "blob",
        "reserve",
        "usage",
        "capacity",
        "upload",
        "manifest",
        "document",
        "documents",
        "save_document",
        "comment",
        "comments",
        "save_comment",
        "finish_comment_bot",
        "reserve_device_acceptance",
        "pending_device_acceptance",
        "office_lock",
        "set_office_lock",
        "office_locked",
        "office_handle",
        "save_office_handle",
        "office_preview",
        "save_office_preview",
        "delete_comment",
        "enqueue",
        "cache",
        "purge",
        "expired",
        "unreferenced",
    )
}
# The fake/PostgreSQL cases for these methods live in test_library_copies.py.
TENANT_LIBRARY_COPY_QUERIES = {
    f"PostgresLibraryCopies.{name}"
    for name in (
        "plan",
        "save_plan",
        "host_error",
        "use",
        "file",
        "copies",
        "short",
        "wanted",
        "spare",
        "stale",
        "surplus",
        "absent",
        "evict",
        "restored",
        "want",
        "touch",
        "keep",
        "forget",
    )
}
TENANT_LAYOUT_QUERIES = {
    f"PostgresLayoutStore.{name}" for name in ("list_layouts", "get", "save", "delete")
}
TENANT_EVALUATION_QUERIES = {
    f"PostgresEvaluationStore.{name}"
    for name in ("cases", "add", "remove", "start", "runs", "page", "advance", "signals")
}
TENANT_CONTEXT_QUERIES = {
    "PostgresContextSource.candidates",
    "PostgresContextSource.sensitive",
    "PostgresContextSource.earlier",
    "PostgresContextSource.visible_pieces",
    "PostgresContextTraceStore.get",
    "PostgresContextTraceStore.latest_use",
    "PostgresContextTraceStore.save",
    "PostgresContextTraceStore.mark_used",
}
# The fake/PostgreSQL cases for these methods live in test_ref_store.py.
TENANT_REF_QUERIES = {
    f"PostgresRefStore.{name}"
    for name in ("create", "get", "get_many", "backlinks", "pin", "unpin", "pins")
}
# The fake/PostgreSQL cases for these methods live in test_conversation_store.py.
TENANT_CONVERSATION_QUERIES = {
    f"PostgresConversationStore.{name}"
    for name in (
        "create",
        "summaries",
        "summary_target",
        "summary_batch",
        "save_summary",
        "list_conversations",
        "get",
        "update",
        "post",
        "messages",
        "sent",
        "mirror",
        "get_message",
        "claim_routing",
        "assign_task",
        "edit",
        "finish",
        "append_stream",
        "redact",
        "mark_answered",
        "search",
        "keep",
        "expire_quick",
    )
}
# The fake/PostgreSQL cases for these methods live in test_trigger_store.py.
TENANT_WORKFLOW_QUERIES = {
    f"PostgresWorkflowStore.{name}"
    for name in (
        "define",
        "get",
        "definitions",
        "run",
        "persist",
        "active",
        "read",
        "review",
        "decision",
        "input_for",
        "notice",
    )
}
TENANT_TRIGGER_QUERIES = {
    f"PostgresTriggerStore.{name}"
    for name in (
        "create",
        "get",
        "list_triggers",
        "save",
        "history",
        "previous",
        "receipt",
        "record",
        "complete",
        "input_for",
        "owner_active",
        "window_ready",
        "window",
    )
}

TENANT_TASK_QUERIES = {
    f"PostgresTaskStore.{name}"
    for name in (
        "create",
        "get",
        "list_tasks",
        "update",
        "transition",
        "stop_team",
        "start_next",
        "checkpoint",
        "wake_facts",
        "save_wake",
        "runs",
        "get_run",
        "claim_run",
        "device_job",
        "renew_run",
        "check_lease",
        "steer",
        "take_steering",
        "owner_waits",
        "work_in",
    )
}
# The fake/PostgreSQL cases for these methods live in test_bot_store.py.
TENANT_BOT_QUERIES = {
    f"PostgresBotStore.{name}"
    for name in ("create", "list_bots", "get", "update", "set_full_trust", "allow_admin")
}
# The fake/PostgreSQL cases for these methods live in test_routing_store.py.
# The fake/PostgreSQL cases for these methods live in test_device_access_store.py.
TENANT_DEVICE_ACCESS_QUERIES = {
    f"PostgresDeviceAccessStore.{name}"
    for name in (
        "grants",
        "grant",
        "revoke",
        "use",
        "request",
        "attach_message",
        "take_invocation",
        "consume_review",
        "agent_request",
        "close_agent_requests",
        "expire",
        "withdraw",
        "approvals",
        "get",
        "decide",
    )
}
# The fake/PostgreSQL cases for these methods live in test_experiment_store.py.
TENANT_EXPERIMENT_QUERIES = {
    f"PostgresExperimentStore.{name}"
    for name in (
        "create",
        "get",
        "page",
        "projects",
        "update",
        "log",
        "keys",
        "metric_stats",
        "series",
        "curves",
        "delete",
        "mark_stale",
    )
}
TENANT_ROUTING_QUERIES = {f"PostgresRoutingStore.{name}" for name in ("profiles", "put", "delete")}
# The fake/PostgreSQL cases for these methods live in test_usage_store.py.
TENANT_USAGE_QUERIES = {
    f"PostgresUsageStore.{name}"
    for name in (
        "record",
        "workflow_budget",
        "block_workflow_budget",
        "prompt_calibration",
        "daily_usage",
        "totals",
        "of_tasks",
        "spent",
        "windows",
        "observe",
        "limits",
        "create_limit",
        "update_limit",
        "delete_limit",
        "hosted_preference",
        "set_hosted_preference",
        "hosted_spent",
        "reserve_hosted",
        "settle_hosted",
    )
}
# The fake/PostgreSQL cases for these methods live in test_provider_store.py.
TENANT_PROVIDER_QUERIES = {
    f"PostgresProviderStore.{name}"
    for name in (
        "create",
        "list_accounts",
        "get",
        "update",
        "delete",
        "credential",
        "set_status",
        "set_enabled",
        "enabled",
    )
}
# SECURITY DEFINER functions owned by the BYPASSRLS maintenance role (detailed design §3.1).
MAINTENANCE_DEFINER_FUNCTIONS = {
    # Both refuse unless the account asked for deletion and its waiting period is over.
    "mantle_close_account",
    "mantle_purge_account",
    "mantle_memory_space_role",
    "mantle_lock_memory_space",
    "mantle_memory_proposal_source",
    "mantle_publish_memory_proposal",
    "mantle_expire_memory_proposals",
    "mantle_due_triggers",
    "mantle_hook_identity",
    "mantle_calendar_feed",
    "mantle_learning_site",
    "mantle_memberships",
    "mantle_create_group",
    "mantle_rename_group",
    "mantle_group_members",
    "mantle_set_group_member",
    "mantle_remove_group_member",
}


@pytest.fixture
async def app_database(migrated_database: DatabaseUrls) -> AsyncIterator[Database]:
    database = await Database.open(migrated_database.app, min_size=1, max_size=2)
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def scope_repository(request: pytest.FixtureRequest) -> ScopeRepository:
    if request.param == "postgres":
        return PostgresScopeRepository(request.getfixturevalue("app_database"))
    return InMemoryScopeRepository(SEED_SCOPES)


def test_every_postgres_repository_method_is_registered_and_covered() -> None:
    scope_classes = {
        cls
        for cls_name, cls in inspect.getmembers(repositories, inspect.isclass)
        if cls_name.startswith("Postgres") and cls.__module__ == repositories.__name__
    }
    public_methods = {
        f"{cls.__name__}.{name}": method
        for cls in scope_classes
        | {
            PostgresEventLog,
            PostgresBackgroundStore,
            PostgresBotConnectorStore,
            PostgresConnectorStore,
            PostgresTokenStore,
            PostgresDeviceRegistry,
            PostgresPathStore,
            PostgresDeviceActivity,
            PostgresAccountExport,
            PostgresExamPlanStore,
            PostgresAgentStore,
            PostgresHandoffDocumentStore,
            PostgresReviewStore,
            PostgresDeviceNoteStore,
            PostgresDeviceSync,
            PostgresTransferStore,
            PostgresSharingStore,
            PostgresGroupStore,
            PostgresScopeStore,
            PostgresRecordStore,
            PostgresMemoryStore,
            PostgresMemoryGrantStore,
            PostgresMemorySpaceStore,
            PostgresMemoryAudit,
            PostgresMemoryAccessLog,
            PostgresProtectedMemory,
            PostgresEpisodeStore,
            PostgresMemoryWriterStore,
            PostgresContextSource,
            PostgresContextTraceStore,
            PostgresEvaluationStore,
            PostgresLayoutStore,
            PostgresPlannerStore,
            PostgresCaptureStore,
            PostgresFeedStore,
            PostgresLearningStore,
            PostgresLearningResearchStore,
            PostgresAutomationOverviewStore,
            PostgresWorkspaceStore,
            PostgresContentStore,
            PostgresPracticeStore,
            PostgresExamStore,
            PostgresMarkStore,
            PostgresPaperStore,
            PostgresVisualStore,
            PostgresSiteStore,
            PostgresResearchStore,
            PostgresResearchLookup,
            PostgresResearchRefs,
            PostgresCitationStore,
            PostgresRunInfoStore,
            PostgresExpRecordStore,
            PostgresAutomationStore,
            PostgresCodeCardStore,
            PostgresResultStore,
            PostgresEventStore,
            PostgresFindingStore,
            PostgresQueueStore,
            PostgresRuleStore,
            PostgresDutyStore,
            PostgresAutoStore,
            PostgresBoardStore,
            PostgresReportStore,
            PostgresWeeklyStore,
            PostgresCandidateStore,
            PostgresReminderStore,
            PostgresSkillStore,
            PostgresCollectionStore,
            PostgresContinuityStore,
            PostgresLibraryStore,
            PostgresDirectory,
            PostgresActionStore,
            PostgresInboxStore,
            PostgresChannelStore,
            PostgresLibraryUnit,
            PostgresLibraryCopies,
            PostgresImportStore,
            PostgresMemoryPolicyStore,
            PostgresNightStore,
            PostgresRefStore,
            PostgresProviderStore,
            PostgresUsageStore,
            PostgresRoutingStore,
            PostgresBotStore,
            PostgresTaskStore,
            PostgresPanelStore,
            PostgresTriggerStore,
            PostgresWorkflowStore,
            PostgresConversationStore,
            PostgresRoomStore,
            PostgresDeviceAccessStore,
            PostgresExperimentStore,
        }
        for name, method in vars(cls).items()
        if not name.startswith("_")
        and inspect.iscoroutinefunction(method)
        and (cls is not PostgresTokenStore or name != "resolve_token_prefix")
        and (cls is not PostgresGroupStore or name != "memberships")
        and (cls is not PostgresRecordStore or name != "schemas")
        and (
            cls is not PostgresDeviceRegistry
            or name
            not in {
                "enroll",
                "identity",
                "change_link",
                "current_link",
                "stage_certificate",
                "update_inventory",
            }
        )
    }
    unregistered = {
        qualified
        for qualified, method in public_methods.items()
        if not getattr(method, TENANT_QUERY_MARKER, False)
    }
    assert not unregistered, f"Register these with @tenant_query: {sorted(unregistered)}"
    assert getattr(PostgresIdempotencyStore.hold, TENANT_QUERY_MARKER, False)
    covered = (
        set(TENANT_READS)
        | TENANT_EVENT_READS
        | TENANT_WRITES
        | TENANT_IDEMPOTENCY
        | TENANT_TOKEN_QUERIES
        | TENANT_DEVICE_QUERIES
        | TENANT_SHARING_QUERIES
        | TENANT_GROUP_QUERIES
        | {  # test_room_store.py
            f"PostgresRoomStore.{name}"
            for name in (
                "room",
                "targets",
                "set_open",
                "publish",
                "remove",
                "invite",
                "invitations",
                "revoke",
                "received",
                "decline",
                "join",
            )
        }
        | TENANT_SCOPE_QUERIES
        | TENANT_RECORD_QUERIES
        | {  # test_bot_connector_store.py
            f"PostgresBotConnectorStore.{name}" for name in ("list", "get", "put", "delete")
        }
        | {  # test_connector_store.py
            f"PostgresConnectorStore.{name}"
            for name in (
                "list",
                "assigned",
                "get",
                "create",
                "update",
                "refresh",
                "changes",
                "delete",
                "credential",
            )
        }
        | TENANT_MEMORY_QUERIES
        | {  # test_memory_grants_store.py
            "PostgresMemorySpaceStore.spaces",
            "PostgresMemorySpaceStore.rules",
            "PostgresMemorySpaceStore.put_rules",
            "PostgresMemorySpaceStore.submit",
            "PostgresMemorySpaceStore.proposals",
            "PostgresMemorySpaceStore.decide",
            "PostgresMemoryGrantStore.request",
            "PostgresMemoryGrantStore.grants",
            "PostgresMemoryGrantStore.decide",
        }
        | {"PostgresMemoryAudit.page"}  # test_memory_audit_store.py
        | {  # test_memory_access_log_store.py
            "PostgresMemoryAccessLog.append",
            "PostgresMemoryAccessLog.page",
        }
        | {  # test_protected_memory_store.py
            "PostgresProtectedMemory.list",
            "PostgresProtectedMemory.create",
            "PostgresProtectedMemory.access",
            "PostgresProtectedMemory.forget",
        }
        | TENANT_EVALUATION_QUERIES
        | TENANT_LAYOUT_QUERIES
        | {  # test_daily_store.py
            f"PostgresPlannerStore.{op}"
            for op in (
                "events_between",
                "get_event",
                "save_event",
                "delete_event",
                "todos",
                "get_todo",
                "save_todo",
                "delete_todo",
                "goals",
                "save_goal",
                "delete_goal",
                "save_milestone",
                "delete_milestone",
                "save_key_result",
                "delete_key_result",
                "marks_between",
                "set_marks",
                "checkins",
                "save_checkin",
            )
        }
        | {  # test_capture_store.py
            f"PostgresCaptureStore.{op}"
            for op in (
                "captures",
                "get_capture",
                "add_capture",
                "decide",
                "pending_count",
                "rules",
                "save_rule",
                "delete_rule",
                "hit_rule",
            )
        }
        | {  # test_learning_store.py
            f"PostgresLearningStore.{op}"
            for op in (
                "spaces",
                "save_space",
                "delete_space",
                "nodes",
                "save_node",
                "delete_node",
                "memberships",
                "set_membership",
                "remove_membership",
                "links",
                "known_relations",
                "get_link",
                "save_link",
                "delete_link",
                "settings",
                "save_settings",
                "sources",
                "get_source",
                "add_source",
                "record_additions",
                "mark_source",
            )
        }
        | {  # test_learning_content_store.py
            f"PostgresContentStore.{op}"
            for op in (
                "books",
                "get_book",
                "save_book",
                "delete_book",
                "chapters",
                "get_chapter",
                "save_chapter",
                "sections",
                "get_section",
                "save_section",
                "revisions",
                "notes",
                "get_note",
                "save_note",
                "delete_note",
            )
        }
        | {  # test_learning_practice_store.py
            f"PostgresPracticeStore.{op}"
            for op in (
                "reviews",
                "save_review",
                "enqueue",
                "feynman",
                "get_feynman",
                "save_feynman",
                "get_interview",
                "save_interview",
                "add_evidence",
                "evidence",
            )
        }
        | {  # test_learning_exam_store.py
            f"PostgresExamStore.{op}"
            for op in (
                "questions",
                "all_questions",
                "get_question",
                "save_question",
                "get_session",
                "sessions",
                "save_session",
                "attempts",
                "save_attempt",
                "get_attempt",
                "review_attempt",
            )
        }
        | {  # test_learning_exam_plans.py
            f"PostgresExamPlanStore.{op}"
            for op in ("list_plans", "get_plan", "save_plan", "fire", "clear_due")
        }
        | {"PostgresAutomationOverviewStore.overview"}  # test_automation_overview_store.py
        | {  # test_workspace_store.py
            f"PostgresWorkspaceStore.{op}"
            for op in (
                "keys_for_bot",
                "settings_for_bot",
                "automation_allowed",
                "list_workspaces",
                "ensure",
                "add_new_bots",
                "create",
                "update",
                "replace_bots",
                "delete",
            )
        }
        | {  # test_learning_research_store.py
            f"PostgresLearningResearchStore.{op}"
            for op in ("materials", "import_source", "origins", "chapters")
        }
        | {  # test_learning_marks_store.py
            f"PostgresMarkStore.{op}"
            for op in (
                "annotations",
                "save_annotation",
                "delete_annotation",
                "edits",
                "get_edit",
                "save_edit",
                "additions",
                "save_addition",
                "file_addition",
                "changes",
                "delete_addition",
            )
        }
        | {  # test_papers_store.py
            f"PostgresPaperStore.{op}"
            for op in (
                "papers",
                "get",
                "add",
                "update",
                "delete",
                "requeue",
                "progress",
                "assist",
                "finish",
                "outline",
                "blocks",
                "find_blocks",
                "media",
                "search",
                "translations",
                "translated",
                "save_translations",
                "marks",
                "save_mark",
                "get_mark",
                "delete_mark",
                "add_reply",
                "notes",
                "reading_state",
                "save_reading_state",
                "formula_key",
                "save_formula_key",
            )
        }
        | {  # test_learning_visuals_store.py
            f"PostgresVisualStore.{op}"
            for op in (
                "visuals",
                "get_visual",
                "save_visual",
                "replace_visual",
                "lessons",
                "save_lesson",
                "delete_lesson",
            )
        }
        | {  # test_learning_sites.py
            f"PostgresSiteStore.{op}" for op in ("sites", "publication", "publish", "revoke")
        }
        | {"PostgresResearchLookup.lookup"}  # test_research_lookup.py
        | {  # test_research_citations.py
            f"PostgresCitationStore.{op}"
            for op in ("material", "listed", "keep", "numbered", "copy")
        }
        | {  # test_research_refs.py
            f"PostgresResearchRefs.{op}" for op in ("search", "resolve", "card")
        }
        | {  # test_research_store.py
            f"PostgresResearchStore.{op}"
            for op in (
                "ideas",
                "get_idea",
                "save_idea",
                "variants",
                "find_variant",
                "count_variants",
                "get_variant",
                "save_variant",
                "repos",
                "save_repo",
                "links",
                "add_link",
                "delete_link",
                "delete_idea",
                "delete_variant",
                "next_code",
            )
        }
        | {  # test_research_runs_store.py
            f"PostgresRunInfoStore.{op}"
            for op in ("get", "for_variant", "for_variants", "open_runs", "save")
        }
        | {  # test_research_records_store.py
            f"PostgresExpRecordStore.{op}"
            for op in ("get", "save", "many", "scoring", "save_scoring", "metric_names")
        }
        | {  # test_research_automation_store.py
            f"PostgresAutomationStore.{op}"
            for op in ("get", "save", "unattended", "ended", "changes", "claim", "recent")
        }
        | {  # test_research_code_store.py
            f"PostgresCodeCardStore.{op}" for op in ("get", "project", "save")
        }
        | {  # test_research_results_store.py
            f"PostgresResultStore.{op}" for op in ("add", "for_runs", "catalog")
        }
        | {  # test_research_events_store.py
            f"PostgresEventStore.{op}"
            for op in (
                "add",
                "events",
                "by_fingerprint",
                "purge",
                "rules",
                "save_rule",
                "delete_rule",
            )
        }
        | {  # test_research_findings_store.py
            f"PostgresFindingStore.{op}"
            for op in (
                "findings",
                "get_finding",
                "save_finding",
                "claims",
                "get_claim",
                "save_claim",
                "delete_finding",
                "delete_claim",
                "baselines",
                "get_baseline",
                "save_baseline",
                "test_evals",
                "get_test_eval",
                "request_test_eval",
                "save_test_eval",
            )
        }
        | {  # test_research_queue_store.py
            f"PostgresQueueStore.{op}"
            for op in (
                "queue",
                "set_queue",
                "hold",
                "items",
                "recent",
                "epoch_samples",
                "trainings",
                "set_course",
                "get_item",
                "submit",
                "reorder",
                "transition",
                "gpus",
                "report_gpus",
                "spare_gpus",
                "set_spare_gpus",
            )
        }
        | {  # test_research_rules_store.py
            f"PostgresRuleStore.{op}"
            for op in (
                "get_rule",
                "rules",
                "save_rule",
                "delete_rule",
                "docs",
                "get_doc",
                "save_doc",
                "bump_revision",
                "mark_read",
                "reads",
                "onboarding",
            )
        }
        | {  # test_duty_store.py, test_diagnosis_store.py, test_duty_execution.py
            f"PostgresDutyStore.{op}"
            for op in (
                "assign",
                "assignments",
                "create",
                "diagnoses",
                "get",
                "latest",
                "recent",
                "made",
                "about",
                "cancel",
                "dismiss",
                "claim",
                "check_lease",
                "record_execution",
                "finish",
                "feedback",
            )
        }
        | {  # test_research_boards_store.py
            f"PostgresBoardStore.{op}"
            for op in (
                "boards",
                "get_board",
                "save_board",
                "delete_board",
                "snapshots",
                "get_snapshot",
                "save_snapshot",
                "latest_run",
                "metric_values",
            )
        }
        | {  # test_skills_store.py
            f"PostgresSkillStore.{op}"
            for op in ("skills", "get", "save", "delete", "bindings", "set_bindings", "resolved")
        }
        | {  # test_reminder_store.py
            f"PostgresReminderStore.{op}"
            for op in ("propose", "schedule", "reminders", "decide", "wake")
        }
        | {  # test_research_candidates_store.py
            f"PostgresCandidateStore.{op}" for op in ("propose", "candidates", "get", "decide")
        }
        | {  # test_research_weekly_store.py
            f"PostgresWeeklyStore.{op}"
            for op in ("timezone", "issues", "get", "save", "write", "material", "values")
        }
        | {  # test_research_reports_store.py
            f"PostgresReportStore.{op}"
            for op in (
                "timezone",
                "reports",
                "save_report",
                "material",
                "resolve_ref",
                "draft_refs",
                "set_refs",
                "embedded_snapshots",
                "mark_stale",
            )
        }
        | {  # test_research_auto_store.py
            f"PostgresAutoStore.{op}"
            for op in (
                "rules",
                "save_rule",
                "delete_rule",
                "record",
                "finish_firing",
                "firings",
                "notices",
                "request_stop",
                "stops",
                "set_stop",
            )
        }
        | {  # test_calendar_feed_store.py
            f"PostgresFeedStore.{op}" for op in ("active", "rotate", "revoke", "touch")
        }
        | {  # test_collection_store.py
            f"PostgresCollectionStore.{op}"
            for op in (
                "collections",
                "get_collection",
                "create_collection",
                "update_collection",
                "set_fields",
                "rows",
                "get_row",
                "save_row",
                "delete_row",
                "reveal",
                "history",
                "rows_for_bots",
            )
        }
        | {
            f"PostgresContinuityStore.{op}"
            for op in (
                "templates",
                "get",
                "save",
                "delete",
                "instances",
                "remember",
                "forget",
                "transfer",
                "handoff",
                "withdraw",
            )
        }
        | TENANT_LIBRARY_QUERIES
        | TENANT_LIBRARY_COPY_QUERIES
        | {"PostgresDirectory.lookup"}  # test_search_directory.py
        | {  # test_actions.py
            "PostgresActionStore.add",
            "PostgresActionStore.page",
            "PostgresActionStore.undo",
        }
        | {  # test_channels.py
            "PostgresChannelStore.create",
            "PostgresChannelStore.list_channels",
            "PostgresChannelStore.verify",
            "PostgresChannelStore.resend",
            "PostgresChannelStore.test",
            "PostgresChannelStore.update",
            "PostgresChannelStore.remove",
            "PostgresChannelStore.activity",
            "PostgresChannelStore.schedule",
            "PostgresChannelStore.prepare",
            "PostgresChannelStore.finish",
        }
        | {  # test_inbox.py
            "PostgresInboxStore.deliver",
            "PostgresInboxStore.page",
            "PostgresInboxStore.tasks",
            "PostgresInboxStore.get",
            "PostgresInboxStore.change",
            "PostgresInboxStore.save",
            "PostgresInboxStore.preferences",
            "PostgresInboxStore.workspace_settings",
            "PostgresInboxStore.resolve",
        }
        | TENANT_IMPORT_QUERIES
        | {"PostgresNightStore.step", "PostgresNightStore.expire_questions"}
        | TENANT_EPISODE_QUERIES
        | TENANT_MEMORY_WRITER_QUERIES
        | TENANT_CONTEXT_QUERIES
        | TENANT_REF_QUERIES
        | TENANT_PROVIDER_QUERIES
        | TENANT_USAGE_QUERIES
        | TENANT_ROUTING_QUERIES
        | TENANT_BOT_QUERIES
        | TENANT_TASK_QUERIES
        | TENANT_TRIGGER_QUERIES
        | {"PostgresPanelStore.read", "PostgresPanelStore.configure"}
        | TENANT_WORKFLOW_QUERIES
        | TENANT_CONVERSATION_QUERIES
        | TENANT_DEVICE_ACCESS_QUERIES
        | TENANT_EXPERIMENT_QUERIES
    )
    assert covered == set(TENANT_QUERIES), "Add a cross-tenant case per query"


@pytest.mark.integration
async def test_idempotency_rows_remain_in_their_user_or_anonymous_scope(
    app_database: Database,
) -> None:
    from datetime import timedelta

    now = SystemClock().now()
    store = PostgresIdempotencyStore(app_database)
    scopes = [IdempotencyScope(ALICE_CONTEXT), IdempotencyScope(None, "1" * 64)]
    for scope in scopes:
        async with store.hold(scope, "isolation") as holding:
            assert holding is not None
            await holding.claim(b"h" * 32, now + timedelta(hours=1))
            await holding.finish(StoredResponse(200, {"ok": True}))
    for scope in (IdempotencyScope(BOB_CONTEXT), IdempotencyScope(None, "2" * 64)):
        async with store.hold(scope, "isolation") as holding:
            assert holding is not None
            assert await holding.lookup(now) is None
    async with app_database.unscoped_transaction() as conn:
        assert await conn.fetchval("SELECT count(*) FROM public.idempotency_keys") == 0
    async with app_database.tenant_transaction(ALICE_CONTEXT) as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM public.idempotency_keys WHERE owner_kind = 'global'"
            )
            == 0
        )


@pytest.mark.parametrize("query_name", TENANT_READS)
async def test_registered_read_isolated(scope_repository: ScopeRepository, query_name: str) -> None:
    query = TENANT_READS[query_name]
    assert await query(scope_repository, ALICE_CONTEXT) == ALICE_VIEW
    assert await query(scope_repository, BOB_CONTEXT) == BOB_VIEW


@pytest.mark.integration
@pytest.mark.parametrize("query_name", sorted(TENANT_EVENT_READS | TENANT_WRITES))
async def test_registered_event_queries_are_tenant_scoped(
    app_database: Database, query_name: str
) -> None:
    event_log = PostgresEventLog(app_database, SystemClock())
    event = EventDraft(
        owner=Owner.user(ALICE),
        actor=EventActor("user", ALICE),
        type="user.registered",
        payload={},
        scope_id=ALICE_ROOT,
    )
    if query_name == "PostgresEventLog.append":
        with pytest.raises(ForbiddenEventOwner):
            await event_log.append(BOB_CONTEXT, event)
    else:
        appended = await event_log.append(ALICE_CONTEXT, event)
        assert await event_log.list(ALICE_CONTEXT, after=appended.id - 1) == [appended]
        assert await event_log.list(BOB_CONTEXT, after=appended.id - 1) == []


async def test_scope_list_bounds_and_context(scope_repository: ScopeRepository) -> None:
    with pytest.raises(MissingTenantContext):
        await scope_repository.list_ids(None)
    with pytest.raises(ValueError):
        await scope_repository.list_ids(ALICE_CONTEXT, limit=0)
    assert await scope_repository.list_ids(BOB_CONTEXT, limit=1) == BOB_VIEW[:1]


@pytest.mark.integration
async def test_transaction_refuses_missing_context(app_database: Database) -> None:
    with pytest.raises(MissingTenantContext):
        async with app_database.tenant_transaction(None):
            pytest.fail("The body of a tenant transaction requires a context")


@pytest.mark.integration
def test_catalog_forces_isolation_on_all_application_tables(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        extensions = connection.execute("SELECT extname FROM pg_extension").fetchall()
        assert {"vector", "pg_trgm", "citext"} <= {extension[0] for extension in extensions}
        tables = connection.execute(
            """
            SELECT relation.relname, relation.relrowsecurity, relation.relforcerowsecurity,
              EXISTS (SELECT FROM pg_attribute WHERE attrelid = relation.oid
                      AND attname = 'owner_id' AND NOT attisdropped),
              EXISTS (SELECT FROM pg_attribute WHERE attrelid = relation.oid
                      AND attname = 'owner_kind' AND NOT attisdropped),
              EXISTS (SELECT FROM pg_policy WHERE polrelid = relation.oid AND polname = 'tenant'),
              EXISTS (SELECT FROM pg_constraint WHERE conrelid = relation.oid
                      AND (conname = relation.relname || '_global_owner_check'
                        OR (coninhcount > 0 AND EXISTS (
                              SELECT FROM pg_inherits AS ancestry
                              JOIN pg_class AS parent ON parent.oid = ancestry.inhparent
                              WHERE ancestry.inhrelid = relation.oid
                                AND conname = parent.relname || '_global_owner_check'))))
            FROM pg_class AS relation JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
            WHERE schema.nspname = 'public' AND relation.relkind IN ('r', 'p')
              AND relation.relname <> 'alembic_version'
            """
        ).fetchall()
        assert any(table[0] == "scopes" for table in tables)
        for name, *checks in tables:
            assert all(checks), f"{name} lacks owner columns, its tenant policy or owner check"

        # Referential checks ignore row-level security, so a foreign key into a tenant table
        # must include owner_id; otherwise rows can attach to another tenant's data.
        unsafe_keys = connection.execute(
            """
            SELECT constraint_.conname FROM pg_constraint AS constraint_
            JOIN pg_namespace AS schema ON schema.oid = constraint_.connamespace
            WHERE schema.nspname = 'public' AND constraint_.contype = 'f'
              AND EXISTS (SELECT FROM pg_attribute WHERE attrelid = constraint_.confrelid
                          AND attname = 'owner_id' AND NOT attisdropped)
              AND NOT EXISTS (SELECT FROM pg_attribute AS column_
                              WHERE column_.attrelid = constraint_.conrelid
                                AND column_.attname = 'owner_id'
                                AND column_.attnum = ANY (constraint_.conkey))
            """
        ).fetchall()
        assert unsafe_keys == []

        # A SQL function with a SET clause or SECURITY DEFINER is never inlined, which
        # would hide owner_id from the planner and force a scan of every tenant's rows.
        assert connection.execute(
            """
            SELECT proconfig IS NULL, NOT prosecdef, provolatile = 's',
                   (SELECT lanname FROM pg_language WHERE oid = prolang) = 'sql'
            FROM pg_proc WHERE proname = 'mantle_can_read'
            """
        ).fetchone() == (True, True, True, True)

        assert connection.execute(
            """
            SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication,
                   pg_has_role(rolname, 'mantle_owner', 'MEMBER'),
                   pg_has_role(rolname, 'mantle_maintenance', 'MEMBER')
            FROM pg_roles WHERE rolname = 'mantle_app'
            """
        ).fetchone() == (False, False, False, False, False, False, False)


@pytest.mark.integration
def test_catalog_pins_non_tenant_policies(migrated_database: DatabaseUrls) -> None:
    app_session = "(SESSION_USER = 'mantle_app'::name)"
    personal = "(owner_kind = 'user'::owner_kind)"
    retirement_target = "(owner_id = (NULLIF(current_setting('mantle.admin_token_target'::text, true), ''::text))::uuid)"
    caller = (
        "(grantee_id = (NULLIF(current_setting('mantle.user_id'::text, true), ''::text))::uuid)"
    )
    expected = {
        ("eval_runs", "weekly_public_score"): (
            "INSERT",
            "mantle_owner",
            None,
            f"({app_session} AND (owner_kind = 'global'::owner_kind) AND "
            "(owner_id = '00000000-0000-0000-0000-000000000000'::uuid) AND (suite = 'longmemeval'::text))",
        ),
        # The invited person sees who invited them; only the claim function changes the row.
        ("chat_invitations", "chat_invitation_recipient"): (
            "SELECT",
            "mantle_app",
            "(invitee_id = (NULLIF(current_setting('mantle.user_id'::text, true), ''::text))::uuid)",
            None,
        ),
        ("chat_invitations", "chat_invitation_claim"): (
            "ALL",
            "mantle_owner",
            app_session,
            app_session,
        ),
        ("access_tokens", "token_prefix_resolution"): (
            "SELECT",
            "mantle_owner",
            f"({personal} AND {app_session})",
            None,
        ),
        ("access_tokens", "retire_account_tokens"): (
            "UPDATE",
            "mantle_owner",
            f"({app_session} AND {personal} AND {retirement_target})",
            f"({app_session} AND {personal} AND (revoked_at IS NOT NULL) AND {retirement_target})",
        ),
        ("capability_ads", "guest_capability_lookup"): (
            "SELECT",
            "mantle_owner",
            app_session,
            None,
        ),
        ("device_grants", "device_grant_claim"): ("ALL", "mantle_owner", app_session, app_session),
        ("device_grants", "device_grant_recipient"): ("SELECT", "mantle_app", caller, None),
        ("device_enrollment_tokens", "enrollment_claim_select"): (
            "SELECT",
            "mantle_owner",
            app_session,
            None,
        ),
        ("device_enrollment_tokens", "enrollment_claim_update"): (
            "UPDATE",
            "mantle_owner",
            app_session,
            app_session,
        ),
        ("device_invitations", "device_invite_claim"): (
            "ALL",
            "mantle_owner",
            app_session,
            app_session,
        ),
        ("devices", "device_identity_lookup"): ("SELECT", "mantle_owner", app_session, None),
        ("devices", "device_link_update"): ("UPDATE", "mantle_owner", app_session, app_session),
    }
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        connection.execute("SET LOCAL search_path = pg_catalog, public")
        policies = connection.execute(
            """
            SELECT tablename, policyname, cmd, array_to_string(roles, ','),
                   qual, with_check, permissive
            FROM pg_policies
            WHERE schemaname = 'public' AND NOT (
                policyname IN ('tenant', 'tenant_insert', 'tenant_update', 'tenant_delete')
                AND roles::text[] = ARRAY['mantle_app']
            )
            """
        ).fetchall()
    # These only narrow tenant DELETE. Never exempt a permissive policy from the
    # complete cross-tenant allowlist below, even if it uses the same name.
    guarded = {row[0]: row[2:] for row in policies if row[1] == "import_delete"}
    assert set(guarded) == {
        "conversations",
        "messages",
        "record_versions",
        "memory_items",
        "memory_lineage",
    }
    for command, roles, using, check, mode in guarded.values():
        assert (command, roles, check, mode) == ("DELETE", "mantle_app", None, "RESTRICTIVE")
        assert all(
            fragment in using
            for fragment in ("owner_kind", "owner_id", "import_job_id", "import_jobs", "undoing")
        )
    purge = guarded["memory_items"][2]
    assert all(
        part in purge
        for part in (
            "status",
            "'deleted'",
            "'[deleted]'",
            "updated_at",
            "statement_timestamp()",
            "30 days",
        )
    )
    policies = [row for row in policies if row[1] != "import_delete"]
    # Membership defaults may be hidden, but only custom rows may be removed.
    policies.remove(
        (
            "workspaces",
            "keep_builtins",
            "DELETE",
            "mantle_app",
            "(key ~~ 'c-%'::text)",
            None,
            "RESTRICTIVE",
        )
    )
    assert all(mode == "PERMISSIVE" for *_, mode in policies)
    assert {
        (table, name): (command, roles, using, check)
        for table, name, command, roles, using, check, _ in policies
    } == expected


@pytest.mark.integration
def test_maintenance_definer_functions_are_pinned(migrated_database: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        rows = connection.execute(
            """
            SELECT p.proname, p.prosecdef, p.proconfig,
                   has_function_privilege('mantle_app', p.oid, 'EXECUTE'),
                   has_function_privilege('public', p.oid, 'EXECUTE')
            FROM pg_proc AS p
            JOIN pg_namespace AS n ON n.oid = p.pronamespace
            JOIN pg_roles AS r ON r.oid = p.proowner
            WHERE n.nspname = 'public' AND r.rolname = 'mantle_maintenance'
            """
        ).fetchall()
    # The departure trigger is not an application RPC. No role may invoke it directly.
    rows.remove(
        ("mantle_detach_shared_memory", True, ["search_path=pg_catalog, pg_temp"], False, False)
    )
    assert {name for name, *_ in rows} == MAINTENANCE_DEFINER_FUNCTIONS
    for name, definer, config, app, public in rows:
        assert definer and app and not public, name
        assert config == ["search_path=pg_catalog, pg_temp"], name


@pytest.mark.integration
async def test_role_access_and_database_readiness(
    migrated_database: DatabaseUrls, app_database: Database
) -> None:
    for dsn in (migrated_database.owner, migrated_database.app):
        with psycopg.connect(psycopg_url(dsn)) as connection:
            assert connection.execute("SELECT id FROM public.scopes").fetchall() == []
    assert await check_database(migrated_database.app)
    assert not await check_database(migrated_database.owner)
    assert await app_database.schema_ready()
    with pytest.raises(WrongDatabaseRole, match="require the mantle_app database role"):
        await Database.open(migrated_database.admin, min_size=1, max_size=1)


@pytest.mark.integration
async def test_readiness_requires_the_expected_schema_head(
    migrated_database: DatabaseUrls, app_database: Database
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin), autocommit=True) as connection:
        (version,) = connection.execute("SELECT version_num FROM alembic_version").fetchone() or ()
        connection.execute("UPDATE alembic_version SET version_num = 'behind'")
        try:
            assert not await app_database.schema_ready()
            assert not await check_database(migrated_database.app)
        finally:
            connection.execute("UPDATE alembic_version SET version_num = %s", (version,))
    assert await app_database.schema_ready()


@pytest.mark.integration
async def test_database_enforces_writes_and_rolls_back(app_database: Database) -> None:
    repository = PostgresScopeRepository(app_database)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with repository.transaction(ALICE_CONTEXT) as connection:
            await connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES ($1, 'user', $2, 'project')",
                f"{BOB_ROOT}/other-write",
                BOB,
            )

    with pytest.raises(RuntimeError, match="rollback sample transaction"):
        async with repository.transaction(ALICE_CONTEXT) as connection:
            assert (
                await connection.execute("DELETE FROM public.scopes WHERE id = $1", GLOBAL_ROOT)
                == "DELETE 0"
            )
            assert (
                await connection.execute(
                    "UPDATE public.scopes SET title = 'updated' WHERE id = $1", BOB_ROOT
                )
                == "UPDATE 0"
            )
            await connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id) "
                "VALUES ($1, 'user', $2, 'project', $3)",
                f"{ALICE_ROOT}/rollback-target",
                ALICE,
                ALICE_ROOT,
            )
            raise RuntimeError("rollback sample transaction")

    assert f"{ALICE_ROOT}/rollback-target" not in await repository.list_ids(ALICE_CONTEXT)


@pytest.mark.integration
def test_admin_schema_is_private_to_migrations_and_read_only_backups(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.owner)) as connection:
        assert connection.execute(
            "UPDATE admin.instance_settings SET version = version + 1 RETURNING version"
        ).fetchone() == (2,)
        connection.rollback()

    with psycopg.connect(psycopg_url(migrated_database.app), autocommit=True) as connection:
        for statement in (
            "SELECT settings FROM admin.instance_settings",
            "UPDATE admin.instance_settings SET version = version + 1",
            "SELECT code_hash FROM admin.invite_codes",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(statement)

    with psycopg.connect(psycopg_url(migrated_database.backup)) as connection:
        assert connection.execute("SELECT version FROM admin.instance_settings").fetchone() == (1,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("UPDATE admin.instance_settings SET version = version + 1")


@pytest.mark.integration
async def test_group_writes_require_the_group_in_the_write_set(app_database: Database) -> None:
    scope_id = f"{TEAM_ROOT}/owned-by-team"
    team = Owner.group(TEAM)
    reader_group = Owner.group(ALICE)
    reader_group_root = f"group:{ALICE}"
    editor = TenantContext(user_id=ALICE, group_ids=(TEAM, ALICE), group_write_ids=(TEAM,))
    insert = """
        INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id)
        VALUES ($1, $2, $3, 'project', $4)
    """
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with app_database.tenant_transaction(ALICE_CONTEXT) as connection:
            await connection.execute(insert, scope_id, team.kind, team.id, TEAM_ROOT)

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with app_database.tenant_transaction(editor) as connection:
            assert (
                await connection.fetchval(
                    "SELECT id FROM public.scopes WHERE id = $1", reader_group_root
                )
                == reader_group_root
            )
            await connection.execute(
                insert,
                f"{reader_group_root}/read-only-group",
                reader_group.kind,
                reader_group.id,
                reader_group_root,
            )

    async with app_database.tenant_transaction(editor) as connection:
        await connection.execute(insert, scope_id, team.kind, team.id, TEAM_ROOT)
        assert (
            await connection.execute(
                "UPDATE public.scopes SET title = 'edited' WHERE id = $1", scope_id
            )
            == "UPDATE 1"
        )

    try:
        async with app_database.tenant_transaction(ALICE_CONTEXT) as connection:
            assert (
                await connection.fetchval("SELECT title FROM public.scopes WHERE id = $1", scope_id)
                == "edited"
            )
            assert (
                await connection.execute(
                    "UPDATE public.scopes SET title = 'read only' WHERE id = $1", scope_id
                )
                == "UPDATE 0"
            )
            assert (
                await connection.execute("DELETE FROM public.scopes WHERE id = $1", scope_id)
                == "DELETE 0"
            )
        async with app_database.tenant_transaction(BOB_CONTEXT) as connection:
            await connection.execute(
                "SELECT set_config('mantle.group_write_ids', ($1::uuid[])::text, true)", [TEAM]
            )
            assert (
                await connection.execute("DELETE FROM public.scopes WHERE id = $1", scope_id)
                == "DELETE 0"
            )
    finally:
        async with app_database.tenant_transaction(editor) as connection:
            assert (
                await connection.execute("DELETE FROM public.scopes WHERE id = $1", scope_id)
                == "DELETE 1"
            )


@pytest.mark.integration
async def test_scopes_cannot_attach_to_or_probe_other_tenants(app_database: Database) -> None:
    async def insert(scope_id: str, owner: UUID, parent: str | None) -> None:
        async with app_database.tenant_transaction(ALICE_CONTEXT) as connection:
            await connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind, parent_id) "
                "VALUES ($1, 'user', $2, 'project', $3)",
                scope_id,
                owner,
                parent,
            )
            raise AssertionError(f"Inserted {scope_id} under {parent}")

    # The foreign key includes the owner, so another tenant's parent is never found,
    # whether or not it exists.
    for parent in (BOB_ROOT, f"{BOB_ROOT}/missing"):
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await insert(f"{ALICE_ROOT}/child", ALICE, parent)
    # Ids carry their owner, so reusing another tenant's id fails the same way either way.
    for taken in (BOB_ROOT, f"user:{UUID(int=99)}"):
        with pytest.raises(asyncpg.CheckViolationError):
            await insert(taken, ALICE, None)


@pytest.mark.integration
def test_global_rows_use_the_nil_owner(migrated_database: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES (%s, 'global', %s, 'settings')",
                (f"global:{ALICE}", ALICE),
            )


@pytest.mark.integration
async def test_tenant_filter_uses_the_owner_index(
    migrated_database: DatabaseUrls, app_database: Database
) -> None:
    rows = [(f"user:{UUID(int=index + 1000)}", UUID(int=index + 1000)) for index in range(20_000)]
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO public.scopes (id, owner_kind, owner_id, kind) "
                "VALUES (%s, 'user', %s, 'user')",
                rows,
            )
        connection.execute("ANALYZE public.scopes")
    try:
        async with app_database.tenant_transaction(ALICE_CONTEXT) as connection:
            plan = "\n".join(
                row[0] for row in await connection.fetch("EXPLAIN SELECT id FROM public.scopes")
            )
            assert "scopes_owner_parent_idx" in plan, plan
            assert "Seq Scan" not in plan, plan
            assert (
                sorted(row["id"] for row in await connection.fetch("SELECT id FROM public.scopes"))
                == ALICE_VIEW
            )
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
            connection.execute(
                "DELETE FROM public.scopes WHERE kind = 'user' AND id <> ALL (%s)",
                ([scope.id for scope in SEED_SCOPES],),
            )


@pytest.mark.integration
def test_maintenance_and_backup_roles_reach_every_tenant(migrated_database: DatabaseUrls) -> None:
    seeded = len(SEED_SCOPES)
    with psycopg.connect(psycopg_url(migrated_database.owner)) as connection:
        assert connection.execute("UPDATE public.scopes SET title = title").rowcount == 0
        connection.execute("SET LOCAL ROLE mantle_maintenance")
        assert connection.execute("UPDATE public.scopes SET title = title").rowcount == seeded
        connection.rollback()

    with psycopg.connect(psycopg_url(migrated_database.owner)) as connection:
        connection.execute("SET row_security = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT count(*) FROM public.scopes")

    with psycopg.connect(psycopg_url(migrated_database.backup)) as connection:
        connection.execute("SET row_security = off")
        assert connection.execute("SELECT count(*) FROM public.scopes").fetchone() == (seeded,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("DELETE FROM public.scopes")

    with psycopg.connect(psycopg_url(migrated_database.app)) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SET ROLE mantle_maintenance")


@pytest.mark.integration
async def test_pooled_connections_do_not_keep_tenant_settings(app_database: Database) -> None:
    async with app_database.tenant_transaction(ALICE_CONTEXT) as connection:
        assert len(await connection.fetch("SELECT id FROM public.scopes")) == len(ALICE_VIEW)
    # The pool has one or two connections, so this reuses the connection above.
    for _ in range(3):
        async with app_database._pool.acquire() as connection:
            assert await connection.fetch("SELECT id FROM public.scopes") == []


@pytest.mark.integration
def test_tenant_settings_expire_at_the_transaction_boundary(
    migrated_database: DatabaseUrls,
) -> None:
    with psycopg.connect(psycopg_url(migrated_database.app), autocommit=True) as connection:
        with connection.transaction():
            connection.execute("SELECT set_config('mantle.user_id', %s, true)", (str(ALICE),))
            connection.execute("SELECT set_config('mantle.group_ids', %s, true)", (f"{{{TEAM}}}",))
            assert len(connection.execute("SELECT id FROM public.scopes").fetchall()) == 3
        assert connection.execute("SELECT id FROM public.scopes").fetchall() == []
