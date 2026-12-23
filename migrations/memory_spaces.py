"""Store shared memory rules, proposals and copy provenance (m35 §4.5)."""

from alembic import op
from sqlalchemy import text

from migrations.rls import enable_tenant_rls, maintenance, protect_owner


def _tables() -> None:
    op.execute("""
        ALTER TABLE public.memory_items ADD COLUMN shared_from jsonb;
        ALTER TABLE public.memory_items ADD CONSTRAINT memory_items_shared_from_check CHECK (
            shared_from IS NULL OR (
                owner_kind='group' AND scope_id='group:'||owner_id::text
                AND jsonb_typeof(shared_from)='object'
                AND shared_from ?& ARRAY['memory_id','user_id','redacted']
                AND shared_from - ARRAY['memory_id','user_id','redacted']='{}'::jsonb
                AND coalesce(pg_input_is_valid(shared_from->>'memory_id','uuid'),false)
                AND (shared_from->'user_id'='null'::jsonb
                     OR pg_input_is_valid(shared_from->>'user_id','uuid'))
                AND jsonb_typeof(shared_from->'redacted')='boolean'
            )
        );
        CREATE INDEX memory_items_share_user_idx
            ON public.memory_items (owner_id,(shared_from->>'user_id'))
            WHERE owner_kind='group' AND shared_from IS NOT NULL;

        CREATE TABLE public.memory_space_rules (
            owner_kind public.owner_kind NOT NULL DEFAULT 'group' CHECK (owner_kind='group'),
            owner_id uuid NOT NULL,
            group_id uuid NOT NULL CHECK (group_id=owner_id),
            submit text NOT NULL CHECK (submit IN ('direct','self_confirm','admin_approval')),
            admin_kinds text[] NOT NULL CHECK (admin_kinds <@
                ARRAY['fact','preference','decision','procedure','result','todo','profile','knowledge']),
            forbidden_sensitivity text[] NOT NULL CHECK (forbidden_sensitivity <@
                ARRAY['normal','personal','sensitive']),
            redact boolean NOT NULL,
            reader_policy text NOT NULL CHECK (reader_policy IN ('members_bots','members_only')),
            version integer NOT NULL CHECK (version>0),
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id, group_id),
            FOREIGN KEY (group_id, owner_kind, owner_id)
                REFERENCES public.groups (id, owner_kind, owner_id) ON DELETE CASCADE
        );
        CREATE TABLE public.memory_proposals (
            owner_kind public.owner_kind NOT NULL DEFAULT 'group' CHECK (owner_kind='group'),
            owner_id uuid NOT NULL,
            group_id uuid NOT NULL CHECK (group_id=owner_id),
            id uuid NOT NULL,
            user_id uuid NOT NULL,
            source_kind text NOT NULL CHECK (source_kind IN ('manual','memory','bot')),
            text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 500),
            kind text NOT NULL CHECK (kind IN
                ('fact','preference','decision','procedure','result','todo','profile')),
            sensitivity text NOT NULL CHECK (sensitivity IN ('normal','personal')),
            tier text NOT NULL CHECK (tier IN ('confirmed','observed','tentative')),
            rules_version integer NOT NULL CHECK (rules_version>=0),
            redacted boolean NOT NULL,
            approval text NOT NULL CHECK (approval IN ('direct','self_confirm','admin_approval')),
            state text NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending','approved','rejected','withdrawn','expired')),
            result_memory_id uuid,
            decided_by uuid,
            decided_at timestamptz,
            reason text CHECK (char_length(reason)<=200),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (expires_at>created_at),
            PRIMARY KEY (owner_id, owner_kind, id),
            CONSTRAINT memory_proposals_id_key UNIQUE (id),
            CHECK (source_kind='memory' OR redacted),
            CHECK (source_kind<>'bot' OR approval<>'direct'),
            CHECK (state='approved' OR result_memory_id IS NULL),
            CHECK ((decided_by IS NULL)=(decided_at IS NULL)),
            CHECK (state NOT IN ('pending','expired') OR decided_at IS NULL),
            CHECK (state NOT IN ('approved','rejected') OR decided_at IS NOT NULL),
            FOREIGN KEY (group_id, owner_kind, owner_id)
                REFERENCES public.groups (id, owner_kind, owner_id) ON DELETE CASCADE,
            FOREIGN KEY (result_memory_id, owner_kind, owner_id)
                REFERENCES public.memory_items (id, owner_kind, owner_id)
                ON DELETE SET NULL (result_memory_id)
        );
        CREATE INDEX memory_proposals_state_idx ON public.memory_proposals
            (owner_id,state,created_at DESC,id);
        CREATE INDEX memory_proposals_proposer_idx ON public.memory_proposals
            (owner_id,user_id,created_at DESC,id);
        CREATE TABLE public.memory_proposal_sources (
            owner_kind public.owner_kind NOT NULL DEFAULT 'user' CHECK (owner_kind='user'),
            owner_id uuid NOT NULL,
            group_id uuid NOT NULL,
            proposal_id uuid NOT NULL,
            source_memory_id uuid,
            source_version integer CHECK (source_version>0),
            bot_id uuid,
            PRIMARY KEY (owner_id,owner_kind,group_id,proposal_id),
            CHECK (source_memory_id IS NULL OR source_version IS NOT NULL),
            CHECK (bot_id IS NULL OR source_version IS NULL),
            FOREIGN KEY (source_memory_id, owner_kind, owner_id)
                REFERENCES public.memory_items (id, owner_kind, owner_id)
                ON DELETE SET NULL (source_memory_id),
            FOREIGN KEY (bot_id, owner_kind, owner_id)
                REFERENCES public.bots (id, owner_kind, owner_id)
                ON DELETE SET NULL (bot_id)
        );
        CREATE INDEX memory_proposal_sources_item_idx ON public.memory_proposal_sources
            (owner_id,source_memory_id) WHERE source_memory_id IS NOT NULL;
        CREATE INDEX memory_proposal_sources_bot_idx ON public.memory_proposal_sources
            (owner_id,bot_id) WHERE bot_id IS NOT NULL;
    """)
    for table in ("memory_space_rules", "memory_proposals", "memory_proposal_sources"):
        enable_tenant_rls(table)
        protect_owner(table)


def _functions() -> None:
    op.execute("""
        CREATE FUNCTION public.mantle_memory_space_role(p_group uuid) RETURNS text
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT m.role FROM public.group_members m
            JOIN auth.users u ON u.id=m.user_id AND u.status='active'
            WHERE m.owner_id=p_group
              AND m.user_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid
        $$;

        CREATE FUNCTION public.mantle_lock_memory_space(p_group uuid) RETURNS text
        LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            caller uuid := NULLIF(current_setting('mantle.user_id',true),'')::uuid;
            membership text;
        BEGIN
            IF public.mantle_memory_space_role(p_group) IS NULL THEN
                RETURN NULL;
            END IF;
            -- Share the existing group lock used for member modifications.
            PERFORM 1 FROM public.groups WHERE id=p_group FOR UPDATE;
            SELECT role INTO membership FROM public.group_members
              WHERE owner_id=p_group AND user_id=caller FOR SHARE;
            PERFORM 1 FROM auth.users WHERE id=caller AND status='active' FOR SHARE;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;
            RETURN membership;
        END $$;

        CREATE FUNCTION public.mantle_memory_proposal_source(p_group uuid,p_id uuid)
        RETURNS TABLE (source_memory_id uuid, bot_id uuid)
        LANGUAGE sql STABLE STRICT SECURITY DEFINER
        SET search_path=pg_catalog,pg_temp AS $$
            SELECT CASE WHEN p.user_id=caller.id THEN s.source_memory_id END,
                   s.bot_id
            FROM public.memory_proposals p
            JOIN public.memory_proposal_sources s ON s.owner_kind='user'
              AND (s.owner_id,s.group_id,s.proposal_id)=(p.user_id,p.group_id,p.id)
            CROSS JOIN (SELECT NULLIF(current_setting('mantle.user_id',true),'')::uuid AS id,
                public.mantle_memory_space_role(p_group) AS role) caller
            WHERE p.owner_id=p_group AND p.id=p_id
              AND caller.role IS NOT NULL
              AND (caller.role='owner' OR p.user_id=caller.id)
        $$;

        CREATE FUNCTION public.mantle_publish_memory_proposal(
            p_group uuid,p_id uuid,p_result uuid,p_now timestamptz,p_reason text)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            caller uuid := NULLIF(current_setting('mantle.user_id',true),'')::uuid;
            membership text;
            item public.memory_proposals%ROWTYPE;
            binding public.memory_proposal_sources%ROWTYPE;
            rules public.memory_space_rules%ROWTYPE;
            origin jsonb;
            expected_approval text;
        BEGIN
            membership := public.mantle_lock_memory_space(p_group);
            IF membership IS NULL OR membership='viewer' THEN RETURN 'forbidden'; END IF;
            SELECT * INTO item FROM public.memory_proposals
              WHERE owner_id=p_group AND id=p_id AND state='pending' AND expires_at>p_now
              FOR UPDATE;
            IF NOT FOUND THEN RETURN 'stale'; END IF;
            IF (item.approval='admin_approval' AND membership<>'owner')
                OR (item.approval<>'admin_approval' AND item.user_id<>caller) THEN
                RETURN 'forbidden';
            END IF;
            SELECT * INTO rules FROM public.memory_space_rules WHERE owner_id=p_group;
            IF coalesce(rules.version,0)<>item.rules_version THEN RETURN 'stale'; END IF;
            expected_approval := CASE
                WHEN item.kind=ANY(coalesce(rules.admin_kinds,ARRAY['decision']))
                    THEN 'admin_approval'
                WHEN item.source_kind='bot' AND rules.submit='direct' THEN 'self_confirm'
                ELSE coalesce(rules.submit,'admin_approval')
            END;
            IF expected_approval<>item.approval THEN RETURN 'forbidden'; END IF;
            IF item.sensitivity=ANY(coalesce(rules.forbidden_sensitivity,ARRAY['sensitive']))
                OR (coalesce(rules.redact,true) AND NOT item.redacted) THEN
                RETURN 'forbidden';
            END IF;
            PERFORM 1 FROM public.scopes WHERE owner_kind='group' AND owner_id=p_group
                AND id='group:'||p_group::text AND status='active' FOR SHARE;
            IF NOT FOUND THEN RETURN 'stale'; END IF;
            -- The original author must still be an active writer. These locks also
            -- serialize against account disablement and private source edits.
            PERFORM 1 FROM public.group_members m JOIN auth.users u ON u.id=m.user_id
                WHERE m.owner_id=p_group AND m.user_id=item.user_id
                  AND m.role IN ('owner','editor') AND u.status='active'
                FOR SHARE OF m,u;
            IF NOT FOUND THEN RETURN 'stale'; END IF;
            IF item.source_kind<>'manual' THEN
                SELECT * INTO binding FROM public.memory_proposal_sources
                WHERE owner_kind='user' AND owner_id=item.user_id AND group_id=p_group
                  AND proposal_id=p_id;
                IF NOT FOUND THEN RETURN 'stale'; END IF;
            END IF;
            IF item.source_kind='bot' THEN
                PERFORM 1 FROM public.bots WHERE id=binding.bot_id AND owner_id=item.user_id
                    AND owner_kind='user' AND status='active' FOR SHARE;
                IF NOT FOUND THEN RETURN 'stale'; END IF;
            END IF;
            IF item.source_kind='memory' THEN
                PERFORM 1 FROM public.memory_items
                WHERE owner_kind='user' AND owner_id=item.user_id AND id=binding.source_memory_id
                  AND version=binding.source_version AND status='active'
                  AND (valid_until IS NULL OR valid_until>p_now)
                  AND sensitivity IN (
                    'normal',CASE WHEN item.sensitivity='personal' THEN 'personal' ELSE 'normal' END)
                  AND kind=item.kind AND tier=item.tier
                FOR SHARE;
                IF NOT FOUND THEN RETURN 'stale'; END IF;
                origin := jsonb_build_object('memory_id',binding.source_memory_id,
                           'user_id',item.user_id,'redacted',item.redacted);
            END IF;
            INSERT INTO public.memory_items (owner_kind,owner_id,id,scope_id,kind,content,
                trust,provenance,tier,sensitivity,created_at,updated_at,shared_from)
            VALUES ('group',p_group,p_result,'group:'||p_group::text,item.kind,item.text,
                'internal',jsonb_build_object('kind','system','ref','memory:'||p_result::text),item.tier,
                item.sensitivity,p_now,p_now,origin);
            UPDATE public.memory_proposals SET state='approved',result_memory_id=p_result,
                decided_by=caller,decided_at=p_now,reason=p_reason
                WHERE owner_id=p_group AND id=p_id;
            RETURN 'published';
        END $$;

        CREATE FUNCTION public.mantle_expire_memory_proposals(p_group uuid,p_now timestamptz)
        RETURNS void LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF public.mantle_lock_memory_space(p_group) IS NULL THEN RETURN; END IF;
            UPDATE public.memory_proposals SET state='expired'
            WHERE owner_id=p_group AND state='pending' AND expires_at<=p_now;
        END $$;

        CREATE FUNCTION public.mantle_detach_shared_memory() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            UPDATE public.memory_items
            SET shared_from=jsonb_set(shared_from,'{user_id}','null'::jsonb)
            WHERE owner_kind='group' AND owner_id=OLD.owner_id AND shared_from IS NOT NULL
              AND shared_from->>'user_id'=OLD.user_id::text;
            UPDATE public.memory_proposals SET state='withdrawn'
            WHERE owner_id=OLD.owner_id AND user_id=OLD.user_id AND state='pending';
            DELETE FROM public.memory_proposal_sources WHERE owner_kind='user'
              AND owner_id=OLD.user_id AND group_id=OLD.owner_id;
            RETURN NULL;
        END $$;
        CREATE TRIGGER memory_spaces_detach AFTER DELETE ON public.group_members
          FOR EACH ROW EXECUTE FUNCTION public.mantle_detach_shared_memory();
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION
            public.mantle_memory_space_role(uuid),
            public.mantle_lock_memory_space(uuid),
            public.mantle_memory_proposal_source(uuid,uuid),
            public.mantle_publish_memory_proposal(uuid,uuid,uuid,timestamptz,text),
            public.mantle_detach_shared_memory(),
            public.mantle_expire_memory_proposals(uuid,timestamptz)
          FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION
            public.mantle_memory_space_role(uuid),
            public.mantle_lock_memory_space(uuid),
            public.mantle_memory_proposal_source(uuid,uuid),
            public.mantle_publish_memory_proposal(uuid,uuid,uuid,timestamptz,text),
            public.mantle_expire_memory_proposals(uuid,timestamptz)
          TO mantle_app;
        GRANT CREATE ON SCHEMA public TO mantle_maintenance;
        ALTER FUNCTION public.mantle_memory_space_role(uuid) OWNER TO mantle_maintenance;
        ALTER FUNCTION public.mantle_lock_memory_space(uuid) OWNER TO mantle_maintenance;
        ALTER FUNCTION public.mantle_memory_proposal_source(uuid,uuid) OWNER TO mantle_maintenance;
        ALTER FUNCTION public.mantle_publish_memory_proposal(uuid,uuid,uuid,timestamptz,text)
          OWNER TO mantle_maintenance;
        ALTER FUNCTION public.mantle_detach_shared_memory() OWNER TO mantle_maintenance;
        ALTER FUNCTION public.mantle_expire_memory_proposals(uuid,timestamptz)
          OWNER TO mantle_maintenance;
        REVOKE CREATE ON SCHEMA public FROM mantle_maintenance;
    """)


def _policies() -> None:
    op.execute("""
        ALTER POLICY tenant ON public.memory_space_rules USING (
            public.mantle_can_read(owner_kind,owner_id)
            AND public.mantle_memory_space_role(owner_id) IS NOT NULL);
        ALTER POLICY tenant_insert ON public.memory_space_rules
            WITH CHECK (public.mantle_memory_space_role(owner_id)='owner'
                        AND public.mantle_can_read(owner_kind,owner_id));
        ALTER POLICY tenant_update ON public.memory_space_rules
            USING (public.mantle_memory_space_role(owner_id)='owner')
            WITH CHECK (public.mantle_memory_space_role(owner_id)='owner');
        GRANT SELECT,INSERT,UPDATE ON public.memory_space_rules TO mantle_app;

        ALTER POLICY tenant ON public.memory_proposals USING (
            public.mantle_can_read(owner_kind,owner_id)
            AND (
                public.mantle_memory_space_role(owner_id)='owner'
                OR (public.mantle_memory_space_role(owner_id) IS NOT NULL AND
                    user_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid)
            )
            );
        ALTER POLICY tenant_insert ON public.memory_proposals WITH CHECK (
            public.mantle_can_read(owner_kind,owner_id)
            AND public.mantle_memory_space_role(owner_id) IN ('owner','editor')
            AND user_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid
            AND state='pending');
        ALTER POLICY tenant_update ON public.memory_proposals USING (
            (public.mantle_memory_space_role(owner_id)='owner'
            OR (public.mantle_memory_space_role(owner_id) IN ('owner','editor')
                AND user_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid))
            AND state='pending'
        ) WITH CHECK (
            decided_by=NULLIF(current_setting('mantle.user_id',true),'')::uuid
            AND result_memory_id IS NULL
            AND (
              (state='withdrawn' AND user_id=decided_by
                AND public.mantle_memory_space_role(owner_id) IN ('owner','editor'))
              OR (state='rejected' AND (
                (approval='self_confirm' AND user_id=decided_by
                  AND public.mantle_memory_space_role(owner_id) IN ('owner','editor'))
                OR (approval='admin_approval' AND public.mantle_memory_space_role(owner_id)='owner')
              ))
            )
        );
        GRANT SELECT (owner_kind,owner_id,group_id,id,user_id,source_kind,text,kind,sensitivity,tier,
            rules_version,redacted,approval,state,result_memory_id,decided_by,
            decided_at,reason,created_at,expires_at) ON public.memory_proposals TO mantle_app;
        GRANT INSERT (owner_id,group_id,id,user_id,source_kind,text,kind,sensitivity,tier,
            rules_version,redacted,approval,expires_at,created_at)
            ON public.memory_proposals TO mantle_app;
        GRANT UPDATE (state,decided_by,decided_at,reason)
            ON public.memory_proposals TO mantle_app;

        ALTER POLICY tenant_insert ON public.memory_proposal_sources WITH CHECK (
            owner_kind='user' AND owner_id=NULLIF(current_setting('mantle.user_id',true),'')::uuid
            AND public.mantle_memory_space_role(group_id) IN ('owner','editor')
            AND EXISTS (
                SELECT FROM public.memory_proposals p
                WHERE p.owner_id=memory_proposal_sources.group_id
                  AND p.id=memory_proposal_sources.proposal_id
                  AND p.user_id=memory_proposal_sources.owner_id AND p.state='pending'
                  AND ((p.source_kind='memory' AND memory_proposal_sources.source_memory_id IS NOT NULL)
                    OR (p.source_kind='bot' AND memory_proposal_sources.bot_id IS NOT NULL))
            )
        );
        GRANT INSERT (owner_id,group_id,proposal_id,source_memory_id,source_version,bot_id)
          ON public.memory_proposal_sources TO mantle_app;
    """)


def upgrade() -> None:
    _tables()
    _functions()
    _policies()
    op.execute("""
        GRANT INSERT (owner_kind,owner_id,term,memory_id)
          ON public.memory_search_terms TO mantle_maintenance;
        ALTER TABLE public.memory_lineage DROP CONSTRAINT memory_lineage_op_check,
          ADD CONSTRAINT memory_lineage_op_check CHECK (op IN (
            'add','reinforce','update','supersede','expire','promote','demote','archive',
            'edit','forget','undo','share','propose','approve','reject'));
    """)


def check_downgrade() -> None:
    with maintenance():
        has_data = op.get_bind().scalar(
            text("""
            SELECT EXISTS (SELECT FROM public.memory_proposals)
                OR EXISTS (SELECT FROM public.memory_proposal_sources)
                OR EXISTS (SELECT FROM public.memory_items WHERE shared_from IS NOT NULL)
                OR EXISTS (SELECT FROM public.memory_space_rules)
                OR EXISTS (SELECT FROM public.memory_lineage
                    WHERE op IN ('share','propose','approve','reject'))
        """)
        )
    if has_data:
        raise RuntimeError("Restore a matching snapshot before rolling back shared memory spaces")


def downgrade() -> None:
    op.execute("DROP TRIGGER memory_spaces_detach ON public.group_members")
    with maintenance():
        op.execute("""
            DROP FUNCTION public.mantle_expire_memory_proposals(uuid,timestamptz);
            DROP FUNCTION public.mantle_detach_shared_memory();
            DROP FUNCTION public.mantle_publish_memory_proposal(uuid,uuid,uuid,timestamptz,text);
            DROP FUNCTION public.mantle_memory_proposal_source(uuid,uuid);
            DROP FUNCTION public.mantle_lock_memory_space(uuid);
        """)
    op.execute("""
        REVOKE INSERT (owner_kind,owner_id,term,memory_id)
          ON public.memory_search_terms FROM mantle_maintenance;
        DROP TABLE public.memory_proposal_sources;
        DROP TABLE public.memory_proposals;
        DROP TABLE public.memory_space_rules;
        ALTER TABLE public.memory_items DROP COLUMN shared_from;
        ALTER TABLE public.memory_lineage DROP CONSTRAINT memory_lineage_op_check,
          ADD CONSTRAINT memory_lineage_op_check CHECK (op IN (
            'add','reinforce','update','supersede','expire','promote','demote','archive',
            'edit','forget','undo'));
    """)
    with maintenance():
        op.execute("DROP FUNCTION public.mantle_memory_space_role(uuid)")
