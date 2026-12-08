# Database schema

PostgreSQL 16 or later is the only server database. Every table carries `owner_kind` and `owner_id`, leads its indexes with `owner_id`, and has row-level security enabled. Migrations live in `src/mantle/migrations` (Alembic) and start a fresh schema; data from Octopus arrives through the import recipe (Module 28). Ids are UUIDv7 unless noted, so they sort by time. Column lists below show the essential columns; `created_at timestamptz not null default now()` and `updated_at` are on every table and omitted.

### 0001 Extensions and tenancy helpers

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS citext;
-- Chinese full-text: zhparser or pg_bigm, chosen in M2 by benchmark

CREATE TYPE owner_kind AS ENUM ('global','user','group');
CREATE TYPE trust_level AS ENUM ('trusted','internal','untrusted');

-- set per transaction by the repository layer from TenantContext
-- SET LOCAL mantle.user_id = '…'; SET LOCAL mantle.group_ids = '{…}';
CREATE FUNCTION mantle_can_read(o_kind owner_kind, o_id uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT o_kind = 'global'
      OR o_id = current_setting('mantle.user_id', true)::uuid
      OR o_id = ANY (coalesce(current_setting('mantle.group_ids', true), '{}')::uuid[])
$$;
```

### 0002 Identity

```sql
CREATE TABLE users (
  id uuid PRIMARY KEY, username citext UNIQUE NOT NULL, email citext UNIQUE NOT NULL,
  email_verified_at timestamptz, password_hash text NOT NULL,          -- Argon2id
  role text NOT NULL DEFAULT 'member' CHECK (role IN ('admin','member')),
  status text NOT NULL DEFAULT 'active', mfa_required boolean NOT NULL DEFAULT false,
  locale text, time_zone text, failed_logins int NOT NULL DEFAULT 0, locked_until timestamptz
);
CREATE TABLE login_sessions (
  id_hash bytea PRIMARY KEY, user_id uuid NOT NULL REFERENCES users,
  user_agent text, approx_location text, last_seen_at timestamptz NOT NULL,
  step_up_at timestamptz, expires_at timestamptz NOT NULL, revoked_at timestamptz
);
CREATE INDEX ON login_sessions (user_id, last_seen_at DESC);
CREATE TABLE credentials (
  id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users,
  kind text NOT NULL CHECK (kind IN ('totp','passkey','recovery_code')),
  public_data jsonb NOT NULL, secret_enc bytea, last_used_at timestamptz, used_at timestamptz
);
CREATE TABLE slider_challenges (
  id uuid PRIMARY KEY, browser_session text NOT NULL, gap_x int NOT NULL,
  expires_at timestamptz NOT NULL, attempted_at timestamptz, passed boolean
);
CREATE TABLE access_tokens (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  holder text NOT NULL,                 -- user:<id> | plugin:<id> | app:<id> | run:<id>
  kind text NOT NULL CHECK (kind IN ('personal','agent_session','plugin')),
  prefix text NOT NULL, secret_hash bytea NOT NULL,
  expires_at timestamptz NOT NULL, revoked_at timestamptz, last_used_at timestamptz
);
CREATE TABLE grants (
  token_id uuid NOT NULL REFERENCES access_tokens ON DELETE CASCADE,
  scope_pattern text NOT NULL, ops text[] NOT NULL,
  confirm text NOT NULL DEFAULT 'never' CHECK (confirm IN ('never','first','always'))
);
CREATE TABLE groups (id uuid PRIMARY KEY, name text NOT NULL, created_by uuid REFERENCES users);
CREATE TABLE group_members (
  group_id uuid REFERENCES groups ON DELETE CASCADE, user_id uuid REFERENCES users,
  role text NOT NULL CHECK (role IN ('owner','editor','viewer')), PRIMARY KEY (group_id, user_id)
);
```

### 0003 Devices

```sql
CREATE TABLE devices (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL DEFAULT 'user', owner_id uuid NOT NULL,
  name text NOT NULL, labels text[] NOT NULL DEFAULT '{}',
  inventory jsonb NOT NULL,             -- Module 26 categories
  cert_fingerprint bytea UNIQUE, cert_expires_at timestamptz,
  status text NOT NULL DEFAULT 'offline', last_seen_at timestamptz, revoked_at timestamptz,
  protocol_version int NOT NULL, client_version text
);
CREATE INDEX ON devices (owner_id, status);
CREATE TABLE device_enrollment_tokens (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL, token_hash bytea UNIQUE NOT NULL,
  suggested jsonb, expires_at timestamptz NOT NULL, used_at timestamptz, device_id uuid
);
CREATE TABLE capability_ads (
  device_id uuid REFERENCES devices ON DELETE CASCADE, owner_id uuid NOT NULL,
  capability text NOT NULL, version int NOT NULL, attributes jsonb NOT NULL,
  policy jsonb NOT NULL, health text NOT NULL, PRIMARY KEY (device_id, capability)
);
CREATE TABLE device_invitations (
  id uuid PRIMARY KEY, device_id uuid REFERENCES devices, owner_id uuid NOT NULL,
  code_hash bytea UNIQUE NOT NULL, permissions jsonb NOT NULL,   -- device.view, files.*, exec, capability.use:*, relay, device.manage
  access_ends_at timestamptz, code_expires_at timestamptz NOT NULL,
  max_uses int NOT NULL DEFAULT 1, uses int NOT NULL DEFAULT 0,
  requires_confirmation boolean NOT NULL DEFAULT true, status text NOT NULL
);
CREATE TABLE device_grants (
  id uuid PRIMARY KEY, device_id uuid REFERENCES devices, owner_id uuid NOT NULL,
  grantee_id uuid NOT NULL REFERENCES users, invitation_id uuid REFERENCES device_invitations,
  permissions jsonb NOT NULL, starts_at timestamptz NOT NULL, ends_at timestamptz,
  revoked_at timestamptz, grace_seconds int NOT NULL DEFAULT 600
);
CREATE INDEX ON device_grants (grantee_id) WHERE revoked_at IS NULL;
CREATE TABLE device_links (
  from_device uuid REFERENCES devices, to_device uuid REFERENCES devices, owner_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('upstream','relay','ssh','overlay')),
  latency_ms int, bandwidth_mbps int, metered boolean, policy jsonb, last_seen_at timestamptz,
  PRIMARY KEY (from_device, to_device, kind)
);
```

### 0004 Substrate

```sql
CREATE TABLE scopes (
  id text PRIMARY KEY,                  -- path, e.g. user:<uid>/domain:research/project:3dssg
  owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  kind text NOT NULL, parent_id text REFERENCES scopes, title text, status text NOT NULL DEFAULT 'active',
  settings jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON scopes (owner_id, parent_id);
CREATE TABLE memory_items (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  scope_id text NOT NULL REFERENCES scopes, kind text NOT NULL, text text NOT NULL, text_enc bytea,
  state text NOT NULL, trust trust_level NOT NULL, confidence real NOT NULL,
  valid_from timestamptz, valid_to timestamptz, supersedes_id uuid REFERENCES memory_items,
  sources jsonb NOT NULL, import_job_id uuid, created_by text NOT NULL,
  last_used_at timestamptz, use_count int NOT NULL DEFAULT 0, tsv tsvector
);
CREATE INDEX ON memory_items (owner_id, scope_id, state);
CREATE INDEX ON memory_items USING gin (tsv);
CREATE TABLE memory_embeddings (
  item_id uuid PRIMARY KEY REFERENCES memory_items ON DELETE CASCADE, owner_id uuid NOT NULL,
  model text NOT NULL, embedding vector(1024) NOT NULL
);
CREATE INDEX ON memory_embeddings USING hnsw (embedding vector_cosine_ops);
CREATE TABLE record_schemas (type text, version int, json_schema jsonb NOT NULL, summary_template text, plugin text, PRIMARY KEY (type, version));
CREATE TABLE records (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  scope_id text NOT NULL REFERENCES scopes, type text NOT NULL, schema_version int NOT NULL,
  body jsonb NOT NULL, version int NOT NULL DEFAULT 1, created_by text, updated_by text
);
CREATE INDEX ON records (owner_id, scope_id, type, updated_at DESC);
CREATE TABLE record_versions (record_id uuid REFERENCES records ON DELETE CASCADE, version int, body jsonb NOT NULL, actor text, PRIMARY KEY (record_id, version));
CREATE TABLE record_links (owner_id uuid NOT NULL, src_id uuid NOT NULL, rel text NOT NULL, dst_id uuid NOT NULL, PRIMARY KEY (src_id, rel, dst_id));
CREATE INDEX ON record_links (owner_id, dst_id);
CREATE TABLE events (
  id bigint GENERATED ALWAYS AS IDENTITY, ts timestamptz NOT NULL DEFAULT now(),
  owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, scope_id text, actor jsonb NOT NULL,
  type text NOT NULL, payload jsonb NOT NULL, trust trust_level NOT NULL DEFAULT 'internal',
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);                -- monthly partitions, old ones compacted to object storage
CREATE INDEX ON events (owner_id, scope_id, id);
CREATE INDEX ON events USING brin (ts);
CREATE TABLE event_cursors (consumer text PRIMARY KEY, last_event_id bigint NOT NULL);   -- outbox dispatch
CREATE TABLE refs (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  target_kind text NOT NULL, target_id text NOT NULL, version text NOT NULL DEFAULT 'live',
  selector jsonb, excerpt text, excerpt_hash bytea, purpose text NOT NULL, created_by text
);
CREATE INDEX ON refs (owner_id, target_kind, target_id);     -- backlinks
CREATE TABLE pins (owner_id uuid NOT NULL, scope_id text REFERENCES scopes, ref_id uuid REFERENCES refs, pinned_by text, PRIMARY KEY (scope_id, ref_id));
```

### 0005 Bots, work and automation

```sql
CREATE TABLE bots (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  name text NOT NULL, role text NOT NULL, home_device uuid REFERENCES devices,
  allowed_devices uuid[] NOT NULL DEFAULT '{}', projects text[] NOT NULL DEFAULT '{}',
  publishes text[] NOT NULL DEFAULT '{}', sidebar jsonb, permission_mode jsonb NOT NULL,
  notify jsonb, chat_access jsonb, model_profiles jsonb, max_concurrent_runs int NOT NULL DEFAULT 3,
  runtime jsonb                         -- external agents (Module 10)
);
CREATE TABLE tasks (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, scope_id text REFERENCES scopes,
  bot_id uuid REFERENCES bots, title text NOT NULL, title_locked boolean NOT NULL DEFAULT false,
  title_history jsonb NOT NULL DEFAULT '[]', description text, origin_ref uuid REFERENCES refs,
  status text NOT NULL, waiting_on text, progress jsonb, priority int NOT NULL DEFAULT 0,
  parent_id uuid REFERENCES tasks, depends_on uuid[] NOT NULL DEFAULT '{}', placement jsonb, thread_id uuid
);
CREATE INDEX ON tasks (owner_id, status, updated_at DESC);
CREATE INDEX ON tasks (owner_id, bot_id, status);
CREATE TABLE runs (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL, task_id uuid REFERENCES tasks, bot_id uuid REFERENCES bots,
  device_id uuid REFERENCES devices, lease_epoch bigint NOT NULL DEFAULT 0, lease_expires_at timestamptz,
  status text NOT NULL, checkpoint jsonb, started_at timestamptz, ended_at timestamptz, usage jsonb
);
CREATE INDEX ON runs (owner_id, status);
CREATE TABLE triggers (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, scope_id text,
  created_by text NOT NULL,             -- user:<id> | bot:<id>
  condition jsonb NOT NULL, action jsonb NOT NULL, resume_note jsonb, wake_budget int,
  enabled boolean NOT NULL DEFAULT true, expires_at timestamptz, next_fire_at timestamptz, last_result jsonb
);
CREATE INDEX ON triggers (next_fire_at) WHERE enabled;
CREATE TABLE workflows (id uuid, version int, owner_id uuid NOT NULL, scope_id text, graph jsonb NOT NULL, stop_conditions jsonb, PRIMARY KEY (id, version));
CREATE TABLE workflow_runs (id uuid PRIMARY KEY, owner_id uuid NOT NULL, workflow_id uuid, workflow_version int, state jsonb NOT NULL, status text NOT NULL, timers jsonb);
CREATE TABLE approvals (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL, run_id uuid REFERENCES runs, action_class text NOT NULL,
  granularity text NOT NULL CHECK (granularity IN ('action','batch','plan')), payload jsonb NOT NULL,
  tainted_by jsonb, status text NOT NULL, default_action text, deadline timestamptz,
  decided_by text, decided_via text, reply_text text
);
CREATE TABLE jobs (                    -- internal durable queue (Module 29)
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, lane text NOT NULL, kind text NOT NULL,
  owner_id uuid, payload jsonb NOT NULL, priority int NOT NULL DEFAULT 0, run_after timestamptz NOT NULL DEFAULT now(),
  attempts int NOT NULL DEFAULT 0, idempotency_key text UNIQUE, locked_until timestamptz
);
CREATE INDEX ON jobs (lane, run_after, priority DESC);
```

### 0006 Conversations, files and library

```sql
CREATE TABLE conversations (id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, scope_id text, kind text NOT NULL, participants jsonb NOT NULL, off_the_record boolean NOT NULL DEFAULT false, summary_settings jsonb);
CREATE TABLE threads (id uuid PRIMARY KEY, owner_id uuid NOT NULL, conversation_id uuid REFERENCES conversations, kind text NOT NULL, task_id uuid REFERENCES tasks, title text, archived boolean NOT NULL DEFAULT false);
CREATE TABLE messages (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL, thread_id uuid REFERENCES threads, author text NOT NULL,
  text text NOT NULL, refs uuid[] NOT NULL DEFAULT '{}', run_id uuid, reply_to uuid, trust trust_level NOT NULL
);
CREATE INDEX ON messages (owner_id, thread_id, id);
CREATE TABLE summaries (id uuid PRIMARY KEY, owner_id uuid NOT NULL, thread_id uuid REFERENCES threads, kind text NOT NULL, text text NOT NULL, through_message uuid, model text);
CREATE TABLE blobs (hash bytea PRIMARY KEY, size bigint NOT NULL, media_type text, storage_key text NOT NULL);   -- BLAKE3, deduplicated, no owner (access via items)
CREATE TABLE library_items (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, scope_id text,
  type text NOT NULL, title text, summary text, tags text[] NOT NULL DEFAULT '{}',
  mode text NOT NULL CHECK (mode IN ('stored','linked')), blob_hash bytea REFERENCES blobs, location jsonb,
  source_ref uuid REFERENCES refs, previous_id uuid REFERENCES library_items, trust trust_level NOT NULL,
  retention jsonb, tsv tsvector
);
CREATE INDEX ON library_items (owner_id, scope_id, updated_at DESC);
CREATE INDEX ON library_items USING gin (tsv);
CREATE TABLE file_versions (id uuid PRIMARY KEY, owner_id uuid NOT NULL, device_id uuid, path text, library_item_id uuid, hash bytea NOT NULL, editor text NOT NULL);
CREATE TABLE comments (
  id uuid PRIMARY KEY, owner_id uuid NOT NULL, anchor_ref uuid REFERENCES refs, kind text NOT NULL,
  body text NOT NULL, replacement text, status text NOT NULL, parent_id uuid REFERENCES comments, task_id uuid
);
CREATE TABLE transfers (id uuid PRIMARY KEY, owner_id uuid NOT NULL, blob_hash bytea NOT NULL, from_device uuid, to_device uuid, path text, chunks_done int[] NOT NULL DEFAULT '{}', status text NOT NULL);
```

### 0007 Providers and usage

```sql
CREATE TABLE provider_accounts (
  id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  adapter text NOT NULL, label text, base_url text, credential_enc bytea NOT NULL, dek_wrapped bytea NOT NULL,
  allowed jsonb, status text NOT NULL, last_checked_at timestamptz
);
CREATE TABLE models (provider text, model text, info jsonb NOT NULL, prices jsonb NOT NULL, refreshed_at timestamptz, PRIMARY KEY (provider, model));
CREATE TABLE model_enablement (owner_id uuid, account_id uuid REFERENCES provider_accounts, model text, enabled boolean NOT NULL, PRIMARY KEY (account_id, model));
CREATE TABLE usage_records (
  id bigint GENERATED ALWAYS AS IDENTITY, ts timestamptz NOT NULL DEFAULT now(), owner_id uuid NOT NULL,
  account_id uuid NOT NULL, model text NOT NULL, bot_id uuid, scope_id text, task_id uuid,
  input_tokens int, cached_tokens int, output_tokens int, reasoning_tokens int,
  cost_estimate numeric(12,6), currency text, rate_period text, provider_cost numeric(12,6),
  latency_ms int, outcome text, PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);
CREATE INDEX ON usage_records (owner_id, ts);
CREATE TABLE usage_hourly (owner_id uuid, account_id uuid, model text, bot_id uuid, hour timestamptz, tokens bigint, cost numeric(14,6), requests int, PRIMARY KEY (owner_id, account_id, model, bot_id, hour));
CREATE TABLE quota_windows (
  account_id uuid REFERENCES provider_accounts, owner_id uuid NOT NULL, kind text NOT NULL,
  limit_value numeric, used_value numeric, unit text NOT NULL, resets_at timestamptz,
  source text NOT NULL CHECK (source IN ('provider','mantle','user')), status text NOT NULL, observed_at timestamptz NOT NULL,
  PRIMARY KEY (account_id, kind, source)
);
CREATE TABLE usage_limits (id uuid PRIMARY KEY, owner_id uuid NOT NULL, target jsonb NOT NULL, period text NOT NULL, amount numeric NOT NULL, unit text NOT NULL, action text NOT NULL);
```

### 0008 Platform

```sql
CREATE TABLE notifications (id uuid PRIMARY KEY, owner_id uuid NOT NULL, kind text NOT NULL, priority int NOT NULL, tier text NOT NULL, source jsonb, deadline timestamptz, sent jsonb NOT NULL DEFAULT '[]', seen_at timestamptz, digest_date date);
CREATE INDEX ON notifications (owner_id, seen_at, priority DESC);
CREATE TABLE action_log (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, owner_id uuid NOT NULL, actor text NOT NULL, run_id uuid, action_class text NOT NULL, targets uuid[] NOT NULL, before jsonb, after jsonb, reversibility text NOT NULL, undone_by bigint);
CREATE INDEX ON action_log (owner_id, run_id);
CREATE TABLE templates (id uuid, version int, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, kind text NOT NULL, name text NOT NULL, parameters jsonb, body text NOT NULL, includes uuid[], PRIMARY KEY (id, version));
CREATE TABLE import_jobs (id uuid PRIMARY KEY, owner_id uuid NOT NULL, platform text NOT NULL, bundle_blobs bytea[] NOT NULL DEFAULT '{}', mapping jsonb, stage text NOT NULL, counts jsonb, estimate jsonb, status text NOT NULL);
CREATE TABLE plugin_installs (owner_kind owner_kind, owner_id uuid, plugin text, version text NOT NULL, tier text NOT NULL, permissions jsonb NOT NULL, enabled boolean NOT NULL, PRIMARY KEY (owner_id, plugin));
CREATE TABLE backup_destinations (id uuid PRIMARY KEY, owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL, kind text NOT NULL, target jsonb NOT NULL, schedule text NOT NULL, retention jsonb NOT NULL, last_complete_at timestamptz);
CREATE TABLE backup_runs (id uuid PRIMARY KEY, destination_id uuid REFERENCES backup_destinations, kind text NOT NULL, status text NOT NULL, bytes bigint, drill_result jsonb);
```

### Row-level security

Every table with `owner_id` gets the same policy, created by a migration helper so no table can be forgotten (the isolation suite also checks that every table has RLS enabled):

```sql
ALTER TABLE memory_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_items FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON memory_items USING (mantle_can_read(owner_kind, owner_id))
  WITH CHECK (mantle_can_read(owner_kind, owner_id));

-- devices and their runs and ads are also visible to holders of a live grant
CREATE POLICY guest ON devices FOR SELECT USING (EXISTS (
  SELECT 1 FROM device_grants g WHERE g.device_id = devices.id
    AND g.grantee_id = current_setting('mantle.user_id', true)::uuid
    AND g.revoked_at IS NULL AND (g.ends_at IS NULL OR g.ends_at > now())));
```

The application connects as a role without `BYPASSRLS`; migrations and backups use a separate owner role. Guests see only the device row and their own runs on it; the permission engine checks each action against the grant's `permissions`.

### Data from Octopus

No dual-write. During M3, the Octopus import recipe reads the old database for each user and produces an import bundle:

| Octopus source | Becomes |
| --- | --- |
| `users`, `user_policies` | `users` (password reset required on first login), settings |
| Experts and expert store | `bots` with role templates, confirmed by the user |
| `threads`, `thread_messages` | `conversations`, `threads`, `messages` (archived, searchable) plus episode summaries |
| Per-agent memory (`octop-memory`) | `memory_items` candidates with source refs, through review |
| `task_boards.payload` | `tasks` |
| `knowledge` bases | `library_items` |
| Devices | Re-enrolled with tokens; old device ids recorded in `inventory` for reference |
| Workflow graphs | `workflows` |
