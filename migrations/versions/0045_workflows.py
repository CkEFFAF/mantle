"""Durable version-pinned workflows, step receipts and approval boundaries."""

from alembic import op

from migrations.rls import enable_tenant_rls, maintenance, protect_owner

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
      CREATE TABLE public.workflows(
        owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'), owner_id uuid NOT NULL,
        id uuid PRIMARY KEY, name text NOT NULL CHECK(length(name) BETWEEN 1 AND 120),
        version integer NOT NULL CHECK(version>0), graph jsonb NOT NULL CHECK(graph ?& ARRAY['kid','sealed']),
        source text NOT NULL CHECK(source IN ('user','template','import')), enabled boolean NOT NULL,
        created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, deleted_at timestamptz,
        UNIQUE(id,owner_kind,owner_id), CHECK(deleted_at IS NULL OR NOT enabled)
      )
    """)
    op.execute(
        "CREATE INDEX workflows_owner_idx ON public.workflows(owner_id,id) WHERE deleted_at IS NULL"
    )
    op.execute("""
      CREATE TABLE public.workflow_runs(
        owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'), owner_id uuid NOT NULL,
        id uuid PRIMARY KEY, workflow_id uuid NOT NULL, workflow_version integer NOT NULL,
        graph jsonb NOT NULL CHECK(graph ?& ARRAY['kid','sealed']),
        inputs jsonb NOT NULL CHECK(inputs ?& ARRAY['kid','sealed']),
        variables jsonb NOT NULL CHECK(variables ?& ARRAY['kid','sealed']),
        status text NOT NULL CHECK(status IN ('running','waiting','done','failed','cancelled')),
        revision bigint NOT NULL CHECK(revision>0), active_nodes text[] NOT NULL,
        stop jsonb NOT NULL, started_at timestamptz NOT NULL, ended_at timestamptz,
        wake_at timestamptz, max_tokens bigint CHECK(max_tokens>0),
        spent_tokens bigint NOT NULL DEFAULT 0 CHECK(spent_tokens>=0),
        budget_blocked boolean NOT NULL DEFAULT false,
        UNIQUE(id,owner_kind,owner_id),
        CHECK ((status IN ('running','waiting'))=(ended_at IS NULL)),
        FOREIGN KEY(workflow_id,owner_kind,owner_id) REFERENCES public.workflows(id,owner_kind,owner_id)
      )
    """)
    op.execute(
        "CREATE INDEX workflow_runs_owner_idx ON public.workflow_runs(owner_id,workflow_id,started_at DESC,id)"
    )
    op.execute("""
      ALTER TABLE public.tasks ADD CONSTRAINT tasks_workflow_fk FOREIGN KEY(workflow_run_id,owner_kind,owner_id)
        REFERENCES public.workflow_runs(id,owner_kind,owner_id)
    """)
    op.execute(
        "CREATE INDEX tasks_owner_workflow_idx ON public.tasks(owner_id,workflow_run_id) WHERE workflow_run_id IS NOT NULL"
    )
    op.execute("""
      ALTER TABLE public.approvals
        ADD COLUMN workflow_run_id uuid,
        ADD CONSTRAINT approvals_workflow_fk FOREIGN KEY(workflow_run_id,owner_kind,owner_id)
          REFERENCES public.workflow_runs(id,owner_kind,owner_id),
        DROP CONSTRAINT approvals_policy_shape,
        ADD CONSTRAINT approvals_policy_shape CHECK (
           (workflow_run_id IS NULL AND op<>'workflow.approve' AND (action IS NULL OR
              (task_id IS NOT NULL AND run_id IS NOT NULL AND summary IS NOT NULL
               AND expires_at IS NOT NULL AND expires_at>created_at)))
           OR (workflow_run_id IS NOT NULL AND op='workflow.approve' AND op_class='permission'
               AND task_id IS NULL AND run_id IS NULL AND device_id IS NULL AND invocation IS NULL
               AND NOT remember AND action IS NOT NULL AND summary IS NOT NULL
               AND expires_at IS NOT NULL AND expires_at>created_at))
    """)
    op.execute("""
      CREATE TABLE public.workflow_steps(
        owner_kind public.owner_kind NOT NULL CHECK(owner_kind='user'), owner_id uuid NOT NULL,
        id uuid NOT NULL, workflow_run_id uuid NOT NULL, node_id text NOT NULL,
        attempt integer NOT NULL CHECK(attempt>0), ordinal integer NOT NULL CHECK(ordinal>0),
        kind text NOT NULL, status text NOT NULL CHECK(status IN ('waiting','done','failed','cancelled')),
        input jsonb NOT NULL CHECK(input ?& ARRAY['kid','sealed']),
        output jsonb NOT NULL CHECK(output ?& ARRAY['kid','sealed']),
        task_id uuid, approval_id uuid, wake_at timestamptz, started_at timestamptz NOT NULL, ended_at timestamptz,
        PRIMARY KEY(owner_id,workflow_run_id,node_id,attempt),
        UNIQUE(owner_id,id), UNIQUE(owner_id,workflow_run_id,ordinal), UNIQUE(owner_id,task_id),
        CHECK ((status='waiting')=(ended_at IS NULL)),
        FOREIGN KEY(workflow_run_id,owner_kind,owner_id) REFERENCES public.workflow_runs(id,owner_kind,owner_id)
          ON DELETE CASCADE,
        FOREIGN KEY(task_id,owner_kind,owner_id) REFERENCES public.tasks(id,owner_kind,owner_id)
          ON DELETE SET NULL (task_id),
        FOREIGN KEY(approval_id,owner_kind,owner_id) REFERENCES public.approvals(id,owner_kind,owner_id)
          ON DELETE SET NULL (approval_id)
      )
    """)
    for table in ("workflows", "workflow_runs", "workflow_steps"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute(
        "GRANT SELECT,INSERT ON public.workflows,public.workflow_runs,public.workflow_steps TO mantle_app"
    )
    op.execute(
        "GRANT UPDATE(name,version,graph,enabled,updated_at,deleted_at) ON public.workflows TO mantle_app"
    )
    op.execute(
        "GRANT UPDATE(status,revision,variables,active_nodes,stop,ended_at,wake_at,spent_tokens,budget_blocked) ON public.workflow_runs TO mantle_app"
    )
    op.execute(
        "GRANT UPDATE(status,output,wake_at,ended_at) ON public.workflow_steps TO mantle_app"
    )
    op.execute(
        "GRANT SELECT ON public.workflows,public.workflow_runs,public.workflow_steps TO mantle_backup"
    )

    op.execute("""
      CREATE INDEX jobs_workflow_exhausted_idx ON admin.jobs (id)
        WHERE lane='interactive' AND kind IN ('workflow.wake','workflow.exhausted')
          AND completed_at IS NULL AND attempts=max_attempts
    """)
    # Give cleanup its own identity so a reply from an expired lease cannot
    # acknowledge (or fail) the new job after its attempt counter restarts.
    op.execute("""
      CREATE FUNCTION admin.recover_workflow_wakes(p_now timestamptz) RETURNS integer
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        WITH exhausted AS MATERIALIZED (
          SELECT id FROM admin.jobs
          WHERE lane='interactive' AND kind IN ('workflow.wake','workflow.exhausted')
            AND completed_at IS NULL AND attempts=max_attempts
            AND (locked_until IS NULL OR locked_until<=p_now)
            AND p_now IS NOT NULL AND EXISTS (
              SELECT FROM pg_catalog.pg_locks WHERE pid=pg_catalog.pg_backend_pid()
                AND locktype='advisory' AND classid=473241 AND objid=12
                AND objsubid=2 AND granted AND mode='ExclusiveLock')
          ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED
        ), recovered AS (
          UPDATE admin.jobs AS j SET id=DEFAULT, kind='workflow.exhausted',
              attempts=0, locked_until=NULL,
              run_after=CASE WHEN j.kind='workflow.wake' THEN p_now
                         ELSE p_now+interval '1 minute' END
          FROM exhausted WHERE j.id=exhausted.id RETURNING j.id
        ) SELECT count(*)::integer FROM recovered
      $$
    """)
    op.execute("REVOKE ALL ON FUNCTION admin.recover_workflow_wakes(timestamptz) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION admin.recover_workflow_wakes(timestamptz) TO mantle_app")


def downgrade() -> None:
    # A downgrade cannot safely discard the ledger of an in-flight workflow.
    op.execute("LOCK TABLE public.workflow_runs IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "CREATE POLICY workflow_drain ON public.workflow_runs FOR SELECT TO CURRENT_USER USING (ended_at IS NULL)"
    )
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM public.workflow_runs WHERE ended_at IS NULL) THEN
                RAISE EXCEPTION 'Drain or cancel active workflows before downgrading 0045';
            END IF;
        END $$
    """)
    op.execute("DROP POLICY workflow_drain ON public.workflow_runs")
    op.execute("DROP FUNCTION admin.recover_workflow_wakes(timestamptz)")
    op.execute("DROP INDEX admin.jobs_workflow_exhausted_idx")
    op.execute("DROP TABLE public.workflow_steps")
    op.execute("ALTER TABLE public.tasks DROP CONSTRAINT tasks_workflow_fk")
    op.execute("DROP INDEX public.tasks_owner_workflow_idx")
    op.execute("GRANT UPDATE(workflow_run_id) ON public.tasks TO mantle_maintenance")
    with maintenance():
        op.execute("UPDATE public.tasks SET workflow_run_id=NULL WHERE workflow_run_id IS NOT NULL")
    op.execute("REVOKE UPDATE(workflow_run_id) ON public.tasks FROM mantle_maintenance")
    op.execute("LOCK TABLE public.approvals IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "CREATE POLICY workflow_downgrade ON public.approvals TO CURRENT_USER USING (workflow_run_id IS NOT NULL)"
    )
    op.execute("DELETE FROM public.approvals WHERE workflow_run_id IS NOT NULL")
    op.execute("DROP POLICY workflow_downgrade ON public.approvals")
    op.execute("""
      ALTER TABLE public.approvals DROP CONSTRAINT approvals_policy_shape,
        DROP COLUMN workflow_run_id,
        ADD CONSTRAINT approvals_policy_shape CHECK (
            action IS NULL OR (task_id IS NOT NULL AND run_id IS NOT NULL
              AND summary IS NOT NULL AND expires_at IS NOT NULL AND expires_at > created_at))
    """)
    op.execute("DROP TABLE public.workflow_runs")
    op.execute("DROP TABLE public.workflows")
