"""Personal skills, owned library references and ordered Bot grants (0011 §2.1)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.skills (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            id uuid NOT NULL,
            name text COLLATE "C" NOT NULL CHECK (
                char_length(name)<=40 AND name ~ '^[a-z][a-z0-9]*(-[a-z0-9]+)*$'
                AND NOT starts_with(name,'mantle-')),
            description text NOT NULL CHECK (char_length(description) BETWEEN 1 AND 300),
            body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 20000),
            source text NOT NULL CHECK (source IN ('user','imported')),
            version integer NOT NULL CHECK (version>0),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,owner_kind,id),
            UNIQUE (owner_id,name)
        );
        CREATE TABLE public.skill_files (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            skill_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 0 AND 15),
            item_id uuid NOT NULL,
            PRIMARY KEY (owner_id,skill_id,position),
            UNIQUE (owner_id,item_id,skill_id),
            FOREIGN KEY (owner_id,owner_kind,skill_id)
                REFERENCES public.skills(owner_id,owner_kind,id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,item_id)
                REFERENCES public.library_items(owner_id,id) ON DELETE CASCADE
        );
        CREATE TABLE public.bot_skills (
            owner_kind public.owner_kind NOT NULL CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            bot_id uuid NOT NULL,
            position smallint NOT NULL CHECK (position BETWEEN 0 AND 15),
            skill_id uuid,
            builtin text COLLATE "C" CHECK (
                char_length(builtin)<=40 AND builtin ~ '^mantle-[a-z0-9]+(-[a-z0-9]+)*$'),
            CHECK ((skill_id IS NULL)<>(builtin IS NULL)),
            pin_slot smallint CHECK (pin_slot BETWEEN 1 AND 2),
            pinned boolean GENERATED ALWAYS AS (pin_slot IS NOT NULL) STORED,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id,bot_id,position),
            UNIQUE (owner_id,bot_id,pin_slot),
            UNIQUE (owner_id,skill_id,bot_id),
            UNIQUE (owner_id,bot_id,builtin),
            FOREIGN KEY (bot_id,owner_kind,owner_id)
                REFERENCES public.bots(id,owner_kind,owner_id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id,owner_kind,skill_id)
                REFERENCES public.skills(owner_id,owner_kind,id) ON DELETE RESTRICT
        );
    """)
    for table in ("skills", "skill_files", "bot_skills"):
        enable_tenant_rls(table)
        protect_owner(table)
    op.execute("""
        GRANT SELECT,INSERT,DELETE ON public.skills,public.skill_files,public.bot_skills
            TO mantle_app;
        GRANT UPDATE(name,description,body,version,updated_at) ON public.skills TO mantle_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE public.bot_skills,public.skill_files,public.skills")
