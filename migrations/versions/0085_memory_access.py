"""Backfill memory sensitivity and add per-bot access policies (m35 §4.4, m31 §4.13)."""

from alembic import op
from sqlalchemy import text

from mantle.core.sensitivity import classify
from migrations import memory_grants
from migrations.memory_privileges import ARCHIVE, CLASSIFY, backfill_access

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def _classify_existing() -> None:
    # Forced tenant RLS hides rows from mantle_owner. Temporarily permit the
    # maintenance role to classify bounded pages. No content is written to logs.
    conn = op.get_bind()
    with backfill_access(CLASSIFY):
        after = None
        while True:
            rows = conn.execute(
                text("""
                    SELECT id,content,summary FROM public.memory_items
                    WHERE CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid)
                    ORDER BY id LIMIT 500
                """),
                {"after": after},
            ).all()
            if not rows:
                break
            flagged = [r.id for r in rows if classify(r.content, r.summary) == "sensitive"]
            if flagged:
                conn.execute(
                    text("""
                        UPDATE public.memory_items SET sensitivity='sensitive'
                        WHERE id = ANY(CAST(:ids AS uuid[]))
                    """),
                    {"ids": flagged},
                )
            after = rows[-1].id


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.memory_items
          ADD COLUMN sensitivity text NOT NULL DEFAULT 'normal'
            CHECK (sensitivity IN ('normal','personal','sensitive')),
          ADD COLUMN readers jsonb,
          ADD CONSTRAINT memory_items_readers_check CHECK (
            readers IS NULL OR readers IN ('{"mode":"none"}'::jsonb, '{"mode":"all_bots"}'::jsonb)
            OR COALESCE((
              readers->>'mode' = 'bots' AND readers - 'bot_ids' = '{"mode":"bots"}'::jsonb
              AND jsonb_typeof(readers->'bot_ids')='array'
              AND jsonb_array_length(readers->'bot_ids') > 0
              AND NOT jsonb_path_exists(readers,
                '$.bot_ids[*] ? (@.type() != "string" || @ == "00000000-0000-0000-0000-000000000000"
                  || !(@ like_regex "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"))')
            ),false)
          ),
          DROP CONSTRAINT memory_items_kind_check,
          ADD CONSTRAINT memory_items_kind_check CHECK (kind IN
            ('fact','preference','decision','procedure','result','todo','profile','knowledge'))
    """)
    _classify_existing()
    op.execute("""
        CREATE INDEX memory_items_sensitive_active ON public.memory_items (owner_id,id)
        WHERE sensitivity='sensitive' AND status='active'
    """)
    memory_grants.upgrade()


def downgrade() -> None:
    memory_grants.downgrade()
    with backfill_access(ARCHIVE):
        # 0084 cannot represent knowledge. Keep the payload out of active recall
        # and never resurrect a deleted node as an archived item.
        op.execute("""
            UPDATE public.memory_items SET kind='fact',
                status=CASE WHEN status IN ('expired','deleted') THEN status ELSE 'archived' END
            WHERE kind='knowledge'
        """)
    op.execute("""
        ALTER TABLE public.memory_items
          DROP CONSTRAINT memory_items_kind_check,
          ADD CONSTRAINT memory_items_kind_check CHECK (kind IN
            ('fact','preference','decision','procedure','result','todo','profile')),
          DROP COLUMN readers, DROP COLUMN sensitivity
    """)
