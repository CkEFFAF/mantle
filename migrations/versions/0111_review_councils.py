"""Several Bots review one piece of content; the owner picks what to send back (0018)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None

_KINDS = "'research_draft','learning_section','learning_visual','learning_question'"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE public.review_councils (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            scope_id text NOT NULL CHECK (char_length(scope_id) BETWEEN 1 AND 1024),
            kind text NOT NULL CHECK (kind IN ({_KINDS})),
            subject_id uuid NOT NULL,
            subject_version integer NOT NULL CHECK (subject_version>0),
            title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
            content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 200000),
            purpose text NOT NULL CHECK (char_length(purpose)<=4000),
            author_bot_id uuid,
            note text NOT NULL CHECK (char_length(note)<=1000),
            status text NOT NULL CHECK (status IN
                ('planning','ready','reviewing','done','stopped','adopted')),
            plan_failed boolean NOT NULL DEFAULT false,
            adopted jsonb CHECK (jsonb_typeof(adopted)='object'),
            version integer NOT NULL DEFAULT 1 CHECK (version>0),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            CHECK ((status='adopted') = (adopted IS NOT NULL))
        );
        CREATE INDEX review_councils_subject_idx
            ON public.review_councils (owner_id,kind,subject_id,created_at DESC);
        CREATE UNIQUE INDEX review_councils_open_key
            ON public.review_councils (owner_id,kind,subject_id)
            WHERE status IN ('planning','ready','reviewing');
        CREATE TABLE public.review_seats (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            council_id uuid NOT NULL,
            position integer NOT NULL CHECK (position BETWEEN 0 AND 7),
            lens text NOT NULL CHECK (char_length(lens) BETWEEN 1 AND 40),
            looks_at text NOT NULL CHECK (char_length(looks_at) BETWEEN 1 AND 400),
            why text NOT NULL CHECK (char_length(why)<=400),
            bot_id uuid NOT NULL,
            task_id uuid,
            PRIMARY KEY (owner_id,id),
            UNIQUE (owner_id,council_id,position),
            FOREIGN KEY (owner_id,council_id)
                REFERENCES public.review_councils(owner_id,id) ON DELETE CASCADE,
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (task_id,owner_kind,owner_id)
                REFERENCES public.tasks(id,owner_kind,owner_id) ON DELETE SET NULL (task_id)
        );
        CREATE INDEX review_seats_task_idx ON public.review_seats (owner_id,task_id);
        CREATE INDEX review_seats_bot_idx ON public.review_seats (owner_id,bot_id);
        CREATE TABLE public.review_lenses (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            lens text NOT NULL CHECK (char_length(lens) BETWEEN 1 AND 40),
            looks_at text NOT NULL CHECK (char_length(looks_at) BETWEEN 1 AND 400),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,id),
            UNIQUE (owner_id,lens)
        );
    """)
    for table in ("review_councils", "review_seats", "review_lenses"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT,INSERT,UPDATE ON public.review_councils TO mantle_app;
        GRANT SELECT,INSERT,UPDATE,DELETE ON public.review_seats,public.review_lenses TO mantle_app;
    """)


def downgrade() -> None:
    # Adopted opinions were already sent as messages. The older version has no place for the rest.
    op.execute("""
        DROP TABLE public.review_lenses;
        DROP TABLE public.review_seats;
        DROP TABLE public.review_councils;
    """)
