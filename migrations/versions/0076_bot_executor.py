"""Separate the bot executor from device placement without changing bot identity (0011)."""

from alembic import op

from migrations.rls import maintenance

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.bots RENAME COLUMN runtime TO executor;
        ALTER TABLE public.bots RENAME CONSTRAINT bots_runtime_check TO bots_executor_object_check;
        ALTER TABLE public.bots ALTER COLUMN executor SET DEFAULT '{"kind":"native","profile":"chat"}';
    """)
    # Use the existing maintenance grants from bootstrap. Preserve version,
    # placement, audit envelopes and timestamps across all tenant rows.
    with maintenance():
        op.execute("""
            UPDATE public.bots SET executor = CASE
                WHEN executor->>'kind'='native' THEN '{"profile":"chat"}'::jsonb || executor
                ELSE '{"fallback":"wait"}'::jsonb || executor || '{"kind":"local_agent"}'::jsonb
            END
            WHERE executor->>'kind' IN ('native','acp','local_agent')
        """)
    op.execute("""
        ALTER TABLE public.bots ADD CONSTRAINT bots_executor_shape CHECK ((
            (executor->>'kind'='native' AND jsonb_typeof(executor->'profile')='string'
             AND char_length(executor->>'profile')>0)
            OR (executor->>'kind'='local_agent' AND executor->>'fallback' IN ('wait','native'))
        ) IS TRUE);
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE public.bots DROP CONSTRAINT bots_executor_shape;
    """)
    with maintenance():
        op.execute("""
            UPDATE public.bots SET executor = CASE
                WHEN executor->>'kind'='local_agent' THEN
                    (CASE WHEN executor->>'fallback'='wait' THEN executor - 'fallback'
                          ELSE executor END) || '{"kind":"acp"}'::jsonb
                WHEN executor->>'profile'='chat' THEN executor - 'profile'
                ELSE executor
            END
        """)
    op.execute("""
        ALTER TABLE public.bots ALTER COLUMN executor SET DEFAULT '{"kind":"native"}';
        ALTER TABLE public.bots RENAME CONSTRAINT bots_executor_object_check TO bots_runtime_check;
        ALTER TABLE public.bots RENAME COLUMN executor TO runtime;
    """)
