"""Add the record schema catalog, typed records, version history and links."""

import json

from alembic import op
from sqlalchemy import text

from mantle.core.ids import UUID7Source
from migrations.rls import allow_group_writes, enable_tenant_rls, maintenance, protect_owner

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


_BUILTIN_SCHEMAS = {
    "project": {
        "additionalProperties": False,
        "properties": {
            "title": {"maxLength": 200, "minLength": 1, "title": "Title", "type": "string"},
            "status": {"enum": ["active", "archived"], "title": "Status", "type": "string"},
        },
        "required": ["title", "status"],
        "title": "Project",
        "type": "object",
    },
    "note": {
        "$defs": {"Tag": {"maxLength": 64, "minLength": 1, "type": "string"}},
        "additionalProperties": False,
        "properties": {
            "text": {"maxLength": 20000, "minLength": 1, "title": "Text", "type": "string"},
            "tags": {
                "items": {"$ref": "#/$defs/Tag"},
                "maxItems": 32,
                "title": "Tags",
                "type": "array",
            },
        },
        "required": ["text"],
        "title": "Note",
        "type": "object",
    },
    "todo": {
        "$defs": {"Tag": {"maxLength": 64, "minLength": 1, "type": "string"}},
        "additionalProperties": False,
        "properties": {
            "text": {"maxLength": 2000, "minLength": 1, "title": "Text", "type": "string"},
            "done": {"default": False, "title": "Done", "type": "boolean"},
            "due": {
                "anyOf": [{"format": "date-time", "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Due",
            },
            "tags": {
                "items": {"$ref": "#/$defs/Tag"},
                "maxItems": 32,
                "title": "Tags",
                "type": "array",
            },
        },
        "required": ["text"],
        "title": "Todo",
        "type": "object",
    },
    "bookmark": {
        "$defs": {"Tag": {"maxLength": 64, "minLength": 1, "type": "string"}},
        "additionalProperties": False,
        "properties": {
            "url": {
                "maxLength": 2048,
                "minLength": 1,
                "pattern": "^https?://",
                "title": "Url",
                "type": "string",
            },
            "title": {
                "anyOf": [{"maxLength": 200, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Title",
            },
            "note": {
                "anyOf": [{"maxLength": 5000, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Note",
            },
            "tags": {
                "items": {"$ref": "#/$defs/Tag"},
                "maxItems": 32,
                "title": "Tags",
                "type": "array",
            },
        },
        "required": ["url"],
        "title": "Bookmark",
        "type": "object",
    },
    "decision": {
        "$defs": {"Tag": {"maxLength": 64, "minLength": 1, "type": "string"}},
        "additionalProperties": False,
        "properties": {
            "text": {"maxLength": 5000, "minLength": 1, "title": "Text", "type": "string"},
            "rationale": {
                "anyOf": [{"maxLength": 20000, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Rationale",
            },
            "tags": {
                "items": {"$ref": "#/$defs/Tag"},
                "maxItems": 32,
                "title": "Tags",
                "type": "array",
            },
        },
        "required": ["text"],
        "title": "Decision",
        "type": "object",
    },
    "item": {
        "additionalProperties": True,
        "description": "A free-form record for bots and tools; any JSON object with an optional "
        "title.",
        "properties": {
            "title": {
                "anyOf": [{"maxLength": 200, "type": "string"}, {"type": "null"}],
                "default": None,
                "title": "Title",
            }
        },
        "title": "Item",
        "type": "object",
    },
}
_SUMMARY_TEMPLATES = {
    "project": "{title}",
    "note": "{text}",
    "todo": "{text}",
    "decision": "{text}",
}


def _schema_catalog() -> None:
    op.execute("""
        CREATE TABLE admin.record_schemas (
          type text NOT NULL CHECK (type ~ '^[a-z][a-z0-9_.]{0,63}$'),
          version integer NOT NULL CHECK (version > 0),
          json_schema jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(json_schema) = 'object'),
          summary_template text,
          plugin text,
          scope_kinds text[] NOT NULL CHECK (pg_catalog.cardinality(scope_kinds) > 0),
          PRIMARY KEY (type, version)
        )
    """)
    # Keep the original model schemas in this migration so later changes cannot alter the upgrade.
    connection = op.get_bind()
    for kind, schema in _BUILTIN_SCHEMAS.items():
        connection.execute(
            text("""
                INSERT INTO admin.record_schemas
                    (type, version, json_schema, summary_template, scope_kinds)
                VALUES (:kind, 1, CAST(:schema AS jsonb), :template, :scope_kinds)
            """),
            {
                "kind": kind,
                "schema": json.dumps(schema),
                "template": _SUMMARY_TEMPLATES.get(kind),
                "scope_kinds": (
                    ["project"]
                    if kind == "project"
                    else [
                        "user",
                        "group",
                        "global",
                        "domain",
                        "project",
                        "task",
                        "agent",
                        "device",
                        "session",
                    ]
                ),
            },
        )
    op.execute("""
        CREATE FUNCTION admin.record_schema(p_type text, p_version integer)
        RETURNS SETOF admin.record_schemas
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT * FROM admin.record_schemas WHERE type = p_type AND version = p_version
        $$
    """)
    op.execute("""
        CREATE FUNCTION admin.list_record_schemas() RETURNS SETOF admin.record_schemas
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$ SELECT * FROM admin.record_schemas $$
    """)
    for signature in ("record_schema(text, integer)", "list_record_schemas()"):
        op.execute(f"REVOKE ALL ON FUNCTION admin.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION admin.{signature} TO mantle_app")


def _backfill_projects() -> None:
    ids = UUID7Source()
    connection = op.get_bind()
    with maintenance():
        rows = (
            connection.execute(
                text("""
            SELECT id, owner_kind, owner_id, created_at, updated_at, status,
                   COALESCE(NULLIF(title, ''), split_part(id, ':', -1)) AS title
            FROM public.scopes WHERE kind = 'project' AND parent_id IS NOT NULL
        """)
            )
            .mappings()
            .all()
        )
        for row in rows:
            connection.execute(
                text("""
                    WITH project AS (
                        INSERT INTO public.records (
                            id, owner_kind, owner_id, scope_id, type, schema_version, title, body,
                            trust, provenance, created_by, updated_by, created_at, updated_at
                        ) VALUES (
                            :record_id, :owner_kind, :owner_id, :id, 'project', 1, :title,
                            jsonb_build_object('title', CAST(:title AS text), 'status', CAST(:status AS text)),
                            'internal', '{"kind":"import"}', '{"kind":"system"}', '{"kind":"system"}',
                            :created_at, :updated_at
                        ) RETURNING *
                    )
                    INSERT INTO public.record_versions
                        (owner_kind, owner_id, record_id, version, title, body, actor, created_at)
                    SELECT owner_kind, owner_id, id, version, title, body, created_by, created_at FROM project
                """),
                {**row, "record_id": ids()},
            )


def upgrade() -> None:
    _schema_catalog()
    op.execute(
        """
        CREATE TABLE public.records (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          scope_id text COLLATE "C" NOT NULL,
          type text NOT NULL CHECK (type ~ '^[a-z][a-z0-9_.]{0,63}$'),
          schema_version integer NOT NULL CHECK (schema_version >= 1),
          title text NOT NULL CHECK (pg_catalog.char_length(title) <= 200),
          body jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(body) = 'object'),
          trust public.trust_level NOT NULL DEFAULT 'internal',
          provenance jsonb NOT NULL DEFAULT '{}'
            CHECK (pg_catalog.jsonb_typeof(provenance) = 'object'),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_by jsonb NOT NULL,
          updated_by jsonb NOT NULL,
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT records_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT records_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id) ON DELETE CASCADE,
          CONSTRAINT records_schema_fkey FOREIGN KEY (type, schema_version)
            REFERENCES admin.record_schemas (type, version)
        )
        """
    )
    op.execute(
        "CREATE INDEX records_owner_scope_idx "
        "ON public.records (owner_id, scope_id, updated_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX records_owner_type_idx "
        "ON public.records (owner_id, type, updated_at DESC, id DESC)"
    )
    op.execute("""
        CREATE UNIQUE INDEX records_project_scope_key
          ON public.records (owner_id, scope_id) WHERE type = 'project'
    """)
    enable_tenant_rls("records")
    allow_group_writes("records")
    protect_owner("records")
    op.execute(
        """
        CREATE TABLE public.record_versions (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          record_id uuid NOT NULL,
          version integer NOT NULL,
          title text NOT NULL,
          body jsonb NOT NULL,
          actor jsonb NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, record_id, version),
          CONSTRAINT record_versions_record_fkey FOREIGN KEY (record_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    enable_tenant_rls("record_versions")
    allow_group_writes("record_versions")
    protect_owner("record_versions")
    op.execute(
        """
        CREATE TABLE public.record_links (
          owner_kind public.owner_kind NOT NULL,
          owner_id uuid NOT NULL,
          src_id uuid NOT NULL,
          rel text NOT NULL CHECK (rel ~ '^[a-z][a-z0-9_]{0,31}$'),
          dst_id uuid NOT NULL,
          created_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, src_id, rel, dst_id),
          CONSTRAINT record_links_not_self_check CHECK (src_id <> dst_id),
          CONSTRAINT record_links_src_fkey FOREIGN KEY (src_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE,
          CONSTRAINT record_links_dst_fkey FOREIGN KEY (dst_id, owner_kind, owner_id)
            REFERENCES public.records (id, owner_kind, owner_id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX record_links_owner_dst_idx ON public.record_links (owner_id, dst_id)")
    enable_tenant_rls("record_links")
    allow_group_writes("record_links")
    protect_owner("record_links")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.records TO mantle_app")
    op.execute("""
        GRANT UPDATE (title, body, schema_version, version, trust, provenance, updated_by, updated_at)
            ON public.records TO mantle_app
    """)
    op.execute("GRANT SELECT, INSERT ON public.record_versions TO mantle_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.record_links TO mantle_app")
    _backfill_projects()


def downgrade() -> None:
    op.execute("DROP TABLE public.record_links")
    op.execute("DROP TABLE public.record_versions")
    op.execute("DROP TABLE public.records")
    op.execute("DROP FUNCTION admin.list_record_schemas()")
    op.execute("DROP FUNCTION admin.record_schema(text, integer)")
    op.execute("DROP TABLE admin.record_schemas")
