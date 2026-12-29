"""What one person can take away, table by table (m16 §5)."""

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol
from uuid import UUID

from mantle.core.tenancy import TenantContext

EXPORTED: Mapping[str, str] = MappingProxyType(
    {
        "conversations": (
            "conversations messages summaries threads pins pin_revisions refs steering_messages"
        ),
        "memory": (
            "memory_items memory_lineage memory_policies memory_proposals memory_questions "
            "memory_nights memory_access_log memory_access_requests memory_read_grants "
            "memory_space_rules protected_memory_items episodes scopes"
        ),
        "library": (
            "library_items file_versions documents comments library_storage library_hosts blob_copies"
        ),
        "bots": (
            "bots bot_connectors bot_duties bot_reminders bot_reminder_refs bot_skills skills "
            "skill_files tasks handoff_documents review_councils review_seats review_lenses runs approvals action_log agent_installs agent_sessions "
            "triggers trigger_fires workflows workflow_runs workflow_steps templates "
            "template_instances eval_cases eval_runs"
        ),
        "research": (
            "research_records research_scoring research_automation research_automation_work research_events research_results research_findings research_claims "
            "research_ideas research_links research_citations research_cited_files research_docs research_reports research_weeklies research_runs "
            "research_queues research_queue_items research_baselines research_boards "
            "research_bot_reads research_candidates research_code_cards research_repos "
            "research_error_classes research_snapshots research_stale_snapshots "
            "research_stop_requests research_stop_rules research_test_evals research_variants "
            "research_auto_rules research_auto_firings experiments experiment_metrics "
            "papers paper_blocks paper_annotations paper_comment_replies paper_translations "
            "paper_reading_state"
        ),
        "learning": (
            "learn_spaces learn_memberships learn_settings learn_sources learn_nodes learn_links "
            "learn_books learn_chapters learn_sections learn_section_revisions learn_edits "
            "learn_additions learn_annotations learn_notes learn_lessons learn_visuals "
            "learn_sessions learn_questions learn_attempts learn_reviews learn_evidence "
            "learn_feynman learn_interviews learn_exam_plans learn_research_origins learn_sites"
        ),
        "daily": (
            "daily_collections daily_fields daily_rows daily_row_versions daily_events daily_todos "
            "daily_goals daily_goal_checkins daily_key_results daily_milestones daily_day_marks "
            "daily_captures daily_route_rules daily_calendar_feeds records record_versions "
            "record_links"
        ),
        "devices": (
            "devices device_notes background_commands run_limits capability_ads device_folder_grants device_grants device_links "
            "device_gpu_status device_handoffs transfers"
        ),
        "settings": (
            "workspaces workspace_bots layouts connectors connector_workspaces "
            "connector_tool_changes notification_channels notification_settings notifications "
            "provider_accounts model_enablement hosted_model_preferences routing_profiles "
            "usage_limits usage_records import_jobs import_memory_sources events"
        ),
    }
)
"""Folder in the archive and the space-separated tables written to it."""

NOT_EXPORTED: Mapping[str, str] = MappingProxyType(
    {
        "access_tokens token_grants paper_settings device_enrollment_tokens device_invitations chat_invitations": (
            "sign-in and invitation secrets"
        ),
        "groups group_members": "belongs to the group, not to one person",
        "blobs": "the files themselves are in the archive",
        "document_updates episode_embeddings memory_embeddings memory_search_terms "
        "office_previews paper_media usage_hourly": "derived from exported data",
        "context_traces device_outbox_receipts hosted_model_reservations idempotency_keys "
        "memory_proposal_sources office_handles office_locks quota_windows research_counters "
        "sync_epochs transfer_chunks upload_sessions": "short-lived bookkeeping",
    }
)
"""Tables left out on purpose, and why. Every tenant table must appear in one of the two."""


@dataclass(frozen=True, slots=True)
class ExportedFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class ExportSize:
    files: int
    bytes: int


class AccountExportStore(Protocol):
    async def size(self, ctx: TenantContext) -> ExportSize: ...

    async def files(self, ctx: TenantContext) -> list[ExportedFile]:
        """The current version of every file that is not in the trash, with its folders."""

    def rows(self, ctx: TenantContext, table: str) -> AsyncIterator[list[str]]:
        """Pages of JSON objects, one per row the caller owns."""


type Names = Mapping[UUID, tuple[UUID | None, str]]


def folder_path(names: Names, parent: UUID | None) -> str:
    """Join folder names up to the root. Names are made safe for any file system."""
    parts: list[str] = []
    while parent is not None and parent in names and len(parts) < 64:
        parent, name = names[parent]
        parts.append(safe_name(name))
    return "/".join(reversed(parts))


def safe_name(name: str) -> str:
    clean = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in name).strip(" .")
    return clean or "_"
