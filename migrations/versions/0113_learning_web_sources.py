"""Web pages a local agent found and excerpted as learning materials (0020)."""

from alembic import op

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.learn_sources
            DROP CONSTRAINT learn_sources_kind_check,
            ADD CONSTRAINT learn_sources_kind_check CHECK
                (kind IN ('paste','conversation','library','research','paper','web')),
            ADD COLUMN url text NOT NULL DEFAULT '' CHECK (char_length(url)<=2000),
            ADD CONSTRAINT learn_sources_web_url CHECK ((kind='web') = (url<>''))
    """)


def downgrade() -> None:
    # The excerpt stays usable as pasted text. Its address moves into the text.
    op.execute("""
        ALTER TABLE public.learn_sources
            DROP CONSTRAINT learn_sources_web_url,
            DROP CONSTRAINT learn_sources_kind_check;
        UPDATE public.learn_sources SET kind='paste', text=left(text || E'\\n\\n' || url, 200000)
            WHERE kind='web';
        ALTER TABLE public.learn_sources
            ADD CONSTRAINT learn_sources_kind_check CHECK
                (kind IN ('paste','conversation','library','research','paper')),
            DROP COLUMN url
    """)
