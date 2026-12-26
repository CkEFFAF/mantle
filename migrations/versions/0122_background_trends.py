"""Stop a training to look at it, and stop one that only gets worse (0024 §3-4)."""

from alembic import op

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.background_commands
            DROP CONSTRAINT background_commands_stopped_by_check,
            ADD CONSTRAINT background_commands_stopped_by_check
                CHECK (stopped_by IN ('user','bot','rule')),
            ADD COLUMN analysing boolean NOT NULL DEFAULT false,
            ADD COLUMN stop_rule_id uuid,
            ADD COLUMN trend text CHECK (trend IN ('up','flat','down')),
            ADD COLUMN trend_metric text CHECK (length(trend_metric) <= 128),
            ADD COLUMN best_step bigint CHECK (best_step >= 0),
            ADD COLUMN best_value double precision,
            ADD COLUMN after_best integer CHECK (after_best >= 0),
            ADD COLUMN auto_stop boolean NOT NULL DEFAULT false;
        -- What was started before this existed is only watched, never stopped by itself.
        ALTER TABLE public.background_commands ALTER COLUMN auto_stop SET DEFAULT true;
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE public.background_commands SET stopped_by = 'bot' WHERE stopped_by = 'rule';
        ALTER TABLE public.background_commands
            DROP CONSTRAINT background_commands_stopped_by_check,
            ADD CONSTRAINT background_commands_stopped_by_check
                CHECK (stopped_by IN ('user','bot')),
            DROP COLUMN auto_stop, DROP COLUMN after_best, DROP COLUMN best_value,
            DROP COLUMN best_step, DROP COLUMN trend_metric, DROP COLUMN trend,
            DROP COLUMN stop_rule_id, DROP COLUMN analysing
    """)
