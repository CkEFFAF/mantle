"""Add tasks, runs and steering messages (m22 §2)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

_TASK_STATUS = "('queued', 'running', 'waiting', 'paused', 'done', 'failed', 'cancelled')"
_RUN_STATUS = "('running', 'waiting', 'paused', 'done', 'failed', 'cancelled', 'lost')"
_WAITING = "('user', 'approval', 'device', 'quota', 'schedule', 'dependency')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE public.tasks (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          bot_id uuid NOT NULL,
          scope_id text COLLATE "C",
          conversation_id uuid,
          title text NOT NULL CHECK (pg_catalog.char_length(title) BETWEEN 1 AND 200),
          description text NOT NULL DEFAULT ''
            CHECK (pg_catalog.char_length(description) <= 20000),
          status text NOT NULL DEFAULT 'queued' CHECK (status IN {_TASK_STATUS}),
          waiting_on text CHECK (waiting_on IN {_WAITING}),
          waiting_reason text CHECK (pg_catalog.char_length(waiting_reason) <= 500),
          progress jsonb NOT NULL DEFAULT '{{}}'
            CHECK (pg_catalog.jsonb_typeof(progress) = 'object'
                   AND pg_catalog.octet_length(progress::text) <= 4096),
          priority integer NOT NULL DEFAULT 0 CHECK (priority BETWEEN -100 AND 100),
          parent_id uuid,
          trigger_id uuid,
          workflow_run_id uuid,
          created_by jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(created_by) = 'object'),
          version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_at timestamptz NOT NULL,
          updated_at timestamptz NOT NULL,
          CONSTRAINT tasks_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT tasks_bot_fkey FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id),
          CONSTRAINT tasks_scope_fkey FOREIGN KEY (scope_id, owner_kind, owner_id)
            REFERENCES public.scopes (id, owner_kind, owner_id),
          CONSTRAINT tasks_parent_fkey FOREIGN KEY (parent_id, owner_kind, owner_id)
            REFERENCES public.tasks (id, owner_kind, owner_id),
          CONSTRAINT tasks_waiting_check
            CHECK ((status = 'waiting') = (waiting_on IS NOT NULL)
                   AND (waiting_on IS NULL OR waiting_reason IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX tasks_owner_bot_status_idx ON public.tasks (owner_id, bot_id, status)")
    op.execute(
        "CREATE INDEX tasks_owner_queue_idx ON public.tasks (owner_id, bot_id, priority DESC, "
        "created_at) WHERE status = 'queued'"
    )
    op.execute("CREATE INDEX tasks_owner_updated_idx ON public.tasks (owner_id, updated_at, id)")
    enable_tenant_rls("tasks")
    protect_owner("tasks")

    op.execute(
        f"""
        CREATE TABLE public.runs (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          task_id uuid NOT NULL,
          bot_id uuid NOT NULL,
          attempt integer NOT NULL CHECK (attempt >= 1),
          status text NOT NULL CHECK (status IN {_RUN_STATUS}),
          device_id uuid,
          lease_epoch integer NOT NULL DEFAULT 0 CHECK (lease_epoch >= 0),
          lease_expires_at timestamptz,
          checkpoint jsonb NOT NULL DEFAULT '{{}}'
            CHECK (pg_catalog.jsonb_typeof(checkpoint) = 'object'),
          model_bindings jsonb NOT NULL DEFAULT '[]'
            CHECK (pg_catalog.jsonb_typeof(model_bindings) = 'array'),
          tainted_by jsonb NOT NULL DEFAULT '[]'
            CHECK (pg_catalog.jsonb_typeof(tainted_by) = 'array'),
          wake jsonb,
          summary text CHECK (pg_catalog.char_length(summary) <= 4000),
          error_code text CHECK (error_code ~ '^[a-z][a-z0-9_]{{0,63}}$'),
          started_at timestamptz NOT NULL,
          ended_at timestamptz,
          CONSTRAINT runs_owner_key UNIQUE (id, owner_kind, owner_id),
          CONSTRAINT runs_attempt_key UNIQUE (owner_id, task_id, attempt),
          CONSTRAINT runs_task_fkey FOREIGN KEY (task_id, owner_kind, owner_id)
            REFERENCES public.tasks (id, owner_kind, owner_id),
          CONSTRAINT runs_bot_fkey FOREIGN KEY (bot_id, owner_kind, owner_id)
            REFERENCES public.bots (id, owner_kind, owner_id),
          CONSTRAINT runs_ended_check
            CHECK ((ended_at IS NULL) = (status IN ('running', 'waiting')))
        )
        """
    )
    op.execute(
        "CREATE INDEX runs_owner_status_idx ON public.runs (owner_id, status, lease_expires_at)"
    )
    op.execute("CREATE INDEX runs_owner_bot_status_idx ON public.runs (owner_id, bot_id, status)")
    op.execute(
        "CREATE UNIQUE INDEX runs_one_active_idx ON public.runs (owner_id, task_id) "
        "WHERE status IN ('running', 'waiting')"
    )
    enable_tenant_rls("runs")
    protect_owner("runs")

    op.execute(
        """
        CREATE TABLE public.steering_messages (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          run_id uuid NOT NULL,
          message_id uuid,
          kind text NOT NULL CHECK (kind IN ('steer', 'interrupt')),
          created_at timestamptz NOT NULL,
          delivered_at timestamptz,
          CONSTRAINT steering_run_fkey FOREIGN KEY (run_id, owner_kind, owner_id)
            REFERENCES public.runs (id, owner_kind, owner_id),
          CONSTRAINT steering_message_check CHECK ((kind = 'steer') = (message_id IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX steering_owner_run_idx ON public.steering_messages "
        "(owner_id, run_id, created_at) WHERE delivered_at IS NULL"
    )
    enable_tenant_rls("steering_messages")
    protect_owner("steering_messages")

    op.execute("GRANT SELECT, INSERT, UPDATE ON public.tasks TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.runs TO mantle_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.steering_messages TO mantle_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.steering_messages")
    op.execute("DROP TABLE public.runs")
    op.execute("DROP TABLE public.tasks")
