# Mantle — system architecture specification

Status: approved for implementation (2026-12-08). This is the architecture view of [`design/technical-design.md`](design/technical-design.md) (30 modules, ~2,800 lines). Where a section here is a summary, the module named in it holds the full design. Database DDL: [`design/database-schema.md`](design/database-schema.md). API: [`design/api-reference.md`](design/api-reference.md).

## 1. Layers

The system has five layers, plus plugins that extend all of them. The personal substrate is the only layer that holds durable state; everything else is either stateless or replaceable.

```mermaid
flowchart TB
  subgraph C[Clients]
    web[Web workspace] --- phone[Mobile web / PWA] --- cli[mantle CLI] --- ext[MCP / ACP clients, external apps]
  end
  subgraph G[1 · Access gateway]
    http["/v1 HTTP"] --- ws[WebSocket hub] --- mcp[MCP server] --- acp[ACP]
  end
  subgraph R[2 · Agent runtime]
    bots[Bots and supervisor] --- router[Model gateway / router] --- auto[Triggers, workflows, approvals]
  end
  subgraph X[3 · Context compiler and distiller]
    comp[Working-set compiler] --- dist[Distiller and memory lifecycle]
  end
  subgraph S[4 · Personal substrate — only durable state]
    scopes[Scopes] --- mem[Memory items] --- rec[Typed records] --- ev[Event log] --- refs[Refs and blobs]
  end
  subgraph F[5 · Capability fabric]
    dev1[Laptop] --- dev2[Workstation] --- dev3[GPU server via relay] --- srv[Always-on server]
  end
  P[[Plugins: schemas, tools, workflows, panels, ingestion, permissions]]
  C --> G --> R --> X --> S
  R --> F
  F -- events, artifacts --> S
  P -.extends.-> G & R & X & S & F
```

Clients reach the system only through the access gateway. Agents never store state of their own: they read a compiled working set from the substrate and write results back. Devices sit at the bottom as capabilities the runtime schedules work onto.

### Principles

1. **The substrate is the source of truth.** A fact that exists only in a chat transcript is a bug. Anything worth keeping is written as a record or a memory item, with a link to where it came from.
2. **Context is compiled, not accumulated.** Each session starts from a fresh working set built for its scope, within a token budget. Threads are kept as history, not replayed whole.
3. **Records before prose.** Structured work (runs, metrics, papers, tasks) is stored as typed records. A UI or tool reads records directly; a model is called only when reasoning is needed.
4. **Agents by domain, devices by capability.** An agent owns a domain's knowledge; a device offers capabilities with policies. Binding is resolved per task, not fixed per agent.
5. **One access path.** Every client, including the built-in dashboard, uses the same gateway and the same scoped tokens. No private back doors for first-party code.
6. **Plugins are vertical.** A plugin ships record schemas, tools, workflows, panels, ingestion jobs and permission scopes together, declared in one manifest.
7. **Open formats.** The substrate exports to plain files (JSON Lines for records and events, Markdown for knowledge) that another system can read without Octopus.

### Module map

| # | Module | Milestone |
| --- | --- | --- |
| 1–2 | Substrate; context compiler and distiller | M2, M3 |
| 3–4 | Agent runtime; capability fabric | M2, M1 |
| 5–6 | Plugin system; access gateway | M7 |
| 7 | Workspace UI and layout | M4 |
| 8–9 | Bots, placement and permissions; triggers and workflows | M2, M5 |
| 10–12 | External agents; private networks; offline and sync | M6 |
| 13–14 | Prompt injection and trust; memory quality | M3 |
| 15–17 | Versioning; backup and export; plugin SDK | M7 |
| 18 | Context for woken bots | M5 |
| 19–21 | Files and documents; conversations; task and trigger panels | M4, M2, M5 |
| 22–24 | Asynchronous interaction; file transfer; library | M2, M6, M4 |
| 25 | Cross-cutting: references, search, attention, undo, handoff, templates, presence, mobile | M2–M4 |
| 26–28 | Accounts and enrollment; model providers; knowledge import | M1, M2, M3 |
| 29–30 | Performance; testing | From M0 |

## 2. Tenancy and scopes

Every component is designed for four ownership levels — global (instance), user (tenant), agent and device — with work scopes (domain → project → task) nested in a user or group. The user is a hard isolation boundary enforced in two places: the repository layer sets `mantle.user_id` / `mantle.group_ids` per transaction from a `TenantContext`, and PostgreSQL row-level security (`mantle_can_read`) filters every table. Devices are private; another user reaches one only through a `device_grant` created by redeeming a per-device invitation.

```mermaid
flowchart TB
  global["global (instance admin): providers, plugin code, templates, default policies"]
  global --> u1["user:alice — hard isolation boundary"]
  global --> u2["user:bob"]
  global --> g1["group:lab — members with roles"]
  u1 --> d1["domain:research"] --> p1["project:3dssg"] --> t1["task:edge-pool-v2"]
  u1 --> a1["agent: Grok Bot (own notes)"]
  u1 --> dv1["device: GPU server (private)"]
  g1 --> gp["project shared by the group"]
  dv1 -. "explicit invitation → device_grant" .-> u2
  u1 -. membership .-> g1
  u2 -. membership .-> g1
```

## 3. Runtime topology

### Processes

| Process | Role |
| --- | --- |
| `mantle-server` | Gateway, substrate, compiler, runtime, fabric controller, model gateway, real-time hub, plugin host (one async process) |
| `mantle-worker` (one or more) | Distillation, embeddings, imports, previews and conversions, backups, scheduled jobs |
| PostgreSQL 16 or later | With pgvector and a Chinese full-text tokenizer (zhparser or pg\_bigm) |
| Object storage | Local disk or S3-compatible, for blobs, library items, exports and backups |
| Reverse proxy | Caddy, nginx or a Cloudflare tunnel, for TLS, HTTP/2 and WebSocket upgrades |
| Office editor (optional) | OnlyOffice Docs or Collabora Online, reached over WOPI (Module 19) |

```mermaid
flowchart LR
  browser[Browsers / phones] -->|HTTPS, WS| proxy[Reverse proxy]
  mcpc[MCP clients] -->|Streamable HTTP + token| proxy
  proxy --> server[mantle-server: gateway, substrate, compiler, runtime, fabric controller, model gateway, realtime hub, plugin host]
  server <--> pg[(PostgreSQL 16 + pgvector + zh tokenizer)]
  worker[mantle-worker ×N: distill, embed, import, previews, backups, timers] <--> pg
  server & worker <--> obj[(Object storage: blobs, library, exports, backups)]
  dev1[Device client] -->|outbound mTLS WS, MessagePack v4| server
  dev2[Device behind relay] -->|via gateway device| dev1
  server -->|HTTPS| prov[Model providers: OpenAI-compatible, DeepSeek, OpenCode Go]
  server -.WOPI.-> office[Office editor optional]
```

### Network

- Devices connect outbound over TLS with mutual authentication; no inbound ports are needed. Relays and direct transfers follow Modules 11 and 23.
- Browsers and phones reach the server through the proxy.
- MCP clients connect over Streamable HTTP with a token; the `mantle` CLI also offers a local stdio MCP server.

### Service boundaries (Module 29)

- **A modular monolith:** one async Python service (asyncio with uvloop) holding the gateway, substrate, compiler, runtime, fabric controller, model gateway and real-time hub, with strict package boundaries (implementation strategy).
- **Worker processes** from the same image for background work: distillation, embeddings, imports, document conversion, previews, backups.
- **Separate containers** only where a component is foreign or heavy: PostgreSQL, the optional office editor (Module 19).
- **Not used at first:** no Redis, message broker or search cluster. Each has a documented trigger for adding it, such as event fan-out across several app processes exceeding what PostgreSQL notifications handle comfortably.

### Jobs, timers and events

- **One durable job queue in PostgreSQL** (`SELECT … FOR UPDATE SKIP LOCKED`), with an interactive lane for latency-sensitive work and a background lane for throughput, priorities, per-user fairness, retries with backoff and idempotency keys.
- **Workflow timers and trigger schedules** live in the same database and are evaluated by a timer wheel, not by scanning tables.
- **Deferrable background work** waits for off-peak provider hours or idle devices (Module 27).

- **Outbox pattern:** an event is written in the same transaction as the change, and a dispatcher delivers it from the outbox using `NOTIFY` plus cursors. Delivery is at least once and handlers are idempotent.
- **One multiplexed WebSocket per browser tab or device,** with channels for conversations, runs, presence, notifications and device control. Clients subscribe by scope and receive deltas, not whole objects.
- **Flow control:** progress updates are coalesced (at most about 10 per second per stream), and intermediate progress frames are dropped under backpressure while final states are always delivered.
- **Reconnects resume** from the last cursor without reloading. Heartbeat every 25 seconds; compression on.
- **The device protocol (v4)** uses compact binary frames (MessagePack) and batches telemetry as deltas every few seconds. Bulk data goes through the transfer service (Module 23), never through the control connection.

## 4. Code structure

### Package layout

```
src/mantle/
  core/        # config, ids, clock (injectable), errors, tenancy context
  auth/        # Module 26: accounts, sessions, tokens, slider check
  substrate/   # Module 1: scopes, memory, records, events, refs
  context/     # Modules 2, 14, 18: compiler, distiller, lifecycle, wake packets
  trust/       # Module 13: provenance, taint, quarantined readers
  runtime/     # Modules 3, 8, 22: bots, supervisor, runs, placement
  automation/  # Modules 9, 21: triggers, workflows, approvals
  models/      # Module 27: model gateway, provider adapters, usage
  fabric/      # Modules 4, 10, 11, 12, 23: devices, capabilities, agents, relays, sync, transfers
  files/       # Modules 19, 24: file service, documents, comments, library
  convo/       # Module 20: conversations, threads, summaries
  attention/   # 25.3: notifications, digest, channels
  plugins/     # Modules 5, 17: manifest v2, sandbox host, SDK bridge
  importer/    # Module 28: import pipeline
  ops/         # Modules 15, 16: upgrades, backups
  gateway/     # Module 6: /v1 HTTP, WebSocket hub, MCP, ACP
clients/web/   # React app (workspace shell, panels, mobile views)
device/        # device client and mantle CLI
skills/knowledge-import/
bench/  sim/   # Modules 29 and 30
```

### Boundary rules

- `core` imports nothing; `substrate` imports only `core`; every other package depends on `substrate` through its `Protocol`; `gateway` is the only package that imports all others. Enforced with import-linter in CI.
- Every package exposes a `Protocol` interface and an in-memory fake used by contract tests (Module 30).
- New code never imports the old `api/` routers. Old code that remains during the transition may call new packages, never the reverse.

### Technology choices

| Concern | Choice |
| --- | --- |
| Server runtime | Python 3.12+, asyncio with uvloop, FastAPI for HTTP, a native WebSocket hub |
| Database | PostgreSQL 16+ with pgvector and a Chinese tokenizer; asyncpg on hot paths, SQLAlchemy Core elsewhere; migrations with Alembic |
| Jobs and timers | PostgreSQL queue with `SKIP LOCKED`; timer wheel in the worker |
| Events | Transactional outbox, `LISTEN`/`NOTIFY` |
| Schemas | JSON Schema for record types; Pydantic v2 for core types; OpenAPI-generated TypeScript and Python clients |
| Collaboration | Yjs for collaborative text; WOPI for the office editor |
| Device protocol | WebSocket with MessagePack frames, mutual TLS |
| Front end | React, TypeScript, Vite, TanStack Query and Virtual, a small normalized store for live entities |
| Device client | Python, packaged per platform; transfer engine isolated so it can move to a compiled language if benchmarks require |
| Quality gates | Ruff, strict mypy, ESLint, the Module 30 suites, Module 29 budgets, CodeQL |

## 5. Data model



This section is the canonical list of entities. Every table carries `owner_kind` and `owner_id` (the tenancy key, Module 1) plus `created_at` and `updated_at`; every change appends an event. Plugin types such as Experiment and Paper are records with a registered schema, not new tables. The full DDL is in the Database schema tab.

```mermaid
erDiagram
  USER ||--o{ LOGIN_SESSION : has
  USER ||--o{ DEVICE : owns
  USER ||--o{ PROVIDER_ACCOUNT : holds
  USER ||--o{ SCOPE : roots
  GROUP ||--o{ GROUP_MEMBER : has
  DEVICE ||--o{ CAPABILITY_AD : advertises
  DEVICE ||--o{ DEVICE_GRANT : shared_by
  DEVICE ||--o{ DEVICE_LINK : connects
  SCOPE ||--o{ MEMORY_ITEM : holds
  SCOPE ||--o{ RECORD : holds
  SCOPE ||--o{ CONVERSATION : holds
  SCOPE ||--o{ LIBRARY_ITEM : holds
  BOT ||--o{ RUN : executes
  BOT ||--o{ TRIGGER : owns
  TASK ||--o{ RUN : has
  CONVERSATION ||--o{ THREAD : has
  THREAD ||--o{ MESSAGE : has
  REF }o--|| MESSAGE : may_target
  RUN ||--o{ USAGE_RECORD : costs
  PROVIDER_ACCOUNT ||--o{ QUOTA_WINDOW : reports
  RUN ||--o{ ACTION_LOG : records
```

#### Entity catalog

| Domain | Entity | Key fields | Module |
| --- | --- | --- | --- |
| Identity | `User` | username, email, email\_verified, password\_hash (Argon2id), role (`admin`, `member`), status, second-factor settings | 26 |
| Identity | `LoginSession` | id hash, user, user agent, approximate location, created, last\_seen, expires, step\_up\_at, revoked\_at | 26 |
| Identity | `Credential` | user, kind (`totp`, `passkey`, `recovery_code`), public data, last\_used | 26 |
| Identity | `AccessToken` and `Grant` | holder (user, plugin, app, bot run), kind (personal, agent session, plugin), hashed secret, expires, revoked; grant = scope pattern, operations, confirm policy | 6, 26 |
| Identity | `Group`, `GroupMember` | name; member role `owner`, `editor`, `viewer` | Scope section |
| Devices | `Device` | owner, name, inventory (JSON, Module 26), certificate fingerprint, status, last\_seen, home of bots | 4, 26 |
| Devices | `DeviceEnrollmentToken` | owner, token hash, expires, used\_at, suggested name and labels | 26 |
| Devices | `CapabilityAd` | device, capability, version, attributes, policy, health | 4 |
| Devices | `DeviceInvitation`, `DeviceGrant` | device, permissions, code hash, expiry, uses, confirmation; grantee, starts, ends, revoked | Scope section |
| Devices | `DeviceLink` | from, to, kind (`upstream`, `relay`, `ssh`, `overlay`), latency, bandwidth, metered, policy | 11 |
| Substrate | `Scope` | id path, kind, parent, title, status, settings | 1 |
| Substrate | `MemoryItem` | scope, kind, text, state, trust, confidence, valid\_from, valid\_to, supersedes, sources (`Ref`s), import\_job, created\_by | 2, 13, 14 |
| Substrate | `Record`, `RecordLink`, `RecordSchema` | type, scope, schema\_version, body, version; link src, rel, dst | 1 |
| Substrate | `Event` | id (feed cursor), ts, scope, actor, type, payload (redacted), trust | 1 |
| Bots | `Bot` | role template, home\_device, allowed\_devices, projects, publishes, sidebar, permission\_mode, notify, chat\_access, model profiles, concurrency, `runtime` (external agents) | 8, 10, 27 |
| Work | `Task` | title (bot-maintained, lockable), description, origin `Ref`, status, waiting\_on, progress, priority, parent, depends\_on, outputs, placement descriptor | 21, 22 |
| Work | `Run` | task, bot, device, lease epoch, status, checkpoints, timings, usage summary | 4, 8, 12 |
| Automation | `Trigger` | when, then, scope, owner (user or bot), enabled, expires, resume\_note, wake budget, last result | 9, 18 |
| Automation | `Workflow`, `WorkflowRun` | versioned graph, node policies, stop conditions; run state per node, timers | 9 |
| Automation | `Approval` | action, class, requester, plan or batch, status, decided\_by, channel, natural-language reply | 8, 9 |
| Conversations | `Conversation`, `Thread`, `Message` | scope, participants, off\_the\_record, summary settings; thread kind (`main`, `task`, `comment`); message author, text, refs, run | 20, 22 |
| Conversations | `Summary` | thread, kind (`rolling`, `checkpoint`), text, covers up to message, model | 20 |
| Cross-cutting | `Ref` | target\_kind, target\_id, version or `live`, selector, excerpt and hash, purpose | 25.1 |
| Cross-cutting | `Comment` | `Ref` anchor, kind (`note`, `feedback`, `suggestion`, `task`), body, replacement, status, thread | 19 |
| Cross-cutting | `Pin` | scope, `Ref`, pinned\_by | 19 |
| Cross-cutting | `ActionLog` | actor, run, action class, targets, before and after or diff, reversibility, undone\_by | 25.4 |
| Cross-cutting | `Template` | kind, scope, version, parameters, body, includes | 25.6 |
| Cross-cutting | `Notification` | kind, priority, tier, source, deadline, channels sent, seen\_at, digest | 25.3 |
| Files | `Blob` | BLAKE3 hash, size, media type, storage location | 23, 24 |
| Files | `LibraryItem` | scope, type, title, summary, tags, stored or linked, blob or location, source `Ref`, version chain, trust, retention | 24 |
| Files | `FileVersion` | device path or library item, hash, editor (user or bot), created | 19, 25.4 |
| Files | `Transfer` | blob, from, to, path used, chunks done, status, token | 23 |
| Providers | `ProviderAccount` | owner (user or instance), adapter, encrypted credential, allowed bots and projects, status | 27 |
| Providers | `ModelInfo` | provider, model id, context window, capabilities, prices with effective dates, enabled | 27 |
| Providers | `UsageRecord` | account, model, user, bot, project, task, tokens by type, cost estimate, rate period, latency, outcome | 27 |
| Providers | `QuotaWindow` | account, kind, limit, used, unit, resets\_at, source, status | 27 |
| Providers | `UsageLimit` | target (bot, project, workflow, provider, model), period, amount, unit, action | 27 |
| Platform | `ImportJob` | source platform, bundle blobs, mapping, stage, counts, estimate, status | 28 |
| Platform | `PluginInstall` | plugin, version, tier, permissions approved, enabled | 17 |
| Platform | `BackupDestination`, `BackupRun` | kind, target, schedule, retention, last complete; run status, drill result | 16 |

#### Shared enumerations

| Name | Values |
| --- | --- |
| Trust level | `trusted`, `internal`, `untrusted` (Module 13) |
| Memory kind | `decision`, `preference`, `fact`, `status`, `claim`, `episode`, `insight`, `question`, `note` (Module 14) |
| Memory state | `candidate`, `active`, `superseded`, `expired`, `retracted`, `archived` |
| Task and run status | `queued`, `running`, `waiting` (with `waiting_on`: `approval`, `user`, `event`, `device`, `connectivity`, `dependency`), `paused`, `succeeded`, `failed`, `cancelled`, `lost` |
| Action class | See the security section |
| Reversibility | `reversible`, `compensable`, `irreversible` (25.4) |
| Notification tier | `interrupt`, `next_look`, `digest`, `log` (25.3) |

## 6. Module interactions



Six flows exercise every module. Modules call each other only through their interfaces; nothing above the substrate touches its tables; cross-module notifications go through the event outbox (Module 29); long operations return handles plus event streams, so no module ever blocks on a device or a model.

#### Flow A: a new device joins

1. The user creates an enrollment token in step-up mode (Module 26) and sends the install command to the machine.
2. The device client generates its key pair, collects the inventory and calls `/v1/devices/enroll`.
3. The server creates the `Device`, issues a certificate, derives `CapabilityAd`s from the inventory (Module 4) and appends `device.enrolled`.
4. The device opens its WebSocket (protocol v4); the owner gets a notification; placement (Module 8) can now use it. If the machine sits behind another device, the gateway relays its connection (Module 11).

#### Flow B: a message while the bot is busy

1. The user sends a message in a project chat. The gateway stores it and acknowledges at once (Module 29).
2. The bot's supervisor (Module 22) routes it: reply to a task's message, new task, steering, status question or control. If uncertain, it asks with one-tap choices.
3. A new task becomes a `Task` and a `Run`; the runtime asks the compiler (Module 2) for a working set, using refs from the message (25.1).
4. The model gateway (Module 27) chooses a model by profile and quota, streams tokens back, and writes a `UsageRecord`.
5. Actions go through the permission check (security section): automatic, asked, or denied. Asked actions become approvals delivered by the attention rules (25.3).

#### Flow C: an idea becomes a GPU run and then knowledge

1. In the paper reader, the user comments on a passage and assigns it to the research bot (Module 19). The comment's `Ref` becomes the task's context.
2. The research bot writes a Hypothesis record and delegates to the experiment runner, which launches a job. Placement picks GPU2 through the workstation relay.
3. The job's `Run` streams progress; the run creates a trigger with a resume note for its completion (Module 18).
4. On `run.completed`, the Experiments plugin's ingestion handler parses metrics into records with no model call; the trigger wakes the runner with a compact wake packet; results go to the library (Module 24).
5. At the end of the task the distiller proposes an insight, linked to the run, under the trust and lifecycle rules (Modules 13 and 14).

#### Flow D: a trigger wakes a bot

```mermaid
sequenceDiagram
  participant EV as Event outbox
  participant TR as Trigger engine
  participant RT as Runtime
  participant CC as Compiler
  participant MG as Model gateway
  participant AT as Attention
  EV->>TR: run.completed (scope 3dssg)
  TR->>TR: match condition, check enabled and limits
  TR->>RT: start run in task thread (resume note)
  RT->>CC: compile wake packet (note, event, live state, changes since)
  CC-->>RT: small working set, assumption check results
  RT->>MG: profile=fast, deferrable=false
  MG-->>RT: reply + usage
  RT->>AT: question for user (priority: blocking)
  AT-->>AT: deliver now, or add to digest when away
```

#### Flow E: another assistant reads and writes context over MCP

The user adds the Mantle MCP server to another assistant with a personal access token granted read access to one project. The assistant calls `get_project_context`; the compiler builds a portable working set within the token's grants. If the token allows `remember`, its notes are stored as untrusted claims for review.

#### Flow F: a device is shared and revoked

The owner creates an invitation with selected permissions; a lab-mate redeems it; the owner confirms. The lab-mate's tasks can now be placed on the device, running in a per-guest sandbox. Revoking stops new actions immediately and checkpoints running work after the grace period. Every step is in both users' audit logs.

#### Lifecycles

| Object | States | Notes |
| --- | --- | --- |
| Agent session | active → idle (30 min without input) → closed → distilled | Idle releases memory; reopening recompiles context, never replays history |
| Task and run | queued → running ⇄ waiting or paused → succeeded, failed or cancelled; running → lost → re-placed | Every transition is an event; leases with epochs prevent double ownership (Module 12) |
| Memory item | candidate → active → superseded, expired or retracted → archived | Candidates come from distillation and imports; confirmed items are never superseded silently (Module 14) |
| Device | enrolled → online ⇄ offline or unreachable → revoked | Unreachable means its gateway is down (Module 11) |
| Device invitation | created → redeemed → confirmed (grant live) → revoked or expired | Codes expire unused after 24 hours by default |
| Import job | created → uploaded → previewed → running → in review → committed → undone (optional) | Resumable at every stage (Module 28) |

## 7. Security and permission model



One server holds a person's knowledge, model keys and remote execution on their devices, so it is a high-value target. Defences are layered so that no single failure gives access.

#### Principals

| Principal | Default rights |
| --- | --- |
| Instance admin | Manage users, groups, provider accounts offered to users, first-party plugins, backups and instance settings; no read access to user data or devices; break-glass access is time-limited, notified and logged |
| User | Everything in their own scopes and on their own devices |
| Group member | Per role in the group's scopes (`viewer`, `editor`, `owner`); never any device access through membership |
| Guest on a device | Exactly the permissions of a live `DeviceGrant`, inside a per-guest sandbox |
| Bot | Acts for one user inside its projects; rights = permission mode ∩ grants ∩ device policy, tightened by the tainted-session rule |
| External agent | Like a bot, plus the agent's own approval mode (Module 10) |
| Plugin | Exactly its approved manifest permissions, out of process (Module 17) |
| External app | Exactly its token grants |
| Device | Its certificate identity; executes only what its local policy allows |

#### Enforcement layers

1. **Gateway:** authenticates the session or token, checks grants for `(scope, operation)`, applies rate limits, writes an access event.
2. **Permission engine:** resolves the action class against the bot's permission mode, the tainted-session rule, usage limits and approvals.
3. **Substrate:** row-level security on `owner_id` in PostgreSQL for every table, behind the repository's tenant filter.
4. **Device:** local policy is authoritative; guest work runs in a separate OS account or container; owner-mode native execution needs local consent.
5. **Sandbox:** plugins and panels run isolated and reach data only through the scoped API and the message bridge.

#### Action classes

The canonical list used by permission modes, approvals, the action log and undo:

| Class | Covers | Default in "Ask for risky" |
| --- | --- | --- |
| `read` | Reading scopes, records, files the bot may see | Allow |
| `record.write` | Creating and editing records | Allow |
| `memory.write` | Writing memory items | Allow (shared memory as fact asks when tainted) |
| `files.write` | Editing files on devices or in the library | Allow inside the task's isolation; ask elsewhere |
| `device.exec` | Running commands | Ask |
| `job.launch` | Starting long jobs | Ask |
| `job.move` | Handing a run to another device | Allow |
| `trigger.create` | Bots creating triggers | Allow (asks when tainted) |
| `agent.elevate` | Raising an external agent's approval mode for a task | Ask |
| `external.send` | Messages, emails, pull requests, anything leaving Mantle | Ask |
| `spend` | Paid calls past a limit, purchases | Ask |
| `delete` | Deleting data | Ask |
| `share.outside_project` | Moving content across project boundaries | Ask |
| `device.share` | Creating device invitations (users only) | Step-up |

#### Rules

- **Tainted sessions:** while untrusted content is in a bot's context, every high-risk class asks the user, whatever the mode (Module 13).
- **Irreversible actions** are marked before they run and always count as risky (25.4).
- **Placement never falls back to the server's own process:** a task runs only on a device that advertises the capability and is owned or granted (Modules 4 and 8).
- **Secrets:** provider keys use envelope encryption and are used only inside the model gateway; device and agent credentials never leave their devices; the event writer redacts secrets.
- **Transport:** TLS everywhere outside a private network; devices use mutual TLS; relays carry end-to-end encrypted frames.
- **Updates:** device clients and plugins are signed and verified against pinned keys (Modules 15 and 17).
- **Audit:** every access decision, action, approval and device operation is an event; users can review and export their own audit log.

#### Threats and where they are handled

| Threat | Handled in |
| --- | --- |
| Credential stuffing, brute force, bots signing up | Module 26 (throttling, lockout, slider check, second factors) |
| Session theft, CSRF | Module 26 (cookie flags, rotation, step-up, CSRF tokens) |
| Cross-tenant data access | Row-level security, isolation test suite (Module 30) |
| Prompt injection | Module 13 (provenance, tainted sessions, quarantined readers) |
| Malicious plugin | Module 17 (sandbox, permissions, trust tiers) |
| Compromised gateway device | Module 11 (end-to-end encryption, relaying as a permission) |
| Stolen device | Certificate revocation (Module 26), local key store |
| Leaked provider key | Envelope encryption, masking, rotation (Module 27) |
| Data loss | Module 16 (point-in-time recovery, off-site copies, drills) |

## 8. Failure handling and error contract

### Failure modes

| Failure | Behaviour |
| --- | --- |
| Provider down, rate-limited or quota exhausted | Failover to the next binding with the same capabilities (Module 27); the reply shows which model answered |
| User usage limit reached | The limit's action: warn, ask, pause or switch binding |
| No internet on a device | Inference-dependent work waits for connectivity and resumes on its own (Module 12) |
| Device or gateway offline | Runs keep going locally; placement re-places movable work; the UI distinguishes offline from unreachable |
| Server or database down | Devices continue jobs and buffer events in their outbox; writes return 503; clients resume from their cursor |
| Embedding service unavailable | Recall falls back to full-text; items queue for embedding |
| Compiler over budget or slow | Slots past their deadline are dropped and logged; minimal working set as the floor |
| Plugin crashes | Disabled after repeated failures, marked degraded; others unaffected |
| Agent adapter broken by an update | Bot degraded, adapter pinned back, user notified (Module 15) |
| Cross-tenant access attempt | Rejected by row-level security, logged, admin alerted if repeated |

### Error contract

All API errors share one shape: `{"error": {"code": "…", "message": "…", "details": {}, "request_id": "…"}}`. Every mutating endpoint accepts an `Idempotency-Key` header, so retries are always safe. Codes are listed in the API reference tab.

## Development plan

### Milestones

| Milestone | Builds | Exit gate |
| --- | --- | --- |
| **M0 Foundations** | Package skeleton and boundaries; CI with Module 30 harness, device and provider simulators, `mantle-bench`; base schema with row-level security; module specs | Empty skeleton passes the isolation suite and benchmark pipeline |
| **M1 Accounts and devices** | Module 26 (registration, slider check, sessions, second factors, tokens); device enrollment by token with inventory; device protocol v4 core; device privacy, invitations and grants; admin | Three real devices enrolled; isolation suite green; API targets met |
| **M2 Conversations and models** | Substrate (Module 1); model gateway with OpenAI-compatible, DeepSeek and OpenCode Go adapters, usage cards and limits (Module 27); bots and supervisor with concurrent runs and routing (Modules 3, 8, 22); conversations and summaries (Module 20); references (25.1) | Chat with several bots without blocking; usage figures match provider reports within a set tolerance |
| **M3 Memory and import** | Compiler and distiller (Module 2); lifecycle and evaluation (Module 14); provenance and tainted sessions (Module 13); Knowledge Import Skill with ChatGPT, Claude and Octopus recipes (Module 28); existing Octopus data migrated | Memory evaluation gates pass; prompt tokens per turn at least 30% below the current system with no quality loss; Octopus data imported and reviewed |
| **M4 Workspace and documents** | Layout system (Module 7); files, viewers, editing, comments and the office editor (Module 19); library (Module 24); palette, attention, undo, presence (25.2 to 25.7); mobile views (25.8) | Journeys 5 and 6 pass; front-end targets met |
| **M5 Automation** | Placement and permission modes (Module 8); triggers, workflows and approvals (Module 9); wake packets (Module 18); task and trigger panels (Module 21); notification channels and digest | Journey 2 passes over a simulated week |
| **M6 Device network** | External agents (Module 10); relays and private networks (Module 11); offline operation and sync (Module 12); file transfer (Module 23); guest sandboxes for shared devices | Journeys 1, 3 and 4 pass on the device lab |
| **M7 Platform and release** | Upgrades (Module 15); backups and restore (Module 16); plugin SDK and first-party plugins such as Experiments and Papers (Modules 5 and 17); public API and MCP (Module 6); full security review | Journeys 7 and 8 pass; all Module 29 targets met; restore drill passes; release 1.0 of Mantle |

### Moving from Octopus

- The current Octopus server keeps running unchanged until M3.
- In M3, each user's Octopus data (memory, threads, task boards, experts, knowledge bases) is imported with the Octopus recipe and reviewed; devices re-enroll with tokens and the new client.
- After a trial period with both available, Octopus becomes read-only and is archived with an export.
- Reusable code (device transfers, executor, job reconciliation, workflow graphs, ACP bridge, gateway channels) is moved into the new packages and adapted, not rewritten without reason.
