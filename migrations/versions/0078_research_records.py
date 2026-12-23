"""Experiment-record templates and config inheritance (m32 §4.16)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.research_records (
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          scope_id text NOT NULL CHECK (char_length(scope_id) <= 1024),
          subject text NOT NULL CHECK (subject IN ('project','idea','variant')),
          subject_key text NOT NULL CHECK (char_length(subject_key) <= 40),
          spec jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(spec) = 'object' AND octet_length(spec::text) <= 16384),
          inherit_config boolean NOT NULL DEFAULT false,
          notes jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(notes) = 'object' AND octet_length(notes::text) <= 16384),
          version integer NOT NULL DEFAULT 1,
          updated_at timestamptz NOT NULL,
          PRIMARY KEY (owner_id, owner_kind, scope_id, subject, subject_key),
          CHECK ((subject = 'project') = (subject_key = 'project'))
        );
    """)
    enable_tenant_rls("research_records")
    protect_owner("research_records")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.research_records TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.research_records")
