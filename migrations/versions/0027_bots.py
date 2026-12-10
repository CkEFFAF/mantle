"""Add role templates (instance-wide, read through functions) and personal bots.

Eight first templates are seeded. A bot keeps its private scope ``…/agent:<slug>``; the bot
store creates that scope in the same transaction as the bot.
"""

import json

import sqlalchemy as sa
from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

_FUNCTIONS = ("role_template(text, integer)", "list_role_templates()")
_ASK_FOR_RISKY = {"preset": "ask_for_risky", "rules": []}
_TEMPLATES = (
    (
        "research",
        "Research",
        "Find, read and summarise sources. Cite what you use and say what is uncertain.",
        ["notes", "sources", "tasks"],
        ["memory.recall", "records.search", "web.fetch"],
        ["source", "note"],
    ),
    (
        "coding",
        "Coding",
        "Work on code in the user's repositories. Propose changes and explain trade-offs.",
        ["tasks", "devices", "files"],
        ["memory.recall", "records.search", "files.read", "shell.exec"],
        ["decision"],
    ),
    (
        "lab",
        "Lab",
        "Plan and track experiments: configurations, runs, results and what to try next.",
        ["experiments", "tasks", "devices"],
        ["memory.recall", "records.search", "jobs.submit"],
        ["experiment", "result"],
    ),
    (
        "writing",
        "Writing",
        "Draft and revise documents in the user's voice. Keep outlines and decisions.",
        ["drafts", "notes"],
        ["memory.recall", "records.search", "records.write"],
        ["draft"],
    ),
    (
        "schedule",
        "Schedule",
        "Keep track of plans, deadlines and reminders. Ask before committing time.",
        ["calendar", "tasks"],
        ["memory.recall", "records.search", "records.write"],
        ["event", "todo"],
    ),
    (
        "library",
        "Library",
        "Organise papers, bookmarks and files so they are easy to find again.",
        ["library", "bookmarks"],
        ["memory.recall", "records.search", "records.write", "library.read"],
        ["bookmark", "item"],
    ),
    (
        "ops",
        "Operations",
        "Watch devices and services, explain problems and suggest safe fixes.",
        ["devices", "alerts", "tasks"],
        ["memory.recall", "records.search", "devices.read", "shell.exec"],
        ["incident"],
    ),
    (
        "general",
        "General",
        "Help with everyday questions and small tasks across the user's notes and records.",
        ["notes", "tasks"],
        ["memory.recall", "records.search", "records.write"],
        ["note", "todo"],
    ),
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE admin.role_templates (
          id text NOT NULL CHECK (id ~ '^[a-z][a-z0-9-]{0,31}$'),
          version integer NOT NULL CHECK (version >= 1),
          name text NOT NULL CHECK (pg_catalog.char_length(name) BETWEEN 1 AND 80),
          instructions text NOT NULL CHECK (pg_catalog.char_length(instructions) <= 20000),
          sidebar jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(sidebar) = 'array'),
          tools text[] NOT NULL DEFAULT '{}',
          publishes text[] NOT NULL DEFAULT '{}',
          default_permission_mode jsonb NOT NULL
            CHECK (pg_catalog.jsonb_typeof(default_permission_mode) = 'object'),
          default_capabilities text[] NOT NULL DEFAULT '{}',
          model_profiles jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(model_profiles) = 'object'),
          PRIMARY KEY (id, version)
        )
        """
    )
    op.execute("REVOKE ALL ON admin.role_templates FROM PUBLIC, mantle_app")
    op.execute("GRANT SELECT ON admin.role_templates TO mantle_backup")
    insert = sa.text(
        """
        INSERT INTO admin.role_templates
          (id, version, name, instructions, sidebar, tools, publishes, default_permission_mode)
        VALUES (:id, 1, :name, :instructions, CAST(:sidebar AS jsonb), :tools, :publishes,
          CAST(:mode AS jsonb))
        """
    )
    bind = op.get_bind()
    for template_id, name, instructions, sidebar, tools, publishes in _TEMPLATES:
        bind.execute(
            insert,
            {
                "id": template_id,
                "name": name,
                "instructions": instructions,
                "sidebar": json.dumps(sidebar),
                "tools": tools,
                "publishes": publishes,
                "mode": json.dumps(_ASK_FOR_RISKY),
            },
        )
    columns = """id, version, name, instructions, sidebar, tools, publishes,
          default_permission_mode, default_capabilities, model_profiles"""
    returns = """TABLE (id text, version integer, name text, instructions text, sidebar jsonb,
          tools text[], publishes text[], default_permission_mode jsonb,
          default_capabilities text[], model_profiles jsonb)"""
    op.execute(
        f"""
        CREATE FUNCTION admin.role_template(p_id text, p_version integer)
        RETURNS {returns}
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT {columns} FROM admin.role_templates AS t
          WHERE t.id = p_id AND t.version = p_version
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION admin.list_role_templates()
        RETURNS {returns}
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT DISTINCT ON (t.id) {columns} FROM admin.role_templates AS t
          ORDER BY t.id, t.version DESC
        $$
        """
    )
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")

    op.execute(
        """
        CREATE TABLE public.bots (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          slug text NOT NULL CHECK (slug ~ '^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$'),
          name text NOT NULL CHECK (pg_catalog.char_length(name) BETWEEN 1 AND 80),
          avatar_color text NOT NULL CHECK (avatar_color ~ '^#[0-9a-f]{6}$'),
          role text NOT NULL CHECK (role ~ '^[a-z][a-z0-9-]{0,31}@[1-9][0-9]{0,5}$'),
          instructions text NOT NULL DEFAULT ''
            CHECK (pg_catalog.char_length(instructions) <= 20000),
          scope_id text COLLATE "C" NOT NULL,
          projects text[] NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.cardinality(projects) <= 50),
          publishes text[] NOT NULL DEFAULT '{}',
          home_device uuid,
          allowed_devices uuid[] NOT NULL DEFAULT '{}',
          sidebar jsonb NOT NULL DEFAULT '[]' CHECK (pg_catalog.jsonb_typeof(sidebar) = 'array'),
          permission_mode jsonb NOT NULL
            CHECK (pg_catalog.jsonb_typeof(permission_mode) = 'object'),
          notify jsonb NOT NULL DEFAULT '{}' CHECK (pg_catalog.jsonb_typeof(notify) = 'object'),
          model_profiles jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(model_profiles) = 'object'
                   AND pg_catalog.octet_length(model_profiles::text) <= 32768),
          tools text[] NOT NULL DEFAULT '{}',
          max_concurrent_runs integer NOT NULL DEFAULT 3 CHECK (max_concurrent_runs BETWEEN 1 AND 10),
          night_policy text NOT NULL DEFAULT 'normal'
            CHECK (night_policy IN ('quiet', 'normal', 'urgent_only')),
          runtime jsonb NOT NULL DEFAULT '{"kind": "native"}'
            CHECK (pg_catalog.jsonb_typeof(runtime) = 'object'),
          status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'degraded')),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT bots_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT bots_slug_key UNIQUE (owner_id, slug),
          CONSTRAINT bots_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id)
        )
        """
    )
    enable_tenant_rls("bots")
    protect_owner("bots")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.bots TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.bots")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION admin.{signature}")
    op.execute("DROP TABLE admin.role_templates")
