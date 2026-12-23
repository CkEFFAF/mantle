"""Invitations to a group chat, and the lookup of mirrored messages (m20 §4.1)."""

from alembic import op

from migrations.rls import enable_tenant_rls, protect_owner

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None

_FUNCTIONS = (
    "mantle_chat_user(text, uuid)",
    "mantle_claim_chat_invitation(bytea, uuid, uuid, boolean, timestamptz)",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.chat_invitations (
          id uuid PRIMARY KEY,
          owner_kind public.owner_kind NOT NULL CHECK (owner_kind = 'user'),
          owner_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          code_hash bytea UNIQUE CHECK (octet_length(code_hash) = 32),
          invitee_id uuid REFERENCES auth.users (id) ON DELETE CASCADE,
          invitee_name text,
          host_name text NOT NULL,
          title text NOT NULL,
          created_at timestamptz NOT NULL,
          expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
          max_uses integer NOT NULL CHECK (max_uses BETWEEN 1 AND 32),
          uses integer NOT NULL DEFAULT 0 CHECK (uses BETWEEN 0 AND max_uses),
          revoked_at timestamptz,
          CHECK ((code_hash IS NULL) = (invitee_id IS NOT NULL)),
          CHECK ((invitee_id IS NULL) = (invitee_name IS NULL)),
          CHECK (invitee_id <> owner_id),
          FOREIGN KEY (conversation_id, owner_kind, owner_id)
            REFERENCES public.conversations (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX chat_invitations_owner_idx
          ON public.chat_invitations (owner_id, conversation_id, id);
        CREATE INDEX chat_invitations_invitee_idx
          ON public.chat_invitations (invitee_id, id) WHERE revoked_at IS NULL;
        CREATE UNIQUE INDEX messages_room_copy_idx
          ON public.messages (owner_id, conversation_id, (provenance ->> 'room_message'))
          WHERE provenance ? 'room_message';
    """)
    enable_tenant_rls("chat_invitations")
    protect_owner("chat_invitations")
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (revoked_at) ON public.chat_invitations TO mantle_app;
        CREATE POLICY chat_invitation_recipient ON public.chat_invitations
          FOR SELECT TO mantle_app
          USING (invitee_id = NULLIF(pg_catalog.current_setting('mantle.user_id', true), '')::uuid);
        CREATE POLICY chat_invitation_claim ON public.chat_invitations FOR ALL TO mantle_owner
          USING (session_user = 'mantle_app') WITH CHECK (session_user = 'mantle_app');
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_chat_user(p_username text, p_id uuid)
        RETURNS TABLE (user_id uuid, username text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
          SELECT u.id, u.username::text FROM auth.users AS u
          WHERE u.status = 'active'
            AND NULLIF(current_setting('mantle.user_id', true), '') IS NOT NULL
            AND (u.id = p_id OR lower(u.username::text) = lower(p_username))
          LIMIT 1
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mantle_claim_chat_invitation(
            p_code_hash bytea, p_invitation uuid, p_user uuid, p_accept boolean, p_now timestamptz
        ) RETURNS TABLE (outcome text, host_id uuid, conversation uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            found_row public.chat_invitations%ROWTYPE;
            window_at timestamptz := date_trunc('hour', p_now AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
            bucket text := 'chat:invite:' || p_user::text;
        BEGIN
            IF p_user IS DISTINCT FROM NULLIF(current_setting('mantle.user_id', true), '')::uuid
               OR NOT EXISTS (SELECT 1 FROM auth.users WHERE id = p_user AND status = 'active') THEN
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::uuid;
                RETURN;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(bucket, 0));
            IF EXISTS (SELECT 1 FROM auth.rate_buckets
                       WHERE key = bucket AND window_start = window_at AND hits >= 20) THEN
                RETURN QUERY SELECT 'rate_limited'::text, NULL::uuid, NULL::uuid;
                RETURN;
            END IF;
            SELECT i.* INTO found_row FROM public.chat_invitations AS i
            JOIN auth.users AS host ON host.id = i.owner_id AND host.status = 'active'
            WHERE ((p_code_hash IS NOT NULL AND i.code_hash = p_code_hash)
                   OR (p_invitation IS NOT NULL AND i.id = p_invitation AND i.invitee_id = p_user))
              AND i.owner_id <> p_user AND i.revoked_at IS NULL
              AND i.expires_at > p_now AND i.uses < i.max_uses
            FOR UPDATE OF i;
            IF NOT FOUND THEN
                INSERT INTO auth.rate_buckets AS b (key, window_start, hits)
                VALUES (bucket, window_at, 1)
                ON CONFLICT (key, window_start) DO UPDATE SET hits = b.hits + 1;
                RETURN QUERY SELECT 'not_found'::text, NULL::uuid, NULL::uuid;
                RETURN;
            END IF;
            UPDATE public.chat_invitations SET
                uses = uses + CASE WHEN p_accept THEN 1 ELSE 0 END,
                revoked_at = CASE WHEN p_accept THEN NULL ELSE p_now END
            WHERE id = found_row.id;
            RETURN QUERY SELECT CASE WHEN p_accept THEN 'claimed' ELSE 'declined' END,
                found_row.owner_id, found_row.conversation_id;
        END
        $$
    """)
    for signature in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO mantle_app")


def downgrade() -> None:
    # Copies of a shared chat stay with their owners as ordinary, readable conversations.
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("DROP INDEX public.messages_room_copy_idx")
    op.execute("DROP TABLE public.chat_invitations")
