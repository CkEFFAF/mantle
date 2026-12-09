"""Search Chinese, Japanese and Korean text without a server extension.

PostgreSQL's ``simple`` parser treats a run of CJK characters as one word, so a query
for part of a sentence never matches. ``mantle_search_text`` separates every CJK
character; ``mantle_search_query`` turns each query term into a phrase of its
characters, so a CJK term matches exactly where its characters appear in order. A
segmenting extension such as zhparser can replace both functions later without
changing callers.
"""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

_CJK = "[\\u3040-\\u30ff\\u3400-\\u4dbf\\u4e00-\\u9fff\\uac00-\\ud7af\\uf900-\\ufaff]"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE FUNCTION public.mantle_search_text(p_text text) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
          SELECT pg_catalog.regexp_replace(p_text, '({_CJK})', ' \\1 ', 'g')
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.mantle_search_query(p_query text) RETURNS tsquery
        LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
          term text;
          part tsquery;
          result tsquery;
        BEGIN
          FOR term IN
            SELECT t FROM pg_catalog.regexp_split_to_table(p_query, '\\s+') AS t
            WHERE t <> '' LIMIT 32
          LOOP
            part := pg_catalog.phraseto_tsquery(
              'pg_catalog.simple'::pg_catalog.regconfig, public.mantle_search_text(term));
            IF pg_catalog.numnode(part) > 0 THEN
              result := CASE WHEN result IS NULL THEN part ELSE result && part END;
            END IF;
          END LOOP;
          RETURN COALESCE(result, ''::tsquery);
        END $$
        """
    )
    for signature in ("mantle_search_text(text)", "mantle_search_query(text)"):
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(
            f"GRANT EXECUTE ON FUNCTION public.{signature} TO mantle_app, mantle_maintenance"
        )
    op.execute("DROP INDEX public.memory_items_search_idx")
    op.execute("ALTER TABLE public.memory_items DROP COLUMN search")
    op.execute(
        """
        ALTER TABLE public.memory_items ADD COLUMN search tsvector GENERATED ALWAYS AS (
          pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
            public.mantle_search_text(coalesce(summary, '') || ' ' || content))
        ) STORED
        """
    )
    op.execute("CREATE INDEX memory_items_search_idx ON public.memory_items USING gin (search)")
    op.execute(
        """
        ALTER TABLE public.records ADD COLUMN search tsvector GENERATED ALWAYS AS (
          pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
            public.mantle_search_text(title || ' ' || pg_catalog.jsonb_path_query_array(
              body, 'strict $.** ? (@.type() == "string")')::text))
        ) STORED
        """
    )
    op.execute("CREATE INDEX records_search_idx ON public.records USING gin (search)")


def downgrade() -> None:
    op.execute("DROP INDEX public.records_search_idx")
    op.execute("ALTER TABLE public.records DROP COLUMN search")
    op.execute("DROP INDEX public.memory_items_search_idx")
    op.execute("ALTER TABLE public.memory_items DROP COLUMN search")
    op.execute(
        """
        ALTER TABLE public.memory_items ADD COLUMN search tsvector GENERATED ALWAYS AS (
          pg_catalog.to_tsvector('pg_catalog.simple'::pg_catalog.regconfig,
            coalesce(summary, '') || ' ' || content)
        ) STORED
        """
    )
    op.execute("CREATE INDEX memory_items_search_idx ON public.memory_items USING gin (search)")
    op.execute("DROP FUNCTION public.mantle_search_query(text)")
    op.execute("DROP FUNCTION public.mantle_search_text(text)")
