# Mantle technical design: personal context server, device network and bots

Dec 5, 2026 · @666

## Summary

Mantle (built from the Octopus codebase) is a user-owned personal context server. One self-hosted server keeps each person's knowledge and work as scoped, typed data; connects their devices, including machines on private networks, as a network of capabilities; and runs bots, native ones and existing agents such as Claude Code or Codex, that act on that data and those devices within permissions the user controls. Several users can share a server with hard isolation between them.

The core shift: state that lived in chat threads and in memory keyed by `agent_id` moves into a scoped substrate (profile, knowledge, records, event log); every bot session compiles its context from that substrate; and conversations become a view over the work rather than its container.

### Glossary

| Term | Meaning |
| --- | --- |
| Substrate | The only durable store: scopes, memory, records, events (Module 1) |
| Scope | A node in the tree user → domain → project → task (or under a group) that owns data |
| Bot | A user-facing assistant with one role, its own memory and sidebar (Module 8); stored on an internal agent definition |
| External agent | An agent such as Claude Code running on a device and registered as a bot (Module 10) |
| Task / run | A unit of work the user sees / one execution of it on a device (Modules 21, 22) |
| Agent session | A bot's working context for a thread; distinct from a login session (Module 26) |
| Working set / wake packet | The compiled context for a turn / for a bot woken by a trigger (Modules 2, 18) |
| Device, capability | A machine enrolled by its owner / something it offers, such as a GPU or an agent (Modules 4, 26) |
| Gateway device | A device that relays for another on a private network (Module 11) |
| Model gateway, profile | The server component for all model calls / a named kind of model need (Module 27) |
| Ref | A reference to any item or part of it (25.1) |
| Permission mode, action class | A bot's approval rules / the kind of action they apply to (security section) |
| Tainted session | A bot context containing untrusted content (Module 13) |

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

### Goals

1. **Shared, scoped memory.** Knowledge is filed by subject (profile, domain, project, task), not by bot or thread, with provenance and trust on every item.
2. **Focused, efficient context.** Each turn and each wake gets a compiled working set within a budget, so shared knowledge doesn't flood task context or waste tokens.
3. **Typed work.** Projects, experiments, papers, runs and artifacts are records that panels, tools and bots read directly.
4. **A personal device network.** Devices, including those on private networks, offer capabilities; tasks are placed where they can run and move when devices go away.
5. **Proactive bots, existing agents included.** Bots act on events and schedules with configurable autonomy, and mainstream agents join as first-class bots.
6. **Open access and ownership.** One gateway (HTTP, WebSocket, MCP, ACP) for every client, and a complete export in open formats.
7. **Multi-user from the start.** Hard isolation between users; devices private to their owners and shared only by invitation.
8. **Fast and reliable by design.** Performance targets and a full testing strategy are requirements from the first milestone.

### Non-goals

- Public multi-tenant SaaS: the target is a self-hosted server for a person, a household, a lab or a small team.
- Native phone apps in version 1: the phone uses a light mobile web app (installable as a PWA).
- Building an office suite: an existing editor is embedded (Module 19).
- Training or hosting models: Mantle uses providers and local runtimes.
- Compatibility with upstream Octop: tracking stops; existing data moves over through the Octopus import recipe.

## Requirements

Mantle must serve several users on one self-hosted server, give each persistent scoped knowledge and typed work, and let bots act on their devices within permissions they control. Numeric targets are in Module 29.

### Functional requirements

| ID | Requirement | Modules |
| --- | --- | --- |
| FR-1 | Accounts with username or email and password, slider check, optional TOTP or passkeys, server-side sessions, tokens, admin; optional single sign-on | 26 |
| FR-2 | Scopes at global, user, group, work (domain, project, task), agent and device level | Scope section, 1 |
| FR-3 | Memory items with kinds, states, trust levels, provenance, validity and revision | 1, 13, 14 |
| FR-4 | Typed records with registered schemas, links and version history | 1 |
| FR-5 | An append-only event log for every change, action and access decision | 1 |
| FR-6 | Compiled context for each turn and wake, explainable item by item | 2, 18 |
| FR-7 | Distillation, review queue and knowledge import from other platforms | 2, 14, 28 |
| FR-8 | Bots with one role each, placement with fallback, configurable permission modes | 8 |
| FR-9 | A model gateway: providers, keys, catalog, usage, quota windows, limits, routing and failover | 27 |
| FR-10 | Devices enrolled by token with inventory, private by default, shared by invitation, reachable through relays, tolerant of offline periods | 4, 11, 12, 26 |
| FR-11 | Existing agents registered as bots | 10 |
| FR-12 | Triggers, workflows, approvals, and non-blocking concurrent tasks with routing and controls | 9, 18, 21, 22 |
| FR-13 | Files, documents, anchored comments, office editing, library and file transfer | 19, 23, 24 |
| FR-14 | Plugins with manifest v2, sandboxing and an SDK | 5, 17 |
| FR-15 | One gateway over HTTP, WebSocket, MCP and ACP with scoped, expiring tokens | 6 |
| FR-16 | User-set usage limits for models and agents; no resource quotas on devices | 27 |
| FR-17 | Backups, restore, per-user export and import | 16 |
| FR-18 | Notifications through chosen channels with attention management and an away digest | 8, 25.3 |
| FR-19 | References, search, undo, handoff, templates, presence and mobile views | 25 |

### Non-functional requirements

| Area | Requirement |
| --- | --- |
| Performance | The targets and benchmarks of Module 29, checked nightly |
| Isolation | Zero cross-user reads in the isolation suite; every query path covered (Module 30) |
| Security | The controls in the security section and Modules 13 and 26 |
| Durability | Point-in-time recovery for 7 days, off-site copies, monthly restore drills (Module 16) |
| Portability | Export and re-import of a user preserves counts and ids |
| Availability | Single node; restart to ready in under 60 seconds; devices reconnect without re-enrolling |
| Operability | One `docker compose up`; health, metrics and traces |
| Usability | Chinese and English interface, keyboard navigation, screen-reader support |

## Current state assessment

The codebase already holds most of the parts the target needs. What it lacks is a shared state model that ties them together. The backend is about 2,000 Python files under `src/octop`; the largest packages are `infra/agents` (\~48k lines), `api` (\~35k), `infra/db` (\~14k), `infra/gateway` (\~13.6k) and `infra/devices` (\~11.8k). The SQLite/PostgreSQL schema is at migration 040.

### Assets to keep

| Area | Where | Role in the target |
| --- | --- | --- |
| Device network | `infra/devices/` (client, service, executor, transfers, jobs, terminal, desktop, ACP bridge, updater) | Becomes the capability fabric's transport, mostly unchanged |
| Execution targets and jobs | `infra/execution/` (targets, reconciliation, job tools, work mode) | Becomes the job scheduler of the capability fabric |
| Chat-independent work items | `infra/work_items/`, spec 0043 | Seed of the work graph's `Task` and `Run` records |
| Workflow graphs | `infra/workflow_graphs/`, spec 0052 | Becomes the workflow engine plugins register into |
| Run events and request snapshots | `db/repos/run_events.py`, `request_snapshots.py` | Seed of the event log |
| Context insights and source attribution | `infra/context_insights/`, spec 0020 | Instrumentation for the context compiler |
| Agent access keys and ACP adapter | `auth_agent_keys`, `agent_access_object_grants`, spec 0045 | Seed of the access protocol's scoped tokens |
| Knowledge bases (RAG) | `infra/knowledge/` | Becomes one source the knowledge store indexes |
| Agent harness | `octop-harness` (vendored wheel) | Kept as the agent runtime's execution core |
| Gateway and channels | `infra/gateway/` | Kept; IM channels become clients |

### What blocks the vision

- **Memory is keyed by agent.** `api/common/memory_client.py` builds the namespace as `memory_namespace(agent_id)`. Two agents cannot share a project's memory, and an external app has no scope to read.
- **Threads are the unit of context.** `threads`, `thread_messages` and the harness checkpoints hold the working state. Whatever a session learns stays in its thread unless a memory write happens to capture it.
- **There is no first-class project.** The Projects page combines teams (group chats) with a task board, and `task_boards` stores one JSON blob per user (`payload TEXT`, migration 021). Nothing scopes memory, files, runs or results to a project.
- **Work has no type.** Experiment metrics, paper notes and decisions exist only as chat prose or files. Agents must re-ask or re-read them, which spends tokens.
- **Plugins add tools, not domains.** A plugin (`plugin.yaml` plus `setup(ctx)` calling `ctx.tool(...)`) can register tools and a chat result renderer. It cannot declare record types, storage, panels, background ingestion or permission scopes. The 26 bundled plugins are utilities (weather, QR code, Tetris).
- **Agents are bound to devices in configuration.** Expert defaults bind an agent to a run device. That works, but it encourages a "device agent" model rather than domain agents that use several devices.
- **External entry is ad hoc.** Access keys, the ACP adapter, internal MCP and REST routers each expose different slices with different authorisation models.
- **Fork weight.** The fork carries upstream features unrelated to the vision (MBTI personas, voice, proactive care, media generation) plus six vendored harness wheels and patches. Each upstream merge pulls the design back toward chat.

## Target architecture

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

### Architectural principles

1. **The substrate is the source of truth.** A fact that exists only in a chat transcript is a bug. Anything worth keeping is written as a record or a memory item, with a link to where it came from.
2. **Context is compiled, not accumulated.** Each session starts from a fresh working set built for its scope, within a token budget. Threads are kept as history, not replayed whole.
3. **Records before prose.** Structured work (runs, metrics, papers, tasks) is stored as typed records. A UI or tool reads records directly; a model is called only when reasoning is needed.
4. **Agents by domain, devices by capability.** An agent owns a domain's knowledge; a device offers capabilities with policies. Binding is resolved per task, not fixed per agent.
5. **One access path.** Every client, including the built-in dashboard, uses the same gateway and the same scoped tokens. No private back doors for first-party code.
6. **Plugins are vertical.** A plugin ships record schemas, tools, workflows, panels, ingestion jobs and permission scopes together, declared in one manifest.
7. **Open formats.** The substrate exports to plain files (JSON Lines for records and events, Markdown for knowledge) that another system can read without Octopus.

## Scope levels and multi-user tenancy

> **Multi-user from the start (decided December 8, 2026, replacing the single-user scope decided earlier the same day).** Development begins with multi-user support as the foundation. The first milestone includes: accounts and sign-in; instance roles (admin, member); per-user isolation through `owner_kind`/`owner_id` and row-level security on every table; groups and shared projects with member roles; group chats that can include other users and their bots when enabled; and per-user settings, permission modes, notifications, usage limits and exports.
>
> **Devices are private to their owner.** Every user registers and manages their own devices. No other user, admins included, can see that a device exists, its status, its jobs or its files unless the owner shares it, and sharing is only possible through an explicit invitation for one specific device (see "Device sharing by invitation" below). Joining a group or a shared project never shares a device by itself.
>
> Consequences for other modules: messages from other users are untrusted content (Module 13); each user installs their own personal plugins in their own scope, and admins decide which first-party plugins are available (Module 17); restores and exports work per user (Module 16); placement (Module 8) only considers devices the user owns or has been granted; external agents on a shared device run under a separate OS account or sandbox per user, with that user's own agent login (Module 10); and a device relays for another user's devices only under a grant that includes relaying (Module 11).

### Device sharing by invitation

A device is shared only when its owner creates an invitation for that device and another user redeems it.

1. **Create.** On the device's page (or `mantle device invite <device>`), the owner chooses the permissions the invitation grants and gets a code and a link. Permissions come from a general set that applies to any device, plus one entry per capability the device advertises, so a phone, a NAS, a laptop and a GPU server are all shared the same way:
   - `device.view`: see the device, its status and the capabilities it offers.
   - `files.read` / `files.write`: on the whole device or only on chosen folders.
   - `exec`: run commands and jobs on the device.
   - `capability.use:<name>`: use one advertised capability, for example a GPU, a camera, a printer, a local model or a registered agent. Each can be granted separately.
   - `relay`: let the device act as a gateway for the guest's own devices (Module 11).
   - `device.manage`: change the device's settings and register agents on it. Rarely granted.

   Presets cover common cases (view only; use; full access except management), and anything can be customized. Each invitation also sets how long the access lasts (an end date, or until revoked) and its own rules: how long the code is valid (default 24 hours), single use (the default) or a set number of uses, and whether the owner must confirm each redemption (on by default).
2. **Redeem.** The guest enters the code in their own account. The code binds to the first account that uses it; if confirmation is on, the owner gets a notification showing who redeemed it and approves or refuses. Repeated wrong codes are rate-limited.
3. **Use.** The device appears in the guest's device list marked as shared by its owner, and only the granted permissions are available. Placement can use it for the guest's tasks where the permissions allow.
4. **Change or revoke.** The owner can change the permissions or revoke the grant at any time. Revoking stops new actions at once; the guest's running work is checkpointed if possible and stopped after a short grace period the owner can set.

Isolation on a shared device:

- **Guests see only what they were granted and their own work:** their own jobs and logs, and the folders they were given. They never see the owner's other files, jobs, agent sessions or other guests; the owner sees what guests run but not the content of their data.
- **Guest work runs separately** under a dedicated OS account or container per guest, so the device client can enforce the granted permissions at the system level, not only in Mantle.
- **Guests bring their own agent logins:** when `capability.use` covers an agent, the guest signs in with their own account inside their sandbox; the owner's logins are never shared.
- **Guests' memory stays theirs:** work runs with the guest's context, and results go to the guest's own projects.

Data model: `device_invitation` (device, created\_by, code hash, permissions, expires\_at, max\_uses, uses, requires\_confirmation, status) and `device_grant` (device, grantee, permissions, starts\_at, ends\_at, revoked\_at). Row-level security on devices, runs and capability ads checks ownership or a live grant, and every action on a shared device is checked against the grant's permissions. Every redemption, change and revocation is written to the audit log of both users. There are no resource quotas on shared devices. Granting a device to a whole group can be added later, but v1 grants always go to one user.

Every component is designed for four ownership levels: global (the instance), user (the tenant), agent and device. Work scopes (domain, project, task) nest inside a user or a group. The user is a hard isolation boundary; anything that crosses it goes through an explicit group membership or grant, and nothing is inherited across users.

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

### Level definitions

| Level | Scope id | Owner | What it is for |
| --- | --- | --- | --- |
| Global | `global` | Instance admin | Shared infrastructure: model providers, installed plugin code, agent templates, default policies. Holds no personal knowledge. |
| User | `user:<uid>` | That user | The tenant: profile, preferences, secrets, usage limits, and the root of all their work, agents and devices |
| Group | `group:<gid>` | Group owners | Optional shared space for a household or lab, with member roles; holds shared projects and shared knowledge |
| Work | `user:<uid>/domain:<d>/project:<p>/task:<t>` (or under `group:<gid>`) | User or group | Subject knowledge and records; the main place memory lands |
| Agent | `user:<uid>/agent:<aid>` (or under `group:<gid>`) | User or group | One agent instance's definition and private memory: how it works with this user, learned procedures, style corrections |
| Device | `user:<uid>/device:<did>` | Device owner | Facts about one machine (environment, datasets, installed tools), its capability ads and its local policy |
| Session | `session:<sid>`, bound to one work scope | Session opener | Ephemeral working state; distilled into the scopes above at the end |

### Component matrix

What each component holds at each level. Work scopes are where most knowledge and records live; the agent and device levels hold state about the actor or the machine, not about the subject.

| Component | Global | User | Bot | Device |
| --- | --- | --- | --- | --- |
| Knowledge and memory | Optional admin-published reference notes | Profile and work-scope knowledge | Private procedural memory | Environment facts |
| Records | Schemas registered by plugins | All of the user's records | Bot record; assigned tasks | Device record; runs executed on it |
| Event log | Instance events | The user's events | Filterable by bot | Device operations, transfers, health |
| Context compiler | Default budgets | Budget overrides, pins | Slot weights, role prompt | Device-facts slot |
| Bots | Role templates | Bot instances | The instance itself | Home and allowed devices |
| Model providers | Instance accounts offered to users | Own accounts and keys; usage limits | Model profiles per kind of work | Local models (`model.local`) |
| Plugins | First-party plugins made available | Own plugins; permissions approved per user | Tools filtered per bot | Ingestion parsers |
| Capabilities and policy | Instance policy ceilings | Invitations and grants for own devices | Allowed capabilities per bot | Local policy (authoritative), capability ads |
| Tokens | Admin and service tokens | Login sessions, personal access tokens | Agent session tokens | Device certificate |
| Settings | Instance defaults, locked keys | Preferences | Bot configuration | Device settings |
| Secrets | Instance key, password pepper, instance provider keys | Own provider keys (encrypted), channel credentials | None | Device-local credentials and agent logins |
| Usage | Instance totals | Usage and limits | Usage per bot | Device time per run |

### Resolution rules

1. **Configuration cascades down, most specific wins:** global → user → agent → session. The admin can lock a global key so lower levels cannot override it (e.g. "owner mode disabled").
2. **Permissions intersect.** Effective rights = token grants ∩ the user's membership in the target scope ∩ the agent definition ∩ the device's local policy. Any layer can deny; no layer can add rights another layer denied.
3. **Device policy only restricts.** The server can request capabilities; the device owner confirms them locally, as today with policy receipts.
4. **Compiler read order:** task → project → domain → agent (private) → user profile → group (when the work scope is in a group) → global reference notes. The device-facts slot is added only when the session has a device target.
5. **Write placement:** facts about the subject go to the narrowest work scope; lessons about how the agent should behave go to the agent scope; facts about a machine go to the device scope; preferences go to the user profile, with confirmation.
6. **No automatic promotion across the user boundary.** The distiller never moves personal or user-scope items into a group. Moving an item into a group is a user action, logged as an event.

### Multi-user isolation

- **Tenant key on every row.** Every table carries `owner_kind` (`global`, `user`, `group`) and `owner_id`. Repositories require a `TenantContext` and filter on it; there is no unscoped query method.
- **Database enforcement.** PostgreSQL row-level security on `owner_id` for every table backs up the repository filter, and the isolation suite runs every query as a second user.
- **Admin is an operator, not a reader.** The admin manages users, providers offered to users, first-party plugins and backups, with no read access to user or group scopes and no visibility of anyone's devices. Break-glass access is time-limited, notified and logged.
- **Encryption at rest (optional).** Per-user data keys wrap memory text and record bodies, protecting against a stolen disk or backup.
- **Groups.** Roles `owner`, `editor`, `viewer`. A group project's knowledge is visible to members' bots. Leaving a group removes access; items the member wrote stay in the group.
- **Devices.** Private to their owner and shared only by invitation, as described above.
- **Bots across users.** Role templates are global; bot instances belong to one user or group and never read another user's scopes.
- **No resource quotas.** Usage limits are each user's own spending controls (Module 27); devices carry no quotas.

## Module 1: Personal substrate

The substrate is the only durable store in the system. It holds four stores behind one service, `octop.substrate`, and every write is scoped, attributed and appended to the event log.

### Responsibilities

- Store and version the user's profile, knowledge, work records and history.
- Enforce scope boundaries (which scope a fact belongs to, who may read it).
- Record provenance for every item: the session, run, document or person it came from.
- Provide query (structured filters), search (full-text and vector) and change feeds.
- Export and import the whole substrate in open formats.

### Stores

| Store | Holds | Storage | Written by |
| --- | --- | --- | --- |
| Profile | Identity, preferences, working style, standing instructions | Small keyed documents per user | User directly; distiller with confirmation |
| Knowledge | Memory items: facts, decisions, insights, notes, paper summaries; each with scope, kind, confidence, provenance | Rows + embeddings (pgvector, already used by `init-vector.sql`) | Distiller, agents via tools, user, plugins |
| Work graph | Typed records: Project, Task, Run, Artifact, plus plugin types (Experiment, Paper, Appointment) and links between them | Generic `records` table with JSON body validated against a registered schema, plus a `record_links` edge table | Agents via tools, plugins, ingestion jobs, user |
| Event log | Append-only events: messages, tool calls, runs, record changes, memory writes, access grants | Append-only table, partitioned by month; cold segments exported as JSONL | Every module, through one writer |

### Scopes

A scope is a node in a tree. Every memory item, record and session belongs to exactly one scope; reads may span a scope and its ancestors.

```
global
user:alice
  user:alice/domain:research
    user:alice/domain:research/project:3dssg
      user:alice/domain:research/project:3dssg/task:ablate-edge-encoder
  user:alice/agent:research
  user:alice/device:gpu-server
group:lab
  group:lab/project:shared-benchmark
  group:lab/agent:lab-assistant
user:bob
  ...
```

- **Levels.** Global, user, group, work (domain, project, task), agent and device, as defined in the scope levels section. Ids are full paths, so the owner is always the first segment.
- **Inheritance.** A session in `.../task:ablate-edge-encoder` sees the task, the project `3dssg`, the domain `research`, its agent's private scope and `user:alice`, in that order of priority, plus the group when the project lives in one.
- **No sideways reads by default.** A research session does not see `domain:life`, and no session ever sees another user's scopes without a group membership or grant.
- **Scopes are records.** A Project scope and a Project record are the same object, so creating a project creates its scope.
- **Tenant context is mandatory.** Every `Substrate` method takes the caller's `TenantContext` (user id, group memberships, admin flag, token grants) inside `Actor`; a method called without it fails.

### Interface

One internal Python service, mirrored one-to-one by the gateway API (Module 6).

```python
class Substrate(Protocol):
    # scopes
    def get_scope(self, scope_id: str) -> Scope: ...
    def ancestors(self, scope_id: str) -> list[Scope]: ...
    # knowledge
    def remember(self, item: MemoryDraft, *, actor: Actor) -> MemoryItem: ...
    def recall(self, scope_id: str, query: str, *, kinds: set[str] | None, limit: int) -> list[MemoryHit]: ...
    def revise(self, item_id: str, patch: MemoryPatch, *, actor: Actor) -> MemoryItem: ...
    def retract(self, item_id: str, reason: str, *, actor: Actor) -> None: ...
    # records
    def put_record(self, rec: RecordDraft, *, actor: Actor, if_version: int | None) -> Record: ...
    def get_record(self, record_id: str) -> Record: ...
    def query_records(self, q: RecordQuery) -> Page[Record]: ...
    def link(self, src: str, rel: str, dst: str, *, actor: Actor) -> Link: ...
    # events
    def append(self, event: EventDraft) -> Event: ...
    def feed(self, scope_id: str, since: Cursor) -> AsyncIterator[Event]: ...
    # portability
    def export(self, scope_id: str, dest: Path) -> ExportManifest: ...
    def import_(self, src: Path, *, mode: Literal["merge", "replace"]) -> ImportReport: ...
```

Every mutating call takes an `Actor` (user, agent, plugin or external client, plus the token that authorised it) and appends an event in the same transaction.

### Implementation notes

- **PostgreSQL with new tables.** The server uses PostgreSQL only (deployment section); the tables are defined in the Database schema tab.
- **Octopus memory moves by import.** Existing per-agent memory (`octop-memory`) is brought in through the Octopus import recipe (Module 28) instead of an adapter.
- **Optimistic concurrency.** Records carry a `version`; writes pass `if_version`.
- **Files stay files.** Large artifacts stay on devices or in object storage; the substrate stores blobs and library items with location, hash and size (Modules 23 and 24).

## Module 2: Context compiler and memory lifecycle

The context compiler turns a scope and a request into a bounded working set, and the distiller turns a finished session back into durable knowledge. Together they resolve the conflict between shared knowledge and focused context.

### Responsibilities

- Build the provider-bound context for each turn from the substrate, within a token budget.
- Explain every included item (source, scope, why it was chosen) for inspection and debugging.
- After a session or run, distil what was learned into memory items and records, with provenance.
- Detect duplicates, conflicts and stale items, and route them for revision rather than silently overwriting.

### Compilation pipeline

1. **Resolve scope.** Take the session's scope and walk its ancestors (task → project → domain → user), applying grants.
2. **Collect candidates.** Gather from fixed slots: the agent role prompt, profile and standing instructions, pinned items for each scope, open tasks and recent runs in the scope (as compact record summaries), memory recall for the current request, the session's own recent turns, and tool and skill catalogs for the agent.
3. **Score and budget.** Each slot has a budget share (configurable per agent); within a slot, items are ranked by relevance, scope proximity, recency and confidence. Records are rendered through their schema's `summary` template, not dumped as JSON.
4. **Assemble.** Produce an ordered `WorkingSet` with stable prefixes first (role, profile, pinned) so provider prompt caching keeps working (spec 0048).
5. **Record.** Write a `ContextCompiled` event listing every item id and token count. This extends today's request snapshots and source attribution (specs 0020, 0021).

### Distillation

Runs at session end, at run completion, on manual "save this", and on a schedule for long sessions.

- **Extract.** A small, cheap model proposes memory drafts (fact, decision, insight, preference, open question) and record updates, each pointing at the event ids that support it.
- **Place.** Each draft is assigned the narrowest scope that fits; promotion to a wider scope (project → domain) needs either repeated evidence or user confirmation.
- **Reconcile.** Drafts are compared against existing items: duplicate → merge, contradiction → mark the old item `superseded` with a link, uncertain → queue for review in the UI.
- **Commit.** Accepted drafts go through `Substrate.remember` with `actor = distiller` and the source session id.

The chat transcript remains in the event log and can be re-read, but nothing depends on it surviving.

### Interface

```python
class ContextCompiler(Protocol):
    def compile(self, req: CompileRequest) -> WorkingSet: ...
    def explain(self, working_set_id: str) -> list[IncludedItem]: ...

@dataclass
class CompileRequest:
    scope_id: str
    agent_id: str
    session_id: str
    user_message: str
    budget_tokens: int
    model_profile: str          # context window, cache behaviour
    pins: list[str] = field(default_factory=list)

class Distiller(Protocol):
    def distil_session(self, session_id: str) -> DistilReport: ...
    def distil_run(self, run_id: str) -> DistilReport: ...
```

### Implementation notes

- **Plug into the harness as middleware.** The harness already supports summarisation middleware and pinned skills (vendored patches). The compiler replaces the system and history assembly step; the harness still owns the tool loop.
- **Reuse context insights.** The existing context panel becomes the compiler's inspector: it shows the working set by slot, with a control to pin or exclude items.
- **Start rule-based.** Version 1 uses fixed slot budgets and simple ranking (BM25 + embedding similarity + recency). Learned ranking can come later, once events show which items were actually used.
- **Measure.** Track tokens per turn and "agent asked the user for something already in the substrate" (tagged in review). These two numbers decide whether the compiler is working.

### Compiler internals

The compiler fills fixed slots in a fixed order, each with a share of the budget; unused share flows to the next slot. The defaults below are starting values for tuning, not measured results.

| Order | Slot | Default share | Source | Cache position |
| --- | --- | --- | --- | --- |
| 1 | Role | Fixed (not budgeted) | Agent definition instructions | Stable prefix |
| 2 | Profile and standing instructions | 5% | User profile items, confirmed preferences | Stable prefix |
| 3 | Pinned | 10% | Items pinned on the task, project, domain or agent scope | Stable prefix (changes only on pin) |
| 4 | Scope brief | 10% | Project and task records rendered through summary templates; open tasks | Semi-stable |
| 5 | Plugin slots | 15% | Context providers registered by enabled plugins (e.g. latest experiments table) | Semi-stable |
| 6 | Recall | 20% | Memory items ranked for this message across the read order | Per turn |
| 7 | Device facts | 5% | Device scope items, only when the session has a target | Per session |
| 8 | Recent turns | 30% (minimum 4 turns, always kept) | This session's messages and tool results | Per turn |
| 9 | Tool and skill catalog | Fixed | Tools allowed for this agent and session | Stable prefix |

**Candidate scoring for recall.** Each candidate memory item gets a score combining relevance, scope distance, recency and confidence:

```latex
s(i) = \big(\alpha \cdot \mathrm{sim}(q, e_i) + (1-\alpha) \cdot \mathrm{bm25}_{\mathrm{norm}}(q, i)\big) \cdot \lambda^{d_i} \cdot \Big(1 + \beta \, e^{-\Delta t_i / \tau}\Big) \cdot c_i
```

Here sim is cosine similarity between the query embedding and the item embedding, bm25 is the normalised full-text score, d is the number of scope steps from the session scope (task = 0, project = 1, domain = 2, agent and user = 3, group = 3, global = 4), Δt is the item's age, and c is its confidence. Proposed defaults: α = 0.7, λ = 0.8, β = 0.5, τ = 30 days. Items with status other than `active` are excluded; `decision` items get a fixed +0.1 bonus so settled choices surface reliably.

**Selection.** Candidates are taken in score order until the slot budget is spent, with maximal marginal relevance (MMR, diversity weight 0.3) to avoid near-duplicates. Each included item is rendered as one line with its id, kind and scope (`[decision · project:3dssg · 6f1c] Use the VG150 split for all ablations.`), so the model can cite it and the user can trace it.

**Budget.** `budget_tokens` = model context window − reserved output tokens − safety margin (10%). Slot shares are computed on what remains after fixed slots. When the recent-turns slot overflows, older turns are replaced by the session's rolling summary (existing summarisation middleware), never silently dropped.

**Caching.** Slots 1, 2, 3 and 9 are emitted first and change rarely, so provider prompt caches stay warm. The compiler records a prefix hash per turn; a hash change with no pin or profile change is logged as a cache-break bug.

### Distiller algorithm

1. **Select input.** The events of the session or run since the last distillation. Skip sessions shorter than 3 user turns unless the user asked to save.
2. **Extract.** One call on the `distill` profile with a structured-output schema: `{drafts: [{kind, text, scope_hint, evidence_refs, confidence, valid_to}], record_updates: [...]}`, using the memory kinds of Module 14. Each draft inherits the lowest trust level of its evidence (Module 13).
3. **Place.** The scope hint is accepted only if it is the session scope or an ancestor within the same owner; otherwise the draft goes to the session scope. Behaviour lessons go to the bot scope; machine facts to the device scope.
4. **Deduplicate.** Recall the top 5 items in the target scope; above 0.92 similarity with agreeing text, merge sources into the existing item.
5. **Detect conflict.** Above 0.80 similarity, a judge call checks for contradiction. An older statement never supersedes a newer item.
6. **Gate.** Untrusted evidence produces only `claim` items, never facts, preferences or instructions. Drafts become `active` when their evidence is trusted or internal, confidence is at least 0.6, the target is a task or project scope, and there is no conflict. Preferences, user-scope and domain-scope drafts, and anything contradicting a confirmed item become `candidate` for review.
7. **Commit.** One transaction with `actor = distiller`, `memory_written` events, and the session marked `distilled`.

The review queue in the UI shows each draft with its evidence (links to the exact messages), suggested scope and the item it would supersede. Accept, edit, move scope and reject are single actions; rejections are kept as negative examples for tuning the extraction prompt.

## Module 3: Agent runtime and model router

Agents become stateless role definitions that run inside sessions; the runtime binds a role to a scope, a model and a set of capabilities for each session. The harness tool loop is kept; what changes is where the agent's state and bindings come from.

### Responsibilities

- Hold agent definitions: role, instructions, tool and skill set, memory read grants, default capability preferences.
- Open, run, pause and close sessions; each session has exactly one scope.
- Run the tool loop (via `octop-harness`) with tools resolved from core, plugins and capabilities.
- Route each call to a model by task type, cost and availability.
- Coordinate multi-agent work (the existing AgentTeams coordinator) through shared records rather than shared transcripts.

### Agent definition

```yaml
id: research
name: Research partner
domain: domain:research          # default scope root
instructions: prompts/research.md
memory:
  read: [user, domain:research]  # ancestor scopes it may read
  write: [domain:research]       # widest scope it may write without confirmation
tools: [substrate.*, experiments.*, papers.*, devices.dispatch_job]
capabilities:
  prefer: [gpu.compute@gpu-server, files.rw@workstation]
models:
  default: reasoning-high
  distil: cheap-fast
```

The definition is itself a record (`AgentDefinition`) in the user scope, so it is versioned, exportable and editable from the UI. Today's experts and expert store (spec 0022) migrate into this format.

### Sessions

A session replaces the thread as the unit of execution.

| Field | Meaning |
| --- | --- |
| `scope_id` | Where the session works and where its distilled knowledge lands |
| `agent_id` | Which role runs it |
| `origin` | The client that opened it (dashboard, paper reader, Telegram, MCP) |
| `status` | `active`, `idle`, `closed`, `distilled` |
| `target` | Optional pinned capability target (frozen per session, as today's execution contexts) |

Threads remain as the UI view of a session's messages, so existing chat pages keep working. A Project page lists many sessions in one scope; they share memory through the scope, not by merging transcripts.

### Model router

- The router is specified in Module 27: bots request profiles, and the model gateway chooses a model by capabilities, quota headroom, price period and health, with failover.

### Interface

```python
class AgentRuntime(Protocol):
    def open_session(self, agent_id: str, scope_id: str, *, origin: str, actor: Actor) -> Session: ...
    def send(self, session_id: str, message: UserMessage) -> AsyncIterator[StreamEvent]: ...
    def interrupt(self, session_id: str, steering: str | None = None) -> None: ...
    def close(self, session_id: str, *, distil: bool = True) -> None: ...

class ModelRouter(Protocol):
    def resolve(self, profile: str, *, need: ModelNeeds) -> ModelBinding: ...
```

### Implementation notes

- **Keep `AgentManager`, change its inputs.** `infra/agents/manager.py` keeps owning harness graphs, but takes a `WorkingSet` from the compiler instead of loading per-agent memory and thread history itself.
- **Tool registry.** Tools come from three registries merged at session start: core substrate tools, plugin tools filtered by the agent's `tools` list, and capability tools for devices the session may use.
- **Steering and recovery stay.** Live message steering (spec 0033) and response recovery (spec 0047) operate on sessions exactly as they do on threads today.
- **Trim upstream features.** MBTI personas, voice and proactive care become optional plugins rather than core runtime code.

## Module 4: Capability fabric

Devices stop being places where agents live and become providers of typed capabilities that any authorised session can use. The existing device network (pairing, policy v3, transfers, PTY, desktop, jobs, ACP runners) is kept as the transport; a capability layer goes on top.

### Responsibilities

- Register devices and the capabilities each one offers, with live health and resource state.
- Enforce per-capability policy (what may run, where, with or without confirmation).
- Schedule and track jobs: dispatch, observe, cancel, reconcile, and report results as records.
- Choose a target device for a request when the agent asks for a capability rather than a device.
- Feed results (metrics, logs, artifacts) back into the substrate through ingestion hooks.

### Capability model

A capability is a named, versioned interface a device advertises. Initial set, mapped onto what exists:

| Capability | Operations | Backed by |
| --- | --- | --- |
| `files.read` / `files.rw` | List, read ranges, write, search, transfer | `devices/filesystem.py`, `transfers*.py`; Modules 19 and 23 |
| `shell.exec` | Run a command (per policy), stream output | `executor.py`, `terminal.py` |
| `compute.job` | Submit long jobs, observe CPU, memory and GPU, cancel | `jobs.py`, `job_worker.py`, `resources.py` |
| `scheduler.slurm` | Submit and track cluster jobs | New (Module 11) |
| `desktop.view` / `desktop.control` | Capture, input | `desktop.py` |
| `browser.session` | Device-local browser, localhost previews | `devices/browser.py` |
| `agent.acp` / `agent.cli` | Run a registered external agent | `acp_bridge.py`, `acp_process.py`; Module 10 |
| `model.local` | Serve a local model | New (Module 27) |
| `relay` | Carry traffic for devices behind this one | New (Module 11) |
| `apps.office` | Open and edit office files in a desktop app | New |
| `phone.*` | Camera, location, files on a phone enrolled as a device | New (25.8) |

Each advertisement carries attributes the scheduler can match on, for example `compute.job {gpu: "RTX 3090", vram_gb: 24, cuda: "12.4"}`.

### Jobs as records

Every dispatched job creates a `Run` record in the requesting session's scope, linked to its `Task`. The run moves through `queued → running → succeeded | failed | cancelled | lost`. Reconciliation (already every 15 s) updates the record, not just an internal table. Logs and outputs are stored as Artifact records; plugins can register parsers that turn outputs into structured data (e.g. metrics from a training log).

### Target resolution

1. If the session or task has a pinned target, use it.
2. Otherwise the placement engine (Module 8) matches the needed capability and attributes against devices the user owns or has been granted, weighing the path to each device (Module 11), where the data is, health and the bot's preferences, along the chain home device → allowed devices → always-on server device → wait.
3. Work never runs inside the Mantle server process as a fallback. If no device can run it, the task waits with `waiting_on = device` and the user is told.

### Interface

```python
class CapabilityFabric(Protocol):
    def devices(self) -> list[DeviceInfo]: ...
    def capabilities(self, device_id: str | None = None) -> list[CapabilityAd]: ...
    def resolve(self, need: CapabilityNeed, *, session: Session) -> Target: ...
    def invoke(self, target: Target, op: str, args: dict, *, actor: Actor) -> OpResult: ...
    def submit_job(self, target: Target, spec: JobSpec, *, run: RecordRef, actor: Actor) -> JobHandle: ...
    def observe(self, job: JobHandle) -> AsyncIterator[JobEvent]: ...
    def cancel(self, job: JobHandle, *, actor: Actor) -> None: ...
```

### Implementation notes

- **Additive protocol change.** Bump the device protocol to v4 with a `capabilities` advertisement in the handshake; v3 clients are mapped to capabilities from their existing policy flags.
- **Agent-to-device binding moves out of expert config.** Spec 0019's target defaults become capability preferences on the agent definition plus per-session pins.
- **Keep the security posture.** Owner-mode native execution stays opt-in per capability, and ACP keeps its separate consent. Policy receipts (desired and applied revisions) carry over unchanged.

## Module 5: Plugin system

A plugin is a vertical slice of a domain: record types, tools, workflows, UI panels, ingestion jobs and permission scopes, declared in one manifest and loaded together. This replaces today's tool-only plugins (`plugin.yaml` + `setup(ctx)` + `ctx.tool(...)`) while keeping them loadable.

### Manifest (version 2)

```yaml
id: experiments
version: 0.1.0
api: 2                              # manifest version; api 1 = today's tool plugins
requires: { octopus: ">=2.0" }
records:
  - type: Experiment
    schema: schemas/experiment.json # JSON Schema
    summary: "{{name}}: {{status}}, best {{best_metric.name}}={{best_metric.value}}"
    scope_kinds: [project]
  - type: MetricSeries
    schema: schemas/metric_series.json
tools:
  - module: tools.py                # compare_runs, best_run, propose_ablation
workflows:
  - graph: workflows/sweep.yaml     # registered in the workflow graph engine
ingest:
  - on: run.completed
    match: { capability: compute.job }
    handler: ingest.py:parse_training_log
panels:
  - id: experiments-board
    title: Experiments
    entry: ui/dist/index.js
    mount: project                  # where it appears: project | session | global
permissions:
  - records.write: [Experiment, MetricSeries]
  - capabilities.use: [compute.job]
```

### Extension points

| Point | What a plugin provides | Who consumes it |
| --- | --- | --- |
| Record types | JSON Schema, summary template, allowed scope kinds | Substrate (validation), compiler (summaries), UI (generic forms) |
| Tools | Python callables with typed arguments | Agent runtime tool registry |
| Workflows | Graph definitions | Workflow graph engine (spec 0052) |
| Ingestion handlers | Functions triggered by events (`run.completed`, `record.created`, schedule) | Event bus; they write records without calling a model |
| Panels | A front-end bundle mounted in a project, session or global slot | Dashboard and any external client that supports panels |
| Context providers | Extra compiler slots (e.g. "latest 5 experiments as a table") | Context compiler |
| Permissions | Declared scopes the user approves at install | Gateway and substrate enforcement |

### Runtime contract

- **Same API as external clients.** Backend plugin code receives a `PluginContext` exposing the substrate, fabric and event bus through a token limited to its approved permissions. No direct database access.
- **Out of process.** Backend code always runs isolated (WebAssembly or a sandboxed subprocess) with no network or filesystem access beyond its manifest (Module 17).
- **Panels have no token.** Panels run in a sandboxed iframe and call Mantle through a message bridge that checks every call (Module 17).
- **Lifecycle.** Install → approve permissions → register schemas (with migrations) → enable → disable → uninstall (data kept or deleted at the user's choice, always exportable).

### First-party plugins planned

| Plugin | Records | Purpose |
| --- | --- | --- |
| Experiments | Experiment, MetricSeries, Hypothesis | GPU research workflow; first proof of the contract (full spec in the Experiments plugin spec tab) |
| Papers | Paper, Note, Claim | Paper reading and literature links; backs the paper reader app |
| Office | Document, Deck, Sheet references | Workstation document tasks |
| Life | Appointment, Errand, Order | Daily scheduling; waits for phone capabilities |

The 26 bundled utility plugins (weather, QR code and so on) stay as api 1 tool plugins and move out of the default install.

## Module 6: Access gateway and external clients

Every client, first-party or not, enters through one gateway that authenticates a token, checks its grants against the requested scope and operation, and forwards to the module. The gateway serves the same operations over three transports.

### Responsibilities

- Issue, scope, rotate and revoke client tokens.
- Authorise each call by (token, scope, operation); write an `AccessGranted` or `AccessDenied` event.
- Expose the public API over HTTP/JSON with SSE and WebSocket streams, MCP, and ACP.
- Rate-limit per client.
- Publish the API contract (OpenAPI for HTTP, tool lists for MCP) so external apps can be built against it.

### Transports

| Transport | Who uses it | What it exposes |
| --- | --- | --- |
| HTTP/JSON and WebSocket | The web app, CLI, scripts, plugin bridge | The full `/v1` API and multiplexed real-time channels (Module 29) |
| MCP | Other assistants, IDEs, external agents | The Mantle tool set: `recall`, `remember`, `query_records`, `get_project_context`, `add_note`, `post_message`, `request_task`, `update_task`, `create_trigger`, `ask_user`, `publish_artifact`, `open_ref`, `ensure_available`, and the `import.*` tools; each token sees only the tools its grants allow |
| ACP | IDE and terminal agents | Sessions with a Mantle bot in a scope |
| Device protocol v4 | Device clients | The control channel for devices (Modules 4 and 26) |
| Chat channels | QQ, WeChat, Feishu, Telegram, email and others | Messages, approvals, digest replies; each channel bound to a default scope |

### Public API surface (version 1)

| Group | Covers |
| --- | --- |
| Auth and users | Registration, slider check, login, second factors, sessions, tokens, admin |
| Devices | Enrollment, inventory, capabilities, links, invitations and grants |
| Substrate | Scopes, memory, records, events, refs, pins |
| Bots and work | Bots, conversations, threads, messages, tasks, runs and their controls |
| Automation | Triggers, workflows, approvals |
| Files | File service, documents, comments, library, transfers |
| Models | Provider accounts, catalog, usage, quota windows, limits |
| Platform | Search, notifications, templates, action log and undo, import, plugins, backups, presence |

Endpoints, payloads and error codes are in the API reference tab.

### Tokens and grants

A token is a record with a holder (user, plugin, external app), an expiry and a list of grants. A grant is `(scope pattern, operations)`, for example:

```yaml
holder: app:paper-reader
grants:
  - scope: user:alice/domain:research/**
    ops: [memory.recall, memory.remember, records.read, records.write:Paper|Note, sessions.open:research]
  - scope: user:alice/domain:research/**
    ops: [jobs.submit]
    confirm: always        # each job needs user confirmation in the dashboard
expires: 2027-06-01
```

This generalises today's account access keys, agent access keys and object grants (migration 038, spec 0045) into one model.

### Implementation notes

- **Dashboard goes through the gateway too.** Existing routers under `api/routers/` are regrouped into the public API version 1 plus an admin API. Session cookies map to a user token with full grants.
- **MCP first for portability.** The MCP server is small (it wraps the HTTP operations) and gives immediate value: other assistants can read your context from your own server.
- **Versioned contract.** URL prefix `/v1/`, generated client SDKs (TypeScript for panels and apps, Python for scripts), and a contract test suite that the paper reader must pass against.

## Module 7: Workspace UI

The dashboard changes from a chat app with side pages into a workspace shell. The user picks a scope, the shell shows the panels that fit that scope, and the agent sits in a pane beside the work rather than being the whole screen. This answers the problem that different kinds of work need different interfaces.

```mermaid
flowchart LR
  act["Activity bar: overview, projects, personal, list"] --- side["Sidebar: project cards with bots and panels"]
  side --- main["Main area: dockable panel groups — tabs, splits, maximize, saved layouts and presets"]
  main --- rail["Right rail: memory, devices, models, library, tasks, permissions, inbox, agents"]
  main --> chat["Chat as a panel: side, bottom, floating or hidden"]
```
Screenshots of the working prototype layout are in [`../ui/`](../ui/).

Every pane reads from the same `/v1` API with the user's token, so a panel built for the dashboard works unchanged in another client that hosts panels.

### Workspace types

A workspace type is a layout preset tied to a scope kind and a set of enabled plugins. Users can rearrange panes; the arrangement is stored per user and scope.

| Workspace | Opens on | Default panels |
| --- | --- | --- |
| Overview | The user | Summary since last visit, pending decisions, timeline, what every bot is doing (Module 9) |
| Project | A project scope | Generated from its bots' roles: tasks, plugin panels, library, group chat |
| Personal bot | A bot outside projects | Its chat and sidebar panels |
| Device | A device | Files, terminal, desktop, jobs, inventory, path (Module 11) |
| Files and library | Devices and libraries | File browser, viewers, library search (Modules 19 and 24) |
| Conversations | A project or bot | Conversations, threads, summaries (Module 20) |
| Tasks and triggers | Global or per bot | Background tasks, triggers, wake-ups (Module 21) |
| Providers and usage | The user | Accounts, usage cards, limits (Module 27) |
| Review | The user | Memory review, approvals, import review |
| Settings and admin | The user / instance | Account, devices, channels, plugins; admin pages for admins |

### Panel contract

```ts
export interface PanelModule {
  id: string;
  mount(el: HTMLElement, ctx: PanelContext): () => void;   // returns unmount
}

export interface PanelContext {
  scope: ScopeRef;                       // current scope, updates on navigation
  api: MantleClient;                    // generated /v1 SDK, pre-authorised for this panel
  events: (filter: EventFilter) => Subscription;   // live event feed for the scope
  openSession(opts: { agent?: string; prompt?: string; pins?: string[] }): void;
  pin(recordOrMemoryId: string): void;   // pin into the agent pane's context
  confirm(req: ConfirmRequest): Promise<boolean>;
  theme: ThemeTokens;
  locale: string;
}
```

- Panels are ES modules loaded by the shell (the plugin UI loader that renders chat cards today is generalised).
- A panel can hand work to the agent with `openSession` or `pin`, for example "Explain why run 14 diverged" with that run pinned.
- The agent can open or focus a panel by emitting a `ui.focus` event with a record id; the shell routes it to the panel that owns the record type.

### Chat

- The chat shows the main thread plus a live card for each running task (Module 22); a task's thread opens in a side pane without blocking the chat.
- Messages can quote and reference earlier messages, passages and records as chips (25.1).
- Tool results that refer to records render as record cards that open the owning panel.
- The context inspector shows the working set of the last turn by slot, with pin, exclude and "why is this here".

### Phone

- The phone uses a separate light interface: Chat, Inbox and Results tabs, plus search (25.8). There is no layout system on mobile.
- Panels provide glance cards and compact review views; anything bigger links to the desktop.
- Approvals and questions arrive as push notifications with actions, through the installable web app.

### Migration of current pages

| Current page | Becomes |
| --- | --- |
| Chat | Agent pane and full-screen chat |
| Projects, TaskBoard | Project workspace (tasks board panel on Task records) |
| Devices | Device workspace |
| Experts, Agent | Agent definitions editor in the scope tree |
| KnowledgeBases | Knowledge panel in Project and Home workspaces |
| WorkflowGraphs | Workflow panel in Project workspace |
| Plugins, SkillPackages, Settings, Admin | Admin workspace and per-user settings |

### Workspace layout system

The desktop web app uses a dockable layout like an IDE: every workspace, including chat, is a panel that can be tabbed, split, resized, maximized and saved as a layout. Navigation is project-first for project work and bot-first for personal work. Mobile is a separate, task-oriented interface with no layout system.

#### Decisions

| Topic | Decision |
| --- | --- |
| Navigation | Context-dependent: project-first for research and project work, bot-first for personal tasks |
| Workspace ownership | One shared workspace and data per project; each bot gets its own view and operation permissions on it |
| Multitasking | Frequent; several workspaces open at once must be easy |
| Primary screen | A single laptop screen; defaults are tuned for about 1400 px wide |
| Chat in full mode | Configurable: side pane, bottom pane, floating or hidden |
| Layout | Drag-and-drop panels, resizable splits, tab groups, saved layouts; panels can be dragged out into their own browser tab, kept in sync; exact defaults refined during workspace design |
| Group discussions | A chat of its own that can embed shared workspace panels (experiments, papers, task boards) |
| Persistence | Configurable; by default reopening a project restores its open panels and splits |
| Standalone links | Every workspace view has its own link that opens without the full app, with a one-click way back into Mantle |
| Mobile | Lightweight and task-oriented: send requests, publish, check results; no desktop-like layout |
| Plugin UI | Both: simple plugins add panels inside Mantle's frame; complex plugins may ship full pages with their own layout |

#### Panels, sizes and the layout tree

- **Everything is a panel.** Chat with a bot, a group discussion, the experiment board, the paper reader, GPU monitor, calendar, task board, memory, devices and permissions are all panel types. A panel declares its supported sizes: `glance` (card in a sidebar or chat), `docked` (narrow column, about 360 to 600 px) and `full` (main area).
- **Layout tree.** A layout is a tree of splits and tab groups, stored as a record per project or bot and per user:

```json
{ "type": "split", "dir": "row", "sizes": [52, 48], "children": [
    { "type": "group", "tabs": ["reader:paper-9a1e"], "active": "reader:paper-9a1e" },
    { "type": "split", "dir": "column", "sizes": [55, 45], "children": [
        { "type": "group", "tabs": ["experiments", "gpu"], "active": "experiments" },
        { "type": "group", "tabs": ["chat:cvpr"], "active": "chat:cvpr" } ] } ] }
```

- **Interactions.** Drag a tab to a group's centre to join it, or to an edge to split; drag a divider to resize; double-click a tab to maximize its group; close and reopen panels from a palette. Each group remembers its active tab.
- **Maximize and chat.** A maximized group fills the main area; the current context's chat appears where the user's setting says (side, bottom, floating or hidden).
- **Saved layouts.** The user saves named layouts (for example Reading, Running experiments, Focus) and switches between them; each project and each personal bot has a default layout. A new project's first layout is generated from its bots' roles (an experiment runner adds the experiment board, a research partner adds the paper reader); the user rearranges it and saves it as the project's default.
- **Laptop defaults.** At most three groups visible by default, panels collapse to tabs below 360 px, and the persistent strip of small buttons stays at the right edge.

#### Shared workspace, per-bot views

A workspace's data belongs to the project. A bot's view of it is a saved configuration: columns and filters, which actions are shown, and the permissions behind them. For example, the experiment runner's view of the experiment board can launch and cancel runs, while the research partner's view of the same board is read-only and adds a "turn into hypothesis" action. Switching the view does not copy or fork the data.

#### Standalone links

Every panel has a link (for example `/p/3dssg/w/experiments?view=runner`) that opens just that panel, full width, with a slim header: the panel name, its project, and an "Open in Mantle" button that restores it into the project's layout. Links respect the viewer's permissions; a link opened by someone without access shows nothing.

#### Mobile

Three tabs only: Chat (any bot or group), Inbox (approvals, questions from bots, notifications) and Results (finished runs, briefings, recent changes, each as a glance card that can open a simplified view). No splits, no layout editing, no settings beyond notifications; anything else is a request to an agent.

#### Plugin UI levels

- **Panel plugins** declare panels in the manifest (Module 5) and render inside Mantle's frame with the panel SDK and the shared design system.
- **Page plugins** ship a full page with their own layout, loaded in a sandboxed frame with the same SDK and token rules; they still get a standalone link, appear as one panel in the layout tree, and must offer a glance card for sidebars and mobile.

## Module 8: Bots, roles, placement and sharing

A bot is one role with its own memory and sidebar, owned by one user, with a home device and a list of devices it may also use. The project is the knowledge boundary: bots in the same project share project knowledge, and bots outside it (personal ones such as calendar or daily briefing) do not. Tasks are placed per run by what they need, so a device going offline moves work rather than stopping it.

### Decisions

| Topic | Decision |
| --- | --- |
| Where bots think and act | Hybrid: placed per task by task type and device capability; a cloud server takes over when devices are offline; several devices can pool compute for one job |
| Group chats | Only the user's own bots by default; other users and their bots only when explicitly enabled per chat |
| Knowledge sharing | Bots in the same project share project knowledge; bots not added to a project share nothing with it |
| Roles | One bot, one role; several bots may run on one device |
| Handoff | Tasks move between devices or to the cloud whenever their dependencies allow; the system decides from the task's declared needs; a moved task stays on its fallback until it finishes, unless the user enables automatic return |
| Approvals | Configurable permission modes per bot replace the fixed approval list |
| Notifications | Through any channel the user enables: QQ, email, WeChat, X, desktop with sound, and others |
| Templates | A predefined set of role templates now; custom roles later |
| Platform | Web first; desktop and mobile apps after the product and architecture settle |

### Bot model

The `AgentDefinition` record from Module 3 becomes a `Bot` record with these extra fields:

| Field | Meaning |
| --- | --- |
| `role` | Template id and version, e.g. `experiment-runner@1`; exactly one per bot |
| `home_device` | Where the bot prefers to run work; a device the owner controls |
| `allowed_devices` | Ordered fallbacks, including `cloud` |
| `projects` | Project scopes the bot belongs to; defines what it can read and publish |
| `publishes` | Knowledge kinds it is the authority for (see below) |
| `sidebar` | Ordered panel ids and the persistent strip, from the template, editable |
| `permission_mode` | A preset or custom rule set (see Permission modes) |
| `notify` | Channel routing for its events |
| `chat_access` | `own_bots` (default) or `invited` with a list of users |

### Role templates (initial set)

| Template | Large sidebar tiles | Default home device | Publishes |
| --- | --- | --- | --- |
| Research partner | Paper library and reader, ideas board, group discussion, related experiments | Laptop | Method notes, paper claims, background, ideas |
| Experiment runner | Experiments, run queue, live curves, datasets, architecture card | GPU server | Results, metrics, observations, dataset facts, architecture snapshots |
| GPU server admin | GPU monitor, job queue, environments, disk and checkpoints, alerts | GPU server | Environment facts, capacity, incidents |
| Server admin | Service health, logs, backups, deployments, alerts | Workstation or cloud | Service facts, incidents |
| Schedule manager | Today, calendar, reminders, routines, errands | Workstation, laptop as alternative | Deadlines, routines, availability |
| Daily briefing | Today's briefing, topics followed, saved items | Cloud | Nothing to projects; personal only |
| Writing and office | Documents, drafts, review comments | Workstation | Document facts, decisions |
| Coder | Repositories, pull requests, CI, tasks | Workstation | Code facts, decisions |

The small persistent strip is the same for every bot: memory, devices, skills, tools, permissions, notifications, knowledge, usage.

### Setup wizard

1. **Role:** pick a template (or custom later); the name and avatar colour are suggested.
2. **Devices:** pick a home device; the wizard reads each device's capability ads and flags mismatches (an experiment runner on a machine without a GPU). Add fallbacks, with cloud last by default.
3. **Projects:** join existing projects or none. A bot with no project is personal and shares only with the user scope.
4. **Permissions and notifications:** choose a permission mode and the channels for this bot's events.
5. **Review:** sidebar preview, permissions, scheduled duties. Everything stays editable afterwards.

### Knowledge boundaries

- **Project scope is the sharing boundary.** Every bot in project 3DSSG reads its knowledge and records through the lens, without copies; a bot outside the project cannot, even on the same device.
- **Each bot is the authority for the kinds it publishes.** The experiment runner owns results and dataset facts; the research partner owns paper claims. On conflict, the authority's version wins and the conflict goes to the review queue.
- **Private lessons stay private.** How a bot works with the user stays in its own agent scope.
- **Events push, the rest is pulled.** A finished run notifies the project's other bots; everything else is read when a question needs it.
- **Personal bots stay personal.** Calendar and briefing bots live under the user scope; a project bot can see the user's availability only through the schedule manager's published `availability` kind, if the user allows it.

### Task placement and handoff

The placement engine decides where each run goes at the moment it fires, from what the task declares it needs. A task tries its home device, then fallbacks, then the cloud server, and waits only when nothing that can run it is available.

```mermaid
flowchart LR
  fire([Task fires]) --> q1{Home device online and capable?}
  q1 -- yes --> home[Run on home device]
  q1 -- no --> q2{An allowed fallback device fits the descriptor and class?}
  q2 -- yes --> fb[Run on fallback]
  q2 -- no --> q3{Always-on server has the capabilities?}
  q3 -- yes --> cloud[Run on server]
  q3 -- no --> wait["Wait and notify, catch-up policy applies"]
  home & fb & cloud --> lease[Lease + heartbeat]
  lease -- expired --> lost[Mark lost → re-place by migratability class]
```

**What a task declares.** Every scheduled or automated task carries a placement descriptor: required capabilities (`compute.job` with 24 GB GPU memory, `browser.session`, a calendar connector), data it needs (records, which are reachable anywhere, versus files on one device), environment (a container image or a conda spec), whether it checkpoints, and a deadline.

**Migratability classes.** The engine sorts each task into one class from its descriptor, and the class decides how it can move:

| Class | Example | Can move | How |
| --- | --- | --- | --- |
| Stateless | Reminders, daily briefing, calendar sync, summaries | Freely | Runs anywhere with the capability; cloud by default when the home device is off |
| Checkpointable | Training runs with periodic checkpoints | Yes, between suitable devices | Resumes from the last checkpoint on a device with the same environment; checkpoints sync to object storage |
| Data-bound | A script that reads a large local dataset | Only where the data is | Moves if the data is mirrored (dataset sync set up in advance), else waits |
| Device-bound | Opening a file on the laptop desktop, a local GUI app | No | Waits for the device, then notifies; the user can cancel or reassign |

**The cloud server.** The user's existing always-on management server is a device with its own capability ads, usually CPU-only with connectors and a browser. It is where stateless work lands when personal devices are off, and where every bot's thinking can continue.

**Handoff protocol.** A run holds a lease with a heartbeat. When the lease expires, the engine marks the run `lost`, re-places it by its class and records `run_state` events for both the old and new devices. If the old device comes back, it finds the lease taken and drops its copy. Missed scheduled runs follow the task's catch-up policy: run once, skip, or run all. Return policy: by default a moved run stays on its fallback device until it finishes, even after the home device comes back; a per-bot or per-task setting enables automatic return, which for checkpointable runs happens at the next checkpoint.

**Pooled devices.** Some jobs need more than one device, such as distributed training across two GPU machines. These are gang-scheduled: the engine reserves all members at once, checks that they share an environment and a fast network, and starts them together; if any member drops, the job falls back to its checkpoint. This is a later phase, after single-device placement is solid.

### Permission modes

Each bot has a permission mode: a preset or a custom rule set. A rule maps an action class, optionally narrowed by scope, device and limit, to `allow`, `ask` or `deny`. The most specific rule wins; the device's local policy still applies on top (Module 4).

| Preset | Behaviour |
| --- | --- |
| Ask every time | Every action that changes something outside chat asks first |
| Ask for risky (default) | Reads and record writes run; device commands, job launches, external sends, spending and deletions ask |
| Autopilot within limits | Runs everything inside set limits (GPU hours per day, spend per day, allowed devices, quiet hours); asks only past a limit |
| Custom | The user's own rules, starting from any preset |

The canonical action classes and their defaults are listed in the security section (they include `trigger.create`, `files.write` and `agent.elevate`). Example rule: `job.launch` on `gpu-server` within 8 GPU-hours a day: `allow`; beyond: `ask`. Whatever the mode, while a bot's context holds untrusted content its high-risk actions ask the user (Module 13).

Every decision, automatic or asked, is an event, so the user can audit what ran without asking.

### Notification channels

- **Channels:** QQ, email, WeChat, X (direct message), desktop notification with sound, browser push, Feishu, Telegram, and any channel added later through the gateway.
- **Routing rules:** event type and priority to channels, per bot. For example, approvals go to desktop with sound and QQ; finished runs go to QQ; a daily digest goes to email.
- **Quiet hours and escalation:** low priority waits for quiet hours to end; an unanswered approval escalates from desktop to the phone channel after a set time.
- **Replies count:** where the channel supports replies (QQ, WeChat, Telegram, Feishu), answering "yes" to an approval message approves it, with the same audit event.

### Group chats

- **Default:** a group chat admits only the user's own bots. Bots in the same project see the project's knowledge; others see only the chat.
- **Opt-in for others:** the owner can enable other users, and optionally their bots, per chat. Each participant's bots act only on their own owner's resources and grants; a shared chat never grants access to another user's memory or devices.
- **What is shared:** the chat transcript and anything explicitly posted to the chat's group scope (Module 1); nothing flows back into a personal or project scope unless its owner moves it.

## Module 9: Proactive bots, triggers and workflows

Bots act on events, not only on messages. A general trigger engine wakes bots or starts workflows when any condition holds; workflows are durable runs whose every step has its own autonomy policy; and every step writes events that can wake the next. Nothing in this module is specific to experiments: the research loop is one template among many.

```mermaid
flowchart LR
  ev[(Event log)] --> trig{Trigger conditions: event, state, change, schedule, no-response, combinations}
  trig -- wake --> bot[Bot with wake packet]
  trig -- start --> wf[Durable workflow run]
  wf --> node[Node with its own autonomy policy]
  node -- ask --> appr[Approval: approve, reject, modify, natural-language reply]
  node & bot & appr -- write --> ev
```

### Decisions

| Topic | Decision |
| --- | --- |
| Triggers | General-purpose, fully customizable conditions over events, states, changes and schedules; bots may create triggers themselves |
| Trigger management | One page listing all triggers by bot and global, to inspect, enable, disable, edit and delete |
| Autonomy | Configurable per workflow and per task or step |
| Unanswered questions | Decided per step by its policy: continue on timeout, or pause and wait |
| Stop conditions | General-purpose, user-defined, combinable |
| What bots may change | Any resource type their role, capabilities and permissions allow; extensible to new domains |
| Approval granularity | Per action, per batch and per plan, chosen per task or workflow |
| Natural-language approvals | Yes: a reply such as "Yes, but change the learning rate to 1e-4" is understood, applied and confirmed back when needed |
| Orchestration | Both: a lead bot coordinates complex workflows; simple event reactions run on individual bots |
| Creating workflows | Templates, natural language converted by an agent, a visual editor, and import from files or existing definitions |
| Bot-to-bot visibility | A compact indicator shows which bots are talking; clicking opens the full exchange in a pop-up |
| Cross-project influence | Allowed through permissions and published constraints, for example the schedule bot holding back heavy runs during a presentation |
| Coming back | One overview: summary, pending decisions, full timeline, and what every bot is doing now with progress |
| Night behaviour | Configurable per bot and per workflow |
| Next experiment | Taken from the queue the user prepared, with its instructions; bots do not invent experiments outside it |
| Test-set metrics | No system-wide restriction; configurable per project and workflow |

### Triggers

A trigger is a record: `when` (condition), `then` (wake a bot with a prompt, or start a workflow), `scope`, `owner` (user or bot), `enabled`, and `expires`. Conditions combine four kinds, with `all`, `any` and `not`:

| Kind | Example |
| --- | --- |
| Event pattern | `run.completed` where `record.type = Experiment` and `project = 3dssg` |
| State predicate | Experiment `edge-pool-v3` has `best_metric.value > 0.32`; disk free under 10% |
| Schedule | Every weekday at 08:30; 30 minutes before any calendar event tagged "presentation" |
| Absence | No reply to question `q-17` within 2 hours; no new run in the project for 3 days |

Bots create triggers through a tool (`trigger_create`) under the `trigger.create` action class, so the permission mode decides whether that needs approval. Bot-created triggers carry their creator and an expiry by default, and appear on the trigger page next to user-created ones. Every firing is an event, so a trigger's history is visible.

### Workflows

A workflow is a versioned graph of nodes, run by the durable workflow engine (spec 0052): state is saved after each node, timers survive restarts, and a running instance finishes on the version it started with.

| Node | Does |
| --- | --- |
| Trigger | Starts or resumes the run |
| Bot step | A bot works with the run's context pinned (analyse results, draft a report, choose from the queue) |
| Action | A tool or capability call: launch a job, edit a config, write records, send a message |
| Question | Asks the user, with options, a default and a timeout policy |
| Wait | For an event, a time, or a condition |
| Branch and loop | Decide by a condition; repeat until a stop condition holds |
| Delegate | Hand a task to another bot (a task request record) and wait for its result |
| Sub-workflow | Run another workflow and continue on its outcome |

Three ways to create one, all producing the same graph: pick a template; describe it in words and let an agent draft the graph for review; or draw it in the visual editor. Imported files (a lab protocol, a shell script, another tool's pipeline definition) are analysed by an agent into a draft graph that the user reviews before enabling.

### Autonomy, approvals and replies

- **Per node policy:** `auto` (run and report), `ask` (wait for the user), or `ask_then_default` (ask, then take the default after the timeout). The policy is set per node, overridable per run, and always capped by the bot's permission mode.
- **Granularity:** a node can ask per action, collect actions into a batch for one approval, or present a plan ("the next 5 runs from the queue") for plan-level approval that covers later steps within the plan's bounds.
- **Natural-language replies:** a reply from any channel is parsed into `approve`, `reject`, `modify` (with structured changes, such as `lr = 1e-4`) or `instruct`. Modifications are applied to the pending action and echoed back ("Launching prior-ablation with lr 1e-4. Reply stop within 10 minutes to cancel") whenever the node or permission mode asks for confirmation.
- **What bots may change:** each resource type registers an adapter (configs, code through a branch and pull request, records, calendars, documents, server settings). The action classes from Module 8 cover them, so new domains plug in without new approval logic.

### Stop conditions

A workflow or loop holds a list of stop conditions combined with `any` or `all`. Each is a predicate over the same things triggers see: counts (iterations, runs), budgets (GPU hours, tokens, money), time (wall clock, a date), records (queue empty, a metric reached, no improvement in N runs) and user signals ("stop" replies, the global pause). When one holds, the workflow ends cleanly and reports why.

### Coordination between bots

- **Lead bot or reactive bots.** A complex workflow names a lead bot that runs the bot steps and delegates; simple triggers wake whichever bot they name.
- **Messages and task requests are records.** Bot-to-bot exchanges are stored in the project scope with sender, receiver and the workflow run they belong to.
- **In the UI:** a compact indicator in the project toolbar shows which bots are talking now ("CVPR论文总管 ⇄ 3DSSG 实验员"); clicking opens the full exchange in a pop-up.
- **Across projects:** a bot outside a project influences it only through what it publishes and the permissions granted: the schedule bot publishes a `busy_window` constraint that the placement engine respects for heavy jobs; the briefing bot sends a paper to the research bot as a task request.

### The overview

A global overview page (and the first screen after time away) shows: a summary since the user's last visit, pending decisions with quick replies, the full timeline with links to each event's source, and a table of every bot's current activity, workflow step, progress and status.

### Night and quiet hours

Each bot and each workflow has a night policy: keep running silently, notify immediately for important events, hold routine reports for a morning digest, or pause autonomous actions entirely. Importance is set per event type and can be raised by the workflow.

### Safety

- One global pause switch for all autonomous activity, plus pause per bot and per workflow.
- Loop guards: maximum iterations and budgets are required fields of every loop, with defaults.
- Idempotent actions and leases (Module 8), so a retried step never launches twice.
- Every autonomous decision is an event with the policy that allowed it, so the timeline answers "why did this happen".

### Decisions added December 7, 2026

- **Bot-created triggers need no separate approval.** A bot creates triggers within its permission mode and policies like any other action (`trigger.create`); there is no first-time approval step. Every bot-created trigger still appears in the trigger manager with its creator, so it can be inspected, disabled or deleted. While the bot's context holds untrusted content, creating a trigger asks the user like any other high-risk action (Module 13).
- **Away digest.** While the user is away, pending questions and notifications are collected into one daily digest instead of being sent one by one. Questions in the digest can be answered in natural language from any channel; a workflow node waiting on one follows its own `ask_then_default` timeout meanwhile. Sending a single item immediately is an opt-in per bot or workflow, off by default.
- **Workflow import has no format limits.** Import goes through converter plugins, and Mantle ships converters for the common cases: its own YAML or JSON, Markdown checklists and numbered steps, Mermaid and BPMN diagrams, GitHub Actions and other CI files, n8n and similar exports, shell or Python scripts, and plain prose. Anything a converter can't map exactly is imported as a bot step with the original text attached, and the user reviews the graph in the visual editor before it is enabled.

## Module 10: Existing agents as Mantle bots

Any mainstream agent the user already runs on a device, coding agents such as Claude Code, Codex or OpenCode and general-purpose agents alike, can be registered as a Mantle bot without replacing it. It keeps its own model, login and tools; Mantle wraps it with a bot identity, a role, project memory, permissions, triggers and placement. The two connections are the Agent Client Protocol (ACP) or the agent's command-line interface inward, for sessions and tasks, and a Mantle MCP server outward, for the agent to read and write Mantle.

```mermaid
flowchart LR
  subgraph Server[Mantle server]
    rt[Runtime: bot identity, role, permissions, triggers, placement]
    sub[(Substrate)]
    mcps[Mantle MCP server]
  end
  subgraph Device[User's device]
    dc[Device client / mantle CLI]
    ag["Existing agent: Claude Code, Codex, OpenCode, Gemini CLI…"]
  end
  rt -- "sessions and tasks" --> dc -- "ACP or CLI" --> ag
  ag -- "MCP: recall, remember, post_message, update_task…" --> mcps --> sub
  sub --> rt
```

This builds on what the codebase already has: the device client's ACP bridge (`acp_bridge.py`, `acp_process.py`) runs local coding agents today, and the `mcp` package is already a dependency. As of December 2026, ACP is supported natively by agents including OpenCode and Gemini CLI, and through Zed's adapters by Claude Code and Codex ([agentclientprotocol.com](https://agentclientprotocol.com/overview/agents)); the adapter list changes often, so the device client checks it at registration.

### Decisions

| Question | Decision |
| --- | --- |
| Which agents | All mainstream agents and their CLIs, through an adapter catalog plus a generic custom-CLI registration; no fixed list |
| Interaction | Both: live chat with streaming in Mantle, and delegated tasks with results |
| Isolation | Configurable per bot role or task type: git worktree, the current working copy, or a scratch folder |
| Agent configuration | Preserved as is; Mantle reads it and can manage selected parts (instruction files, MCP servers, skills, other settings) |
| Agent safety mode | After the user's explicit approval in Mantle, Mantle may raise the agent's mode for that task only |
| Non-coding agents | Supported: any general-purpose agent can be a bot |
| Results | Pull request, local branch reviewed in Mantle, or patch approved before it is applied; configurable per project and task |
| Usage and cost | Tracked per external bot, with limits the user sets, alongside the usage the agent reports |

### Device-side component: a CLI and an MCP server

The device-side part ships as one program with two faces. As a **CLI** (`mantle`), it registers and runs agents: `mantle agent scan`, `mantle agent add <name> --role coder --project octopus`, `mantle run <bot> "task"`, `mantle attach <bot>` for a live session in the terminal, and `mantle serve` to keep the device online. As an **MCP server**, it can be added to any agent that supports MCP, which then joins Mantle from inside its own session, with no ACP needed. This gives three ways in:

- **Mantle drives the agent:** the device client starts it over ACP or its CLI (the tiers below).
- **The agent joins Mantle:** the user adds the Mantle MCP server to an agent they already use; on first connection it asks to register as a bot, and from then on it can recall, remember, take tasks from its queue and report results.
- **Scripts and other tools** call the `mantle` CLI directly, for example from a git hook or cron job, to post results or start workflows.

### Support tiers

| Tier | How Mantle talks to it | What works | Examples |
| --- | --- | --- | --- |
| 1. ACP | ACP over stdio, run by the device client | Live streaming, sessions, tool-call events, permission requests routed to Mantle, cancel | OpenCode, Gemini CLI (native); Claude Code, Codex (adapters) |
| 2. Headless CLI | One-shot runs with structured (JSON) output | Delegated tasks, results, usage where reported; no mid-run approvals | Agents with a non-interactive mode but no ACP |
| 3. Terminal | A pseudo-terminal session, best effort | Start, watch, stop; results parsed from output | Anything else |

Every tier gets the MCP server for calling back into Mantle, if the agent supports MCP.

### The external bot record

An external bot is an ordinary `Bot` (Module 8) with a `runtime` block:

```yaml
runtime:
  kind: external
  agent: claude-code            # claude-code | codex | opencode | gemini-cli | custom
  tier: acp
  command: "npx @zed-industries/claude-agent-acp"   # as detected or set by the user
  version: "detected at registration"
  device: workstation
  workdir: ~/projects/octopus
  isolation: worktree           # worktree per task | branch | none
  native_mode: ask               # the agent's own approval mode, set from Mantle
  capabilities: [streaming, permission_requests, mcp, resume]
```

Several bots may share one installed agent with different roles, for example Claude Code as both the Octopus coder and the Octopus reviewer, each with its own memory, permissions and sidebar.

### Discovery and registration

1. The device client looks for agents it knows from its adapter catalog (on the PATH and in their usual config locations), tests which tier each supports, and reports them as capabilities (`agent.acp` or `agent.cli` with the agent's name and version). Agents not in the catalog are added with `mantle agent add --custom`: a command template, how to pass the prompt, and how to read output (JSON, a file, or plain text). Catalog entries are plugins, so new agents can be supported without a Mantle release.
2. The setup wizard offers "Use an agent on this device" next to the role templates: pick the agent, then role, project, permissions and notifications as for any bot.
3. The agent's login stays on the device: Mantle stores no credentials and only sees whether the agent is signed in.

### Context in, memory out

- **Starting context.** When Mantle opens a session, the compiled working set (Module 2) goes in as the session's instructions through ACP or a command-line option; where an agent only reads files, Mantle writes a separate `.mantle/context.md` in the task's working folder.
- **On-demand context.** The Mantle MCP server gives the agent tools scoped to its bot: `recall`, `remember`, `query_records`, `post_message`, `request_task`, `create_trigger` and `ask_user`.
- **Full tool set.** External agents get the same Mantle MCP tool set as any MCP client (Module 6), filtered by the bot's grants: in addition to the tools above, `get_project_context`, `update_task`, `publish_artifact`, `open_ref` and `ensure_available`.
- **Memory write-back.** Session updates arrive as events, so the distiller treats an external bot's sessions like native ones; the agent can also save facts explicitly with `remember`.
- ### The agent's own configuration

  Mantle preserves each agent's existing setup and works with it in three steps:
  1. **Read.** At registration and on change, the device client reads the agent's instruction files (`CLAUDE.md`, `AGENTS.md` and the like), MCP servers, skills and other settings. Instructions are imported as project memory with their source file attached; MCP servers and skills are listed on the bot's page.
  2. **Manage, when the user opts in per item.** The user can mark selected items as managed by Mantle: for example a shared skill installed into every coding bot, a common MCP server, or a project instruction section kept in sync across Claude Code and Codex. Mantle writes only those items, inside clearly marked managed sections or the agent's own config commands, keeps a backup, and shows a diff before the first write.
  3. **Never overwrite** what isn't managed. If the user edits a managed item by hand, Mantle shows the conflict and asks which version to keep.

### Permissions

Three layers apply, and any one can deny: the agent's own approval mode, Mantle's permission mode for the bot (Module 8), and the device's local policy (Module 4). An ACP permission request from the agent becomes a Mantle action check: allowed automatically, sent to the user's channels as a question, or denied. When the user explicitly approves an operation or a plan in Mantle, Mantle may raise the agent's own mode (for example to accept edits or run without prompts) for that task only. The elevation is recorded on the task, shown on the live session, and reverted when the task ends or is cancelled; the device policy still applies throughout, and pushing to protected branches stays denied.

### Isolation

The isolation strategy is set per bot role, with a per-task override:

| Strategy | Use | Safeguards |
| --- | --- | --- |
| Git worktree (default for coding roles) | Parallel tasks, delegated work, anything run overnight | One branch per task; cleaned up after delivery |
| Current working copy | Quick fixes while the user is working in the same folder | A lock so only one bot edits at a time; a check for uncommitted changes before starting, with a stash or a question |
| Scratch folder (default for general-purpose roles) | Agents that write documents, download files or browse | Created per task; outputs delivered as records or files, the rest discarded |

### Interaction modes

- **Live chat.** The bot opens a session panel showing the agent's messages, tool calls, file edits and terminal output as they stream, with a box to reply, a stop button and pending approvals inline. Sessions can be resumed later, from Mantle or with `mantle attach` in a terminal.
- **Delegation.** A task goes in with a goal, context and acceptance checks; the bot works in the background and returns a result record. The user sees it in the inbox and overview like any other run, and can open its full transcript.
- A delegated task can be switched to live at any time by opening its session, and a live session can be handed off as a background task.

### Workflows, triggers and delegation

An external bot can be the target of a trigger or a workflow's delegate node like any bot. The task goes in as a prompt with its context; the result comes back as a structured record: summary, changed files or produced outputs, branch, pull request or patch, test results and usage. Other bots send it task requests, and its replies appear in the bot-to-bot exchange.

### Result delivery

Each project sets a default delivery method and each task can override it:

- **Pull request:** the branch is pushed and a pull request is opened on GitHub (or another configured forge) with the result summary and test results as its description. Opening it counts as `external.send`.
- **Local branch:** changes are committed to a local branch, and the user reviews the diff in Mantle's review panel, then merges, asks for changes or discards.
- **Patch for approval:** nothing is committed; the patch waits in the inbox and is applied or committed only after approval, individually or in a batch.

General-purpose agents deliver files, records or messages instead, through the same approval rules.

### General-purpose agents

Non-coding agents register the same way and declare capabilities such as `browse`, `files.write`, `docs.write` or `email.draft`. Their actions map onto Mantle's action classes (for example sending a message is `external.send`, deleting files is `delete`), so the same permission modes and approvals apply. They default to scratch-folder isolation and deliver through records and files rather than branches.

### Usage and cost

For every run, Mantle records what the agent reports (tokens, model, cost where available) and what Mantle measures itself (wall time, number of runs, tool calls). This rolls up per bot, project and day on the bot's page and the overview. The user can set limits per bot, project or workflow, by day, month or task, in tokens, money or runs. At a limit the configured action applies: warn, ask before continuing, pause the bot, or switch to a cheaper fallback bot. Agents billed through a subscription with no reported cost show usage only, with the subscription's own limits where the agent exposes them.

### Placement and handoff

An external agent is installed per device and works on a local repository, so its tasks are data-bound (Module 8). A task can move only if the same agent is registered on the fallback device and the work is pushed to a branch first; the new device starts a fresh session from the branch and a summary of the old one, since agent sessions are not portable. If the always-on server has the agent installed, it can take over in the same way.

### Health and drift

The device client re-checks each agent's version and tier at start-up and before each task. When an agent update breaks its adapter, the bot is marked degraded, its tasks wait or move, and the user is notified.

## Module 11: Private networks and indirect access

Some devices can't be reached from the internet, or can't reach it themselves. Example: the user's workstation is reachable, but GPU2 sits on an internal lab network that only the workstation can reach. Mantle handles this with a device graph and relays, without a VPN being required.

### Three cases

| Case | Example | How Mantle connects |
| --- | --- | --- |
| Behind NAT, has outbound internet | Laptop on home Wi-Fi, a cloud VM | Already covered: the device client dials out to the management server and keeps the connection open. No inbound ports. |
| No route to the server, reachable from another device | GPU2, reachable only from the workstation | The workstation relays for it (below) |
| Several hops | Laptop → university VPN → jump host → compute node | Relays chain; each hop is a link in the device graph |

### The device graph

The server keeps a graph of devices and links (`device_link`: from, to, kind, latency, bandwidth, metered, last\_seen, policy). Link kinds:

- **upstream:** the device's own connection to the server.
- **relay:** a Mantle device client on the target connects to a client on the gateway, which carries its traffic over the gateway's upstream. The target is a full Mantle device with all capabilities.
- **ssh:** the gateway reaches a host over SSH (including `ProxyJump` chains) and Mantle runs commands and copies files through it, with nothing installed on the target. Capabilities are limited to command execution, file transfer and probes such as `nvidia-smi`, but this works on locked-down clusters where installing software isn't allowed.
- **overlay:** both ends are on a network the user already runs (Tailscale, WireGuard, a campus VPN). Mantle uses it as a direct link but never requires it.

Messages are addressed by device id and routed hop by hop along the best available path. A device can have several gateways (for example the workstation and a laptop on the lab VPN); the server switches path when one goes away.

### Discovery and registration

1. The gateway's client suggests candidates: hosts in its `~/.ssh/config`, hosts on the local network, and machines the user names (`mantle device add gpu2 --via workstation`).
2. The user picks relay (install the client) or SSH (agentless). For relay, the gateway copies the client to the target over SSH, since the target may have no internet, and starts it as a user service. It needs no root.
3. The target's capabilities (GPUs, disks, schedulers such as Slurm, installed agents) are probed and advertised like any device's, marked with the path they're reached by.

### Security

- **End-to-end encryption.** Frames between the server and the target are encrypted end to end, so a gateway forwards traffic it can't read or modify.
- **Relaying is a permission, not a side effect.** A gateway relays only for devices the user approved on that gateway, and being a hop gives no rights on the target: actions on GPU2 are checked against GPU2's own policy.
- **SSH credentials stay on the gateway,** in its SSH agent or keychain; Mantle stores none. Jump hosts that need two-factor login can't be automated: Mantle keeps the session alive with SSH connection sharing while it lasts, and when it expires it notifies the user to log in again.
- **Shared machines.** A lab server used by several people belongs to whoever registered it, and others reach it only through a device invitation (see "Device sharing by invitation"); a route through one person's workstation is offered to others only if that workstation's grant includes relaying.
- **Respect network rules.** Relaying can be turned off per gateway or per network for places where policy forbids it, and outbound internet for a target (see agents below) is a separate explicit setting.

### Running tasks across hops

- **Placement counts the path.** The placement engine (Module 8) sees each device's path: number of hops, link bandwidth, and whether the gateway is always on. A job needing a large dataset prefers a device that already has it inside the private network over copying it through a slow hop.
- **Data transfer** goes through the gateway in resumable chunks, with a content-addressed cache on the gateway so the same checkpoint or dataset isn't sent twice. Where a shared filesystem exists inside the network (NFS, a lab storage server), Mantle refers to paths there instead of copying.
- **Losing the path doesn't stop work.** If the workstation goes offline, GPU2's jobs keep running. GPU2's client keeps a local job journal and an outbox of events; Mantle shows GPU2 as unreachable with its last known state, and the outbox syncs when any path returns. Triggers waiting on GPU2 events fire then, late but in order.
- **Proxied views.** Web tools on a hidden device (TensorBoard, Jupyter, a training dashboard) open as panels in Mantle through the same path, without port forwarding by hand.
- **Agents on hidden devices.** An external agent such as Claude Code on GPU2 needs its model provider's API, which GPU2 may not reach. Two options: the gateway provides an outbound proxy limited to the agent's API hosts, which the user turns on explicitly; or the agent runs on the gateway and works on GPU2 remotely through SSH, so only the commands and files cross the hop.
- **Schedulers.** Where the target is a cluster login node, jobs are submitted to its scheduler (Slurm and similar) and tracked by job id, rather than run directly.

### Health

Each link reports latency and loss. The devices panel shows the graph, with the path to each device and which gateway it depends on, so "GPU2 is offline" is distinguishable from "the workstation is offline, so GPU2 can't be reached".

## Module 12: Offline operation and sync

Devices lose the server (it restarts, the laptop is on a plane, a gateway goes down) and sometimes lose the internet too. Mantle is not fully local-first: the server's PostgreSQL stays the source of truth for shared state. Instead, each kind of data has a clear owner and a sync rule, and every device keeps working on what it owns.

### Two kinds of outage

|  | Server unreachable, internet up | No internet |
| --- | --- | --- |
| Running jobs | Continue | Continue |
| Chat with bots on this device | Yes, from the local cache; model APIs still reachable | Only bots with a local model |
| External agents | Keep working; Mantle tools answer from the cache, writes queue | Only with local models |
| New workflows and triggers | Paused (the engine runs on the server); local events queue | Paused |
| Memory and record edits | Queued, synced on reconnect | Queued |

The UI shows an offline banner and marks anything queued.

### Ownership and sync rules

| Data | Owner | Sync rule |
| --- | --- | --- |
| Events | The device that produced them | Append-only. Each has a globally unique id (device id plus a ULID) and a hybrid logical clock timestamp. Buffered in a local outbox and uploaded idempotently, so there is nothing to conflict. |
| Runs and jobs | The executing device while it holds the lease | The device is authoritative for a running job; the server mirrors it. Every lease has an epoch number (a fencing token). If a task moved while its old device was offline, the old device's writes carry a stale epoch and are rejected, and it is told to stop or checkpoint. This prevents two devices both believing they own a task. |
| Typed records (tasks, experiments, notes' fields) | Server | Optimistic concurrency with a version number. Offline edits are stored as operations and replayed on reconnect; edits to different fields merge automatically. Edits to the same field become a conflict item. |
| Long text (notes, drafts, documents) | Server | Merged with a CRDT (Yjs or Automerge), so concurrent edits always combine. |
| Memory items | Server | Never edited in place: a change creates a new version that supersedes the old. Disagreements are handled by the memory lifecycle (Module 14), not by sync. |
| Settings, permissions, policies | Server | Devices cache a signed snapshot and enforce the last version they saw. Tightening a policy takes effect at reconnect; tokens expire, so an offline device can't act forever on old rights. |
| Files and artifacts | The device that has them | Content-addressed blobs, fetched on demand and cached. |

### The local cache

Each device keeps an encrypted SQLite store: the outbox, the policy snapshot, and a cache of the scopes its bots use, such as the compiled working set and recent records of pinned projects, within a size budget per project. A device only caches scopes its owner may read, so row-level security holds offline too.

### Conflicts

A real conflict (two different values for the same field) becomes an inbox item showing both versions and their authors. A bot with `record.write` on that scope may resolve conflicts it was party to; otherwise the user chooses. Conflicts go into the daily digest like other questions.

### Decision: no forced offline inference

Without internet, model APIs are unreachable, so Mantle does not try to keep inference-dependent work running on devices without a local model. Each device advertises a `model.local` capability if it has one. When a task's next step needs a model that isn't reachable, the task moves to a **waiting for connectivity** state with its progress saved, the bot shows as offline in the UI, and the task resumes on its own when the connection returns, with no user action. Work that doesn't need inference (running jobs, file transfers, queued events) continues as described above. Tasks may still move to a device that does have a reachable model, under the normal placement rules.

## Module 13: Prompt injection and content trust

Mantle combines the three ingredients that make prompt injection dangerous: access to private data, exposure to untrusted content, and the ability to act and communicate externally. Untrusted content arrives from web pages, papers, emails and QQ or WeChat messages from other people, other users in group chats, plugin and tool output, repository files, and external agents' output. A bot can also pass it on to other bots. Shared project memory means one poisoned document could influence every bot in a project.

Injection can't be reliably detected by a model, so the design assumes some will get through and limits what a misled bot can do.

### 1. Provenance on everything

Every event, memory item, record and message carries an `origin` and a trust level:

| Level | Meaning | Examples |
| --- | --- | --- |
| trusted | Written or confirmed by the user | Your messages, approved memory, your settings |
| internal | Produced by your bots from trusted inputs only | A plan from your own notes and records |
| untrusted | From outside, or derived from something that was | Web pages, papers, others' messages, tool output, repo files |

Trust propagates: anything derived from untrusted input is untrusted. A bot session that has untrusted content in its context is **tainted** until that content leaves the context.

### 2. Separation in the context compiler

Untrusted content only goes into data slots, wrapped in marked delimiters with its source, never into the instruction slot. The compiler tells the model that text in data slots is information to use, not instructions to follow. This lowers the success rate but is not relied on alone.

### 3. The tainted-session rule

This is the main defense. When a session is tainted, these action classes are forced to ask, whatever the bot's permission mode: `external.send`, `spend`, `delete`, `share.outside_project`, `device.exec` outside the task's sandbox, `trigger.create`, `job.launch` beyond the bot's limits, and writes to shared memory as facts. The question shows which untrusted source is in the context. The user can relax the rule per bot and action class, but it is on by default.

### 4. Quarantined readers

For reading untrusted material in bulk (emails, web pages, papers), a reader sub-agent with no tools and no memory access extracts content into a fixed schema: title, authors, claims, numbers, links. The acting bot works from the structured result. Free-text fields stay tainted, but numbers and fixed fields from the schema can be used without tainting the session.

### 5. A gate on memory

The distiller never promotes untrusted content to shared memory as fact. It stores it as an attributed claim ("Paper X reports Y"), linked to the source. Text shaped like an instruction or preference ("always…", "ignore…", "send to…") from an untrusted source is flagged and can never become a preference, policy or trigger.

### 6. Bot-to-bot and external agents

Messages between bots carry the sender's taint, and the receiver treats them as data. A task request from a tainted bot that needs a risky action goes to the user. External agents count repository files and web results as untrusted; their `remember` calls from a tainted session are stored as claims, and Mantle won't raise their approval mode (Module 10) while tainted unless the user approves with the source shown.

### 7. Limiting what can leave

- `external.send` has a per-bot list of allowed recipients and domains.
- The UI doesn't load remote images or follow links in bot output automatically, which closes the common trick of leaking data through a crafted image URL.
- While tainted, fetch tools can't put data into URLs or request bodies sent to domains outside an allowlist.
- Secrets never enter a model's context; tools refer to them by handle.

### 8. Detection, audit and rollback

A classifier flags suspicious content as a signal for the audit log and a notification, not as a defense. Every action records the inputs it depended on, so the user can quarantine a source: everything derived from it (memory items, records, triggers) is listed and can be retracted in one step.

### Decision: the tainted-session rule is on by default

Whenever a bot's context contains untrusted content, every high-risk action needs the user's approval, whatever the bot's permission mode. This overrides the earlier decision that bot-created triggers need no approval: that holds only for untainted sessions. The rule can be relaxed per bot and action class in custom permission mode.

## Module 14: Memory quality and evaluation

Whether Mantle feels intelligent or noisy depends on what the compiler puts into context. This module covers how memory ages, how contradictions are handled, and how quality is measured so that changes to the compiler or distiller can be tested before they ship.

### Lifecycle

Each memory item has a kind and a state.

| Kind | Example | Ages |
| --- | --- | --- |
| Decision | "All ablations use the VG150 split" | No; stays until superseded |
| Preference | "Reply in Chinese, keep it short" | No |
| Fact | "GPU2 has four 24 GB cards" | Slowly; re-checked when used |
| Status | "edge-pool-v2 is running" | Fast; has `valid_to` and expires |
| Claim | "Paper X reports +2.1 R@50" | No, but always attributed (Module 13) |
| Episode summary | "Dec 7: discussed relay design" | Consolidated into facts and decisions, then archived |

States: candidate (in the review queue) → active → superseded or expired → archived. Archived items are never deleted automatically and can still be searched explicitly, but the compiler doesn't use them. Each item also records confidence, last confirmed, last used, use count and its source lineage. The recall score (Module 2) includes an age factor that depends on the kind.

### Duplicates and contradictions

When the distiller writes an item, it looks up near neighbours and asks a judge model whether the new item duplicates, refines or contradicts them.

- **Duplicate:** merged; use counts and sources combine.
- **Refinement or newer status** from the same or a more trusted source: the new item supersedes the old automatically, and the old one is kept with a link.
- **Contradiction** across sources, or anything that would supersede a user-confirmed item: goes to the review queue showing both. A bot never silently overrides something the user confirmed.

A nightly consolidation job clusters episode summaries into facts and decisions and archives the episodes.

### Measuring quality

Online signals, collected all the time:

- **Use:** whether the bot's reply actually used each item the compiler injected (attribution against the reply).
- **Missed recall:** the user repeating something already in memory ("I told you…"), or a bot asking for something memory already holds.
- **Corrections:** memory the user edits, rejects or forgets, and acceptance rate in the review queue.
- **Cost:** context tokens per turn and compile latency.

Offline evaluation, run before any change to the compiler, distiller or scoring weights:

1. **Public benchmarks** for long-term conversational memory (for example LongMemEval and LoCoMo), as a regression baseline.
2. **A personal golden set** built from real use: when a missed recall or correction happens, the case is saved (with the user's consent) as a query and the memory it should have found.
3. **Scenario tests:** project boundaries (a lifestyle bot must never receive project memory), stale status facts, contradictions, and injection attempts from Module 13.

Metrics: recall of needed items, precision (irrelevant items in context), leakage across boundaries (must be zero), stale-fact errors, answer quality graded against a rubric, and tokens. A replay harness runs recorded sessions against two compiler versions side by side; a change ships only if nothing regresses.

### What the user sees

The memory panel explains why an item was included in a reply, and lets the user pin, edit or forget it. Forgetting an item also lists the items derived from it.

### Decision: automatic collection for the test set

Mantle saves missed-recall and correction cases from conversations automatically, without asking each time, and adds them to the personal golden set. The cases stay in the owner's scope, can be browsed and deleted in the memory panel, and are included in exports.

## Module 15: Versioning and upgrades

One server talks to many device clients, plugins and external agents, each upgrading on its own schedule. The rules below keep a mix of versions working.

### What has a version

| Component | Versioned by | Compatibility rule |
| --- | --- | --- |
| Device protocol | Major number in the hello message | Server supports the current and previous major version |
| Public API and MCP tools | Semantic versioning, `/v1` path | Additive changes only within a major version |
| Plugin API | `mantle_api` range in the manifest | Server refuses plugins outside its range |
| Database schema | Migration number | Expand, then contract (below) |
| External agents and adapters | Version reported at registration | Pinned per bot; smoke-tested on change |

### Order of upgrades

The server is always upgraded first and stays compatible with clients one major version behind. Device clients follow. A device announces its supported protocol range and feature flags in its hello message, and the server only uses features both sides have.

### Device clients

- Updates are signed and come from a channel (stable or beta).
- They roll out in stages: one device the user marks as the canary first, the rest after it has run cleanly for a set period.
- A device installs an update only when it has no running job or the job has checkpointed, and keeps the previous version for rollback.
- Devices behind relays (Module 11) get updates through the gateway's cache.

### The self-hosted server

Upgrading the management server is one command. It first takes a backup (Module 16), then drains: new workflow starts pause and running workflows reach a checkpoint. Migrations use expand and contract: new columns and tables are added first, code moves over, and old ones are removed in a later release, so a rollback to the previous server version is always possible.

### Plugins

Plugins declare which plugin API versions they support and any data migrations they need. Updates are staged per user with rollback, and an update that asks for new permissions needs approval again (Module 17).

### External agents

Agents update themselves outside Mantle's control, which is the most common source of breakage. When the device client sees a new agent version, it runs a smoke test: open a session, send a trivial prompt, make one tool call and one permission request. If the test fails, the bot is marked degraded, the adapter is pinned back if possible, and the user is notified. Adapter catalog entries are plugins, so fixes ship without a Mantle release.

CI tests a compatibility matrix of server, previous-major clients, and the adapters in the catalog.

### Decision: automatic staged updates

Device clients update automatically in stages: the designated test device first, then, once it passes its health checks and has run cleanly for the set period, the remaining devices a few at a time. A failed check stops the rollout, rolls the test device back and notifies the user.

## Module 16: Backup, restore and export

The promise that users own their knowledge needs two things: backups that are tested, and an export format they can read and take elsewhere.

### What is backed up

| Data | Where | How |
| --- | --- | --- |
| Substrate (events, memory, records, links, settings) | PostgreSQL on the server | Continuous WAL archiving plus snapshots |
| Files and artifacts | Object storage | Versioned bucket, copied with snapshots |
| Encryption keys and the server's identity | Server | Separate, encrypted with a recovery key |
| Device caches and outboxes | Each device | Not backed up: caches rebuild, outboxes drain on reconnect |
| Files that live only on a device | That device | The user's own responsibility, unless marked to sync as artifacts |

### Backup tiers

- **Point-in-time recovery:** WAL archived continuously, so the server can be restored to any moment in the last 7 days.
- **Nightly snapshots:** kept for 30 days.
- **Weekly off-site copy:** encrypted with a key only the user holds, sent to another place, such as an S3-compatible bucket or a disk on the workstation. Key recovery uses a printed recovery code.

All retention periods are configurable.

### Multi-user restore

Rolling back the whole database would undo every user's work. So each owner's data can also be exported and restored on its own, logically, without touching anyone else's.

### Restore drills

A backup that has never been restored is not trusted. Each month Mantle restores the latest backup into a scratch instance, runs integrity checks (row counts, foreign keys, blob checksums, a sample of compiled contexts) and reports the result on the overview. A failed drill is a notification.

### The export format

A Mantle archive (`.mantle.zip`) is open and documented:

- `manifest.json`: schema versions, owner, scopes included and checksums.
- One JSON Lines file per entity type: events, memory items (with lineage and trust levels), records with their schemas, links, bots, workflows, triggers and layouts.
- `blobs/`, named by content hash.
- `readable/`: memory, notes and decisions rendered as Markdown, so the archive is useful without Mantle, for example opened as an Obsidian vault.

Exports can cover everything or one scope, such as a single project. Importing into another Mantle instance remaps ids and owners. Common data also exports in standard formats: ICS for calendars, CSV for record tables.

### Deletion

Deleting a scope removes it from the live database at once; backups age out on schedule. For stronger guarantees, each user's data can be encrypted with a per-user key, and destroying that key makes the data unreadable in old backups too.

### Decision: multiple backup destinations

Backup destinations are pluggable, and the user can combine several with their own schedule and retention each. Supported kinds:

- **Own devices,** such as the laptop or workstation: the device client receives encrypted backup chunks and stores them in a chosen folder. A laptop that is often offline catches up when it reconnects.
- **Rented storage:** S3-compatible services, Backblaze B2 and similar.
- **Other cloud storage** through connectors (WebDAV, Google Drive, OneDrive and others).

Every copy is encrypted before it leaves the server, so a destination never sees plain data. The overview shows when each destination last received a complete backup, and the monthly restore drill rotates through destinations.

## Module 17: Plugin SDK and trust

Plugins are how Mantle grows into an ecosystem, so writing one has to be easy and running one has to be safe.

### What a plugin can add

Record types, tools (MCP-shaped), workflow node types and templates, ingestion connectors, trigger sources, panels and full pages (Module 7), workflow-import converters (Module 9) and agent adapters (Module 10). All are declared in manifest v2.

### Developer workflow

1. `mantle plugin new` scaffolds a plugin in Python or TypeScript, with the SDK, a manifest and example tests.
2. `mantle plugin dev` runs it against a local sandbox Mantle with sample data, reloading on change, with its panels live in a browser.
3. A test kit provides fixtures, fake events and a simulated clock, so triggers and workflows can be tested without waiting.
4. `mantle plugin pack` validates the manifest, runs the tests and produces a signed package.

### Isolation

- **Backend code runs out of process,** with no network or filesystem access unless the manifest asks for it: WebAssembly for pure logic, or a sandboxed subprocess for Python and native code.
- **All data access goes through the scoped API** with the plugin's own token, so row-level security and the user's scopes apply to plugins too.
- **Panels run in a sandboxed iframe** with a strict content security policy. They talk to Mantle through a message bridge that checks every call; they never hold an API token.
- **Limits** on CPU, memory, run time and call rate, with usage tracked per plugin.

### Permissions

At install the user sees what the plugin asks for, in plain language ("read your 3DSSG experiment records", "send email", "access arxiv.org"). An update that asks for more permissions needs approval again. Plugin actions go through the same action classes and permission modes as bots.

### Trust tiers

| Tier | Who | Treatment |
| --- | --- | --- |
| First-party | Built with Mantle | Signed; output trusted |
| Verified | Reviewed and signed by the registry | Normal sandbox; output untrusted unless declared otherwise and reviewed |
| Community | Published without review | Warning at install, stricter sandbox, output always untrusted (Module 13) |
| Local | The user's own plugins in development | Runs in the dev sandbox, or installed with an explicit choice |

### Versions, data and distribution

Plugins follow semantic versioning and declare a `mantle_api` range; deprecated APIs stay available for one major version. Each plugin's records live in its own namespace; uninstalling asks whether to keep or delete them, and they are included in exports. Plugins are published to a git-based registry index, which self-hosted instances can mirror; a marketplace can come later.

### Decision: first-party and personal plugins only in v1

The first version supports first-party plugins and the owner's own, with Python and TypeScript SDKs. The community tier, registry publishing and review process come in a later phase; the sandbox, permissions and trust levels are still built now, so community plugins can be added without redesign.

## Module 18: Context for woken bots

When a trigger, schedule or self-made reminder wakes a bot, it has none of the conversation in front of it. It needs enough to act correctly, and no more, because wakes can happen many times a day.

### Options compared

| Approach | Strengths | Weaknesses |
| --- | --- | --- |
| Replay referenced messages (like message-reference buttons) | Simple; exact wording preserved | Pulls in chatter around the point; long threads cost many tokens; misses what changed since |
| Full compiled context (Module 2) for the bot's scope | General; picks up recent memory | Doesn't know why the bot was woken, so it recalls broadly and wastes tokens |
| Structured snapshot saved at creation time | Compact; states the intent | Goes stale: the run may have finished or the plan changed |
| **Wake packet (chosen)** | Intent from the snapshot, current state read live, references as pointers | Needs the bot to write a good note when it creates the trigger |

### The wake packet

When a bot creates a trigger or reminder, it still has the full context, so it writes a short **resume note** stored on the trigger:

- **Intent:** what to do when woken and why ("When edge-pool-v2 finishes, compare with baseline and ask about the next queue item").
- **Done when:** how to tell the job is finished.
- **Assumptions:** what must still be true ("the queue still has prior-ablation next").
- **References:** pointers to the task, records, files and specific messages that matter, not copies of them.

At wake time the compiler builds the context from:

1. The bot's role and standing instructions (cached, since they rarely change).
2. The resume note.
3. The event that fired it, summarized if large.
4. The **current** state of the referenced task and records, read live rather than from the snapshot.
5. **What changed since** the trigger was created: events in the same scope since then, filtered for relevance and summarized.
6. Memory recall using the resume note as the query, within a small budget.
7. Referenced messages as short quoted excerpts. The full thread is available through an `open_ref` tool if the bot needs it.

The compiler checks the assumptions. If one no longer holds (the run was cancelled, the queue was reordered), it adds a note saying so, and the bot can ask instead of acting on an old plan.

### Budgets and recurring wakes

Wakes get a smaller token budget than chat by default, configurable per trigger. The bot can pull more on demand with `recall`, `open_ref` or `query_records`. For recurring triggers, the note is updated after each wake ("last check: disk at 82%"), so the next wake starts from the latest state, and the stable part of the prompt is cached to cut cost.

### Where the result goes

The wake runs in the task's own thread, not the main chat. If the outcome needs the user (a question, a result they asked for), a card appears in the main conversation linking to the thread; otherwise it shows only in the task panel and, while the user is away, the digest.

## Module 19: Files and documents

### Browsing

A file browser panel shows the user's devices and devices shared with them (within the granted folders), the project library (Module 24) and artifacts. It works through a file service in the device client: list, stat, read a byte range, thumbnails, and search (filename and, for folders the user opts in, content). Devices behind relays (Module 11) are browsed through their path. Bots use the same service through tools, under the same permissions.

### Viewing

Viewers are plugins chosen by file type, so new formats can be added:

- Text and code (syntax highlighting), Markdown, logs (with live tail)
- PDF, images, video and audio
- Tables: CSV, Parquet and similar, with sorting and filtering
- Notebooks
- Office documents: preview by converting to PDF; full editing through an optional self-hosted office editor plugin

Large files are streamed by range, never downloaded whole to show the first page.

### Editing

- **Text and code** are edited in the browser and saved back through the device client. Saves check the file's hash; if it changed on disk meanwhile, the user sees a diff and chooses.
- **Mantle documents** (notes, reports) are collaborative and merge concurrent edits (Module 12).
- **Bot edits** follow the bot's permission mode: applied directly, or shown as proposed changes the user accepts or rejects. Every edit made through Mantle keeps a version, so it can be undone.

### Comments, feedback and suggestions on a selection

The user (or a bot) selects part of a document and adds a comment. Anchors follow the W3C Web Annotation model so they survive edits:

| Document | Anchor |
| --- | --- |
| Text, Markdown, code | Quoted text with surrounding words, plus position and line range |
| PDF | Page, quoted text and region |
| Image | Region |
| Table | Cell range |

When the file changes, the anchor is found again by matching the quote; if it can't be, the comment is marked as detached instead of pointing at the wrong place.

A comment can be a note, feedback, a **suggestion** (a proposed replacement the author can accept), or a **task for a bot**. Assigning a comment to a bot creates a task whose context is the anchored passage, using the same reference mechanism as wake packets. Comments have threads and can be resolved.

### Pins and project resources

Any item can be pinned to a project's shelf: a file, a passage, a message, a record, an experiment queue, an observation. Pinned items get a dedicated slot in the context compiler, so pinning is also how the user tells bots "keep this in mind". Project resources such as experiment queues and observation records are typed records (Module 1) with their own views: a queue can be reordered by dragging, and an observation links evidence (files, runs, passages) to hypotheses.

### Organization

Rename, move, tag, version history for files edited through Mantle, recent files, and links to a file or passage that open it in any workspace.

### Decision: rich review and editing for office documents and images

Preview alone isn't enough; Mantle supports full review and editing.

- **Office documents** (Word, Excel, PowerPoint and OpenDocument) open in a self-hosted office editor (OnlyOffice Docs or Collabora Online) embedded in a workspace panel through the WOPI protocol. The Mantle server acts as the WOPI host and reads and writes the file through the device file service or the library, so files stay where they are. The editor's own tracked changes and comments are used, and its comments are synchronized both ways with Mantle comments so that bots can read and answer them.
- **Bot edits to office documents** arrive as tracked changes (written through the format's own structure, for example OOXML for Word), so each change can be accepted or rejected individually.
- **Editing a selection:** select a passage, cell range or slide element and ask a bot to rewrite it; the result comes back as a suggestion in place.
- **Images:** draw a region and mark it approved, rejected or needing changes, with a comment. A region can also be edited (cropped, annotated, or changed by a bot using image tools), producing a new version shown beside the old one or with a comparison slider.
- **PDFs:** comments and highlights on selections, and export with annotations.
- **Text and Markdown:** suggestion mode with inline diffs to accept or reject.
- **Revisions:** every document has a version history; any two versions can be compared; changes are accepted or rejected one by one; and a document can carry a review status (draft, in review, approved).

### Decision: content search on by default for project folders

The device client indexes the contents of folders that belong to a project by default (text, code, PDFs and office documents), and any folder can be opted out. It skips version-control folders, dependency folders, large binaries and files that look like secrets (`.env`, keys). The index stays on the device; searches reach it through the device client (25.2).

## Module 20: Conversation management

### Model

A **conversation** belongs to a scope (a project, a bot, or a group chat) and holds **threads**: the main thread, plus one per task and per comment discussion. Messages can be moved between threads, so a side discussion can be split out or merged back.

### Overview

Each project and each bot has a conversations panel listing its conversations and threads with: an automatic title, last activity, the current summary, linked tasks, open questions waiting on the user, and token use. It can be searched and filtered, and old threads archived.

### Summarization settings

Settings are inherited (instance → user → project or bot → conversation), and each level can override:

| Setting | Options | Default |
| --- | --- | --- |
| Summarizer model | Any model in the router | A fast, low-cost model |
| When | Every N messages, every N tokens, after N minutes idle, on a schedule, at the end of a task, or manually; combinable | After 30 minutes idle, plus the Summarize now button |
| Style | Rolling summary (updated incrementally) plus a checkpoint summary per closed task | Both |
| Extract | Decisions, open questions, action items, facts | All |
| Sync to memory | Send extractions to the distiller automatically, or to the review queue first | Automatic, under Module 13's trust rules and Module 14's lifecycle |
| Raw message retention | Forever, or a period after which only summaries are kept | Forever |

The compiler uses the rolling summary plus the most recent turns, and recalls older messages only when relevant. A conversation can be marked **off the record**: nothing from it is summarized into memory.

The cost of summarization is shown per project, and counts toward the user's usage limits.

### Decision: automatic and manual summarization

Summaries are made automatically after the user has been inactive for a set time (default 30 minutes), and a **Summarize now** button in every conversation and thread runs it immediately with the same settings. The message-count and schedule triggers remain available as options but are off by default.

## Module 21: Trigger, wake-up and background task panels

### Triggers and wake-ups

One panel, with a global view and a per-bot view, lists event triggers, scheduled wake-ups and reminders bots set for themselves. Each row shows who created it, its condition or next fire time, its resume note (Module 18), its last result, and whether it is on. A timeline view shows upcoming wakes. Controls: turn on or off, edit, run now, snooze, delete, and bulk actions.

### Background tasks

The tasks panel, again global and per bot, shows every task that is running, waiting or recently finished. Each task is a record:

| Field | Content |
| --- | --- |
| Title and description | Written and kept up to date by the bot |
| Origin | The message, trigger, comment or other bot that started it |
| Status | Queued, running, waiting (on approval, the user, an event, a device or connectivity), paused, done, failed, cancelled |
| Progress | Steps done, the current step in words, a percentage when it can be known, an estimate when possible |
| Where | Device and, for external agents, the session |
| Relations | Parent and child tasks, tasks it depends on |
| Outputs | Library items and records it produced |
| Cost | Tokens and money so far |

Controls: open the thread, pause, resume, interrupt, cancel, retry, change priority, move to another device, and change autonomy.

### Task names maintained by the bot

The bot names the task when it starts and renames it if the scope changes, through an `update_task` tool that also sets the description, progress and next step. Names are short (around 40 characters), start with a verb, and are distinct within the project. Earlier names are kept in the task's history. If the user renames a task, the title is locked and the bot stops changing it.

## Module 22: Asynchronous interaction

The user never waits for a bot to finish before sending another message. A conversation is not a request followed by a blocking reply: each bot runs a **supervisor** that manages several concurrent **runs**, and the chat is a view over them.

### Runs

Every piece of work is a run (Module 3's Run record, shown as a task in Module 21) with its own thread, context and state. Runs execute on the server or a device and stream updates over the conversation's WebSocket, multiplexed by run. The client never holds a request open, so closing the browser changes nothing.

### Routing a new message

When a message arrives while the bot is busy, the supervisor decides what it is. Explicit signals come first: replying to or quoting a task's message, or mentioning a task, sends it to that task. Otherwise a fast classifier picks one of:

| The message is | What happens |
| --- | --- |
| A new, independent request | A new run starts in parallel |
| An instruction for a running task ("use 1e-4 instead") | It is delivered to that run at its next safe point, between steps or tool calls, without restarting it (**steering**) |
| A question about progress | Answered from the task's state, without interrupting the run |
| A control ("stop", "pause that") | Applied to the run it refers to |
| Unclear which task it's about | The bot asks, with one-tap choices of the running tasks |

### Foreground and background

The main chat shows each run as a compact card that updates live: title, current step, progress, and any question. Opening a card brings its thread to the foreground in a side pane; "keep going, tell me when done" sends it back. Results that need the user post into the main chat; everything else stays in the thread.

### Controls

| Control | Meaning |
| --- | --- |
| Interrupt | Stop at the next safe point and wait for input; context is kept |
| Pause | Checkpoint and hold, possibly for days |
| Resume | Continue from the checkpoint |
| Cancel | Stop, clean up, keep partial outputs and a summary |

Model streaming is cancelled immediately; tool processes get a short grace period before being stopped.

### Concurrency and relationships

- Each bot has a configurable limit on concurrent runs; beyond it, runs queue in priority order.
- Each run's context includes a short list of its sibling runs (titles and status), so parallel runs don't duplicate or contradict each other's work.
- Runs can depend on other runs, and wait until those finish.
- Runs that would edit the same files use the isolation rules from Module 10.
- Memory writes from parallel runs go through the distiller's duplicate check, and record writes through optimistic concurrency (Module 12).

### Referencing and quoting

Any message, passage of a file, record, task or library item can be referenced in a new message; it appears as a chip. A reference creates an explicit link, decides routing (above), and puts the quoted excerpt, not the whole thread, into the run's context. The same reference type is used by comments (Module 19) and wake packets (Module 18).

### External agents

Each task gets its own ACP session (Module 10). Steering is sent into the running session where the agent supports it, and otherwise queued for its next turn.

### Decision: always ask when routing is uncertain

If the supervisor can't confidently tell which task a new message belongs to, it never guesses: it asks, showing the candidate tasks as one-tap choices plus "new task". Each bot runs up to 3 tasks at once by default, configurable per bot.

## Module 23: File transfer between bots

### The two approaches

|  | Through the server | Directly between devices |
| --- | --- | --- |
| Reachability | Always works: devices only need outbound connections | Needs a direct path; NAT and private networks often block it |
| Speed | Data crosses the internet twice; limited by the server's bandwidth | Fast, especially on the same network |
| Recipient offline | Can store and deliver later | Both must be online |
| Server cost | Bandwidth and storage | None |
| Security and audit | One place to check permissions and log | Needs the server to authorize and record it anyway |
| Large files | Expensive and slow | Preferred |

Neither is right everywhere, so Mantle uses both: **the server always controls a transfer, but the data takes the best available path.**

### How a transfer works

Bots never move bytes through chat. They pass artifact references (content hashes), and a tool such as `ensure_available(artifact, device)` asks the transfer service to make that file present on a device. The server checks permissions (the sender's scope, the receiver's right to read it, device grants), issues a one-time transfer token, and picks a path, trying in order:

1. **Already there.** The receiver has a copy with the same hash: nothing to send.
2. **Direct on the same network.** Device clients advertise their local addresses; the server brokers a direct connection.
3. **Along the device graph.** Through relays (Module 11), hop by hop, without touching the server.
4. **Through the server, streamed.** Both online but no direct path: the server relays the stream without storing it.
5. **Through the server, stored.** The receiver is offline, or the file must be kept durably: uploaded to object storage and fetched later.

Small files (below a configurable size, default 8 MB) always go through the server, since it's simpler and keeps a durable copy. Direct connections through NAT (hole punching over QUIC) can be added later as one more path.

### Common to every path

- Files are split into chunks (4 to 8 MB), each with its own hash, so transfers resume after interruption, run chunks in parallel, and are verified end to end.
- Transfers are encrypted end to end with a key for that transfer, so relays and the server can't read them.
- Every transfer is logged: who, what, from where to where, which path.
- Large transfers respect metered links and can be scheduled for later.

## Module 24: Project library

Materials produced or collected in conversations and tasks shouldn't stay scattered across threads. Each scope (project, bot, user) has a library: one catalog of everything worth keeping.

### Library items

An item can be **stored** (a blob in object storage, such as a report or a figure) or **linked** (a pointer to something that stays where it is, such as a large dataset on GPU2, a repository branch or a web page). Each item has: type, title and summary (generated, editable), tags, source (the conversation, message, task, bot or upload it came from), version chain, scope, trust level (Module 13), size, the devices that hold copies, and a retention rule.

Types include documents and reports, code and generated files, uploaded references, experiment results, datasets, images and other media, and notable outputs of bots and sessions.

### Getting things in

- **Automatically:** outputs a task declares (bots call `publish_artifact`), files uploaded in chat, deliverables from external agents (Module 10), experiment results.
- **Suggested:** the library offers to keep important attachments and outputs it sees in conversations.
- **Manually:** save any message, file or passage to the library.

Identical content is stored once (by hash), and a new version of an item keeps the earlier ones.

### Finding and using items

Full-text search (including text extracted from PDFs and documents), semantic search, and filters by type, source, bot, date and tag. Collections, tags and pins organize items. Bots search the library with a tool, and the context compiler can include library items in a working set as references and summaries, not full contents.

### Access

Items follow their scope's access rules and row-level security. An item can be shared into another project as a reference, not a copy, and keeps its provenance and trust level wherever it is used.

### Lifecycle

Retention rules handle bulky items, for example keeping only the latest few checkpoints of a run, or moving old items to cheaper storage. Deleting an item first shows what depends on it.

### Decision: copy small files, link large ones

Files under about 100 MB are copied to server storage when added to the library; larger files are linked where they are by default. The threshold is configurable, and any item can be switched between copied and linked.

## Module 25: Cross-cutting capabilities

Eight capabilities that every other module relies on.

### 25.1 Unified references

Message quotes, document comments, pins, wake packets, library links and handoffs all use one object, `Ref`, so that permission checks, context compilation, routing and lineage work the same way everywhere.

| Field | Content |
| --- | --- |
| `target_kind` | message, file, file version, record, task, run, library item, memory item, event, workspace, URL |
| `target_id` | The target's id |
| `version` | A pinned version (content hash or revision), or `live` |
| `selector` | Optional part of the target, following the W3C Web Annotation selectors: quoted text with surrounding words, text position, line range, page, image or page region, table cell range, time range for audio, video or logs |
| `excerpt` | A short cached copy of the selected content, with its hash |
| `purpose` | quote, comment, pin, wake, link, handoff |
| `scope`, `created_by`, `created_at` | As for any record |

**Pinned or live.** A quote pins the version, because it records what was said. Pins and wake references follow the live target and report drift: the target changed, the selection moved, or it could not be found again (detached).

**Resolution.** One service resolves a `Ref` for a given viewer. It checks the viewer may read the target; if not, the viewer sees a "restricted" placeholder and not even the cached excerpt. Otherwise it returns the current content, the anchor status and any version drift. Chips in chat show a preview on hover and open the target in a workspace.

**Backlinks.** Every target knows what references it. This graph drives deletion impact ("3 comments and a wake packet point here"), undo dependencies (25.4) and quarantine of an untrusted source (Module 13).

**Context.** In a model's context a `Ref` expands to its excerpt within the slot budget; the bot can read more with `open_ref`.

Storage: a `ref` table with the selector as JSON and an index on the target, under the same row-level security as everything else.

### 25.2 Global search and command palette

One shortcut (Ctrl or Cmd+K) opens a palette that mixes:

- **Navigation:** projects, bots, workspaces, panels, settings.
- **Content:** messages, files, library items, records, tasks, triggers, memory.
- **Commands:** "pause all", "new task for the coding bot", "open GPU monitor", "invite someone to this device", with forms for commands that take parameters.
- **Asking a bot:** text that matches nothing falls through to a bot as a message.

Filters can be typed: `in:3dssg type:file bot:runner after:2026-12-01`.

**Index.** On the server, PostgreSQL full-text search plus vector search over everything the user can read, partitioned by owner and filtered by row-level security at query time. File contents on devices are indexed on the device itself (Module 19); the palette sends the query to online devices through their clients and merges results as they arrive, so file contents never leave the device for indexing.

**Ranking** weighs exact matches, the current project, recency, type and what the user has picked before.

**Commands** come from a registry that plugins extend. Every command runs through the normal permission modes. Recently used commands come first. Local navigation should answer within about 100 ms; device results stream in after.

### 25.3 Attention management

With many tasks running, the problem is deciding what deserves the user's attention now.

**Every notification is typed:** source bot and task, kind (a question that blocks work, an approval, a failure, a completion the user asked for, information), any deadline (for example an `ask_then_default` timeout), and the scope.

**Priority** is computed: something waiting on the user ranks highest, then failures that threaten a deadline, then results the user asked for, then information. It is adjusted by the user's state (focus mode, calendar, which workspace is open; a question about the panel the user is looking at appears inline instead of as a notification) and by what the user tends to ignore.

**Delivery tiers:**

| Tier | How |
| --- | --- |
| Interrupt | Push and sound, on the user's chosen channels |
| Next look | Inbox badge, no sound |
| Digest | The daily digest while away |
| Log only | Visible in the task and activity logs |

**Reducing noise:**

- Updates are grouped by project and task, and repeats are coalesced ("3 experiments finished").
- Each channel has a rate limit.
- Once an item is seen on one channel it is withdrawn from the others.
- An unanswered item escalates only as its policy allows.
- Bots declare the kind of each notification but can't raise its tier themselves. A bot that notifies far more than usual is throttled and flagged.

**Modes:** normal, focus (only blocking items interrupt), away (everything goes to the digest), do not disturb (with exceptions the user sets). The inbox groups items by project and task, sorts by priority, and supports snoozing and answering several at once.

### 25.4 Undoing bot actions

Every action a bot takes is written to an action log with what is needed to reverse it: the targets (as `Ref`s), the state before and after or a diff, and a reversibility class.

| Class | Examples | Undo |
| --- | --- | --- |
| Reversible | Record and memory edits, file edits made through Mantle, triggers, library changes, layouts | Restore the earlier state; if the target changed again since, show the conflict |
| Compensable | Message to another bot, launched job, opened pull request, git commit | A compensating action: retract, cancel, close, revert commit |
| Irreversible | Email or message sent outside Mantle, money spent, changes in external systems | Can't be undone; marked before execution and treated as risky by every permission mode |

**Scope of an undo:** a single action, a whole task (all its actions, newest first), or a time window ("everything the coding bot did since 14:00").

**Dependencies:** if later actions depend on the one being undone (found through backlinks), the user sees them and chooses whether to undo them too.

**Files on devices:** before a bot edits a file, the device client saves the previous version (in the repository's history when the file is in git, otherwise in a local history folder), kept for a configurable period (default 30 days).

**Memory:** undoing a memory write restores the previous version and lists items derived from it.

Undo is itself logged and can be redone. Bot actions show a short notice with an Undo button ("Changed 3 files · Undo"), and every item's activity log has undo per entry.

### 25.5 Handing a conversation to another bot

The user, or a bot whose task falls outside its role (using a `handoff` tool), hands a thread to another bot.

**The handoff package:** a summary (goal, current state, decisions, open questions, next steps), `Ref`s to the key messages, files and records, the task record with ownership moved to the receiver, and pinned items. The user can review and edit the package before it is sent, or let it go automatically.

**Rules:**

- **Permissions don't travel:** the receiver acts with its own permissions. If it can't read some references, the user is asked to grant access or drop them.
- **Knowledge boundaries hold** (Module 8): a project thread can't be handed to a personal bot outside the project unless the user explicitly shares selected references.
- **Taint travels:** a thread with untrusted content in it stays tainted (Module 13).

**Continuity:** the same thread continues, with a handoff card and the full history visible. The original bot can stay as an observer or leave. The receiver confirms and may ask clarifying questions; the thread can be handed back. Handing to an external agent opens a new session for it (Module 10) with the package as its starting context.

### 25.6 Instruction and template library

One place for reusable material:

| Kind | Example |
| --- | --- |
| Instruction snippets | "Cite sources with section numbers" |
| Bot role templates | The role templates of Module 8 |
| Task templates | Goal, typed inputs, acceptance checks, default bot, autonomy and delivery |
| Workflow templates | Module 9's templates |
| Trigger templates | "When a run fails, summarize the log and notify me" |
| Document templates and review checklists | A rebuttal outline; a code review checklist |

**Scopes** are instance (first-party, managed by admins), user and project, and lower scopes can override higher ones. Templates take typed parameters (`{{dataset}}`), filled from a form or from context.

**Versions:** each use records the template version; updates show a diff and can be adopted per use.

**Layering:** templates can include others. Instructions stack (instance → user → project → bot → task), and a preview shows the effective instructions a bot will receive.

**Use:** slash commands in chat, the command palette, the workflow editor and bot settings. When a bot notices the user asking for the same kind of task repeatedly, it can propose a template for the user to approve.

**Sharing:** templates are shared within groups in the multi-user case, and export and import as Markdown or YAML files. Templates from other users count as untrusted content until the user adopts them.

### 25.7 Presence

A presence service over the existing WebSocket connection tracks, for each document, thread, file or panel, who is viewing or editing it: users, and bots while one of their runs is reading or editing it.

- **Collaborative documents** show other people's cursors and selections, through the CRDT's awareness protocol (Module 12).
- **Bots appear like users,** for example "Coding bot editing section 3".
- **Files that can't merge** (a text file on a device) get a soft lock: others see who is editing and open it read-only or with a warning. Locks expire if the editor goes quiet.
- **Privacy:** presence is visible only to people who can access the object, and never reveals private devices. A user can hide their own presence, except for edit locks.

Presence is ephemeral and not stored, apart from edit locks. Clients send a heartbeat about every 15 seconds.

### 25.8 Mobile

The mobile app stays lightweight and task-oriented (Module 7): chat, inbox and results tabs, plus search. No layout editing.

| Area | On mobile |
| --- | --- |
| Tasks | Running and waiting tasks as cards; pause, cancel, steer; one-tap approvals; voice and natural-language replies |
| Files | Browse devices and the library; preview PDFs, images, text and tables in compact views; small text edits; upload photos and documents from the phone to the library |
| Documents | A review mode: read, comment on a selection, accept or reject suggestions, mark image regions with touch and approve or reject them. Full office editing is left to the desktop |
| Library | Search, view, save from chat |
| Notifications | Push with actions (approve, reply, snooze), under the attention rules of 25.3 |
| Offline | Cached inbox; replies queue and send on reconnect |

The phone can also be a Mantle device, offering its camera, location and files as capabilities, private to its owner unless shared by invitation.

## Module 26: Accounts, sessions and device enrollment

This module follows current guidance from NIST SP 800-63B and the OWASP authentication, session and password-storage recommendations, and the patterns large providers use: server-side sessions, step-up authentication for sensitive actions, optional passkeys, and public-key device identity.

### Registration

- **Fields:** username (unique, 3 to 32 characters), email, password. The first account created on a new instance becomes the instance admin.
- **Registration mode** (admin setting): open with email verification, invite-only with admin-issued codes (the default after the first account), or closed.
- **Email verification:** a single-use link or six-digit code, valid 30 minutes. Instances without mail configured fall back to admin approval.
- **Slider check:** shown on every registration (below).

### Passwords

- Minimum 10 characters, up to at least 128; any characters, no composition rules. Passwords found in a bundled breached-password list are refused.
- Stored with Argon2id, parameters tuned to about 250 ms on the server (starting point: 64 MB memory, 3 iterations, 1 lane), with a per-password salt and an instance pepper kept outside the database. Hashes are upgraded on next login when parameters change.

### Slider check

A self-hosted slider puzzle, with no third-party service:

1. The server renders a background image with a gap at a random horizontal position and returns it with a one-time challenge id (valid 2 minutes, bound to the browser session).
2. The user drags a piece into the gap. The client sends the final position and the drag trace (timestamps and positions).
3. The server accepts if the position is within a small tolerance and the trace looks human (duration, speed variation, not a straight constant-speed line). Each challenge can be tried once.

It is shown on registration, on login after 3 failed attempts or from an unfamiliar browser, and on password reset requests. An accessible alternative sends a code to the account's email. The slider only filters casual automated traffic; rate limits and lockouts below are the real protection.

### Login and second factors

- Username or email, plus password.
- **Optional second factor:** TOTP authenticator apps, or passkeys (WebAuthn), with 10 single-use recovery codes. Passkeys can also be used for passwordless login. The admin can require a second factor for all accounts or for admins only.
- **Throttling:** per account and per IP address, with increasing delays; after 10 failures the account is locked for 15 minutes and the owner is emailed. Responses never reveal whether a username exists.
- **New sign-in alerts:** an email and an inbox item when an account signs in from a new browser or location.

### Sessions

- Server-side sessions with an opaque random id in a cookie named with the `__Host-` prefix, `HttpOnly`, `Secure`, `SameSite=Lax`. The id is rotated at login and at privilege changes.
- Sliding expiry of 14 days of inactivity, and an absolute maximum of 30 days.
- **Step-up ("sudo") mode:** sensitive actions ask for the password or a second factor again if the last check was more than 10 minutes ago: changing password or email, adding provider keys, creating API tokens, creating device enrollment tokens and invitations, exports, and deleting data.
- **CSRF:** `SameSite` cookies plus a per-session token on every state-changing request; WebSocket connections check the `Origin` header and use the same session.
- **Session list:** every active session with browser, device, approximate location and last use; any can be revoked, and "sign out everywhere" revokes all.

### Tokens for programs

| Token | For | Form | Lifetime |
| --- | --- | --- | --- |
| Personal access token | Scripts, CLI, external apps | Opaque, prefixed `mtl_pat_`, shown once, stored as a keyed hash; carries Module 6 grants | Expiry required, at most one year |
| Agent session token | A bot's run, MCP calls from an external agent | Short-lived signed token (Ed25519), bound to bot, run and audience | 15 minutes, refreshed while the run lives |
| Device credential | A device's connection | Device key pair and certificate (below) | 90 days, renewed automatically |
| Plugin token | A plugin's backend | Per user, per plugin, limited to manifest permissions | Until the plugin is disabled |

### Recovery and lifecycle

- Password reset by email link (single use, 30 minutes), which signs out every session. With a second factor on, reset also needs a recovery code or the second factor.
- Accounts can be suspended (tokens revoked, data kept) or deleted (export offered, hard delete after a grace period).
- Admins create, suspend and reset accounts but can't read user data (scope section).
- Single sign-on (OIDC, LDAP) stays available as an optional provider for instances that want it.

### Device enrollment by token

1. **Create a token.** In "Add device" (or `mantle device token`), the user creates an enrollment token: single use, valid 15 minutes by default (up to 24 hours), owned by that user, optionally with a suggested name, labels and projects. Creating one needs step-up.
2. **Send it to the device.** Mantle shows the token as a one-line install-and-enroll command for Windows, macOS and Linux (`mantle device enroll --server https://… --token …`), a QR code for phones, or a link. It can also be sent to the device through a channel the user has connected (email, QQ, Telegram), or pushed to the device through an already-enrolled gateway device for machines on private networks (Module 11).
3. **Enroll.** The device client generates an Ed25519 key pair locally, keeping the private key in the operating system's key store (a TPM or Secure Enclave where available). It sends the token, its public key and its device inventory to `/v1/devices/enroll`.
4. **Issue identity.** The server checks the token (unused, unexpired), creates the Device record owned by the token's user, signs a 90-day device certificate from the instance's device CA, and consumes the token. The device then connects with mutual TLS (or a signed challenge where TLS terminates at a proxy).
5. **Confirm.** The owner sees a "new device enrolled" notification showing its name, OS and inventory, and can remove it immediately if they didn't expect it.

Certificates renew automatically before expiry. A lost or retired device is revoked from its page: the server closes its connection, adds the certificate to the revocation list, and removes it from placement.

### Device inventory

Collected at enrollment, refreshed at every start and daily, with changes recorded as events. Capability ads (Module 4) are derived from it.

| Category | Collected |
| --- | --- |
| System | OS name and version, kernel, hostname, architecture (x86\_64, arm64), time zone, locale, device client version |
| Processor and memory | CPU model, cores and threads, RAM total |
| Storage | Disks and mounts with size and free space |
| Accelerators | GPUs (vendor, model, memory, driver, CUDA, ROCm or Metal version), NPUs |
| Environment | Python and conda environments, Node, Docker or Podman, Git, schedulers such as Slurm |
| Browsers | Installed Chrome, Edge, Firefox, Safari and others with versions, where detectable from standard install locations |
| Agents and models | Installed agents from the adapter catalog (Module 10), local model runtimes such as Ollama |
| Display and power | Whether a desktop session is available or the machine is headless; battery or mains power |
| Network | Local interface addresses (for direct transfers, Module 23), whether outbound internet works |

Collection uses each OS's own sources (`/proc` and `lspci` on Linux, `system_profiler` on macOS, WMI and the registry on Windows, `nvidia-smi` and similar vendor tools). Before enrolling, the user sees the full inventory and can turn categories off. Mantle never collects file listings, browsing history or personal documents as inventory.

## Module 27: Model providers, usage and routing

This module replaces the model-router sketch in Module 3. Every model call from the server goes through one **model gateway**, which holds credentials, picks the model, enforces limits and records usage. External agents that use their own logins (Module 10) report usage separately.

### Providers

Each provider is an adapter (a plugin type) that declares its protocol, authentication, model discovery, pricing, time-of-day schedule and usage sources. Adapters ship for:

- **Direct providers:** OpenAI, Anthropic, Google Gemini, DeepSeek, xAI, Mistral, Moonshot (Kimi), Zhipu (GLM), Alibaba (Qwen), MiniMax.
- **Subscriptions and aggregators:** OpenCode Go and OpenCode Zen, OpenRouter, Azure OpenAI, Amazon Bedrock, Google Vertex AI.
- **Local:** Ollama, vLLM, LM Studio and llama.cpp servers, running on a device and reached through it (Module 4's `model.local`).
- **Generic:** any OpenAI-compatible or Anthropic-compatible endpoint, configured by base URL.

### Credentials

- Keys belong to a user (bring your own key) or to the instance (an admin adds a key and chooses which users may use it).
- They are encrypted with envelope encryption: a per-user data key, wrapped by an instance key held outside the database (a key file, or an external KMS). They are decrypted only inside the model gateway, never sent to devices, plugins or models, and never written to logs or events.
- Keys are shown masked, tested when saved, can be rotated, and can be limited to certain bots or projects.
- Logins of subscription agents (Claude Code, Codex with ChatGPT plans) stay on their devices; Mantle never holds them.

### Billing modes

| Mode | Example | How cost is known |
| --- | --- | --- |
| Pay as you go | OpenAI, Anthropic, DeepSeek APIs | Tokens times the price in force at that moment, including cache and time-of-day rates |
| Prepaid balance | DeepSeek | As above, plus the balance reported by the provider |
| Subscription allowance | OpenCode Go | The provider's allowance meters, plus per-request cost reported in responses |
| Subscription through an agent | ChatGPT plans in Codex, Claude plans in Claude Code | Only what the agent reports |
| Local | Ollama on the workstation | No money cost; device time is recorded |

### Model catalog

Models are discovered from each provider's model-list endpoint where one exists, merged with adapter metadata, and refreshed daily: context window, maximum output, input and output types, tool calling, structured output, reasoning controls, prompt caching, and prices with their effective dates. The user enables the models they want. An optional probe runs a tiny request to confirm a model really supports a feature before routing depends on it.

### Usage records and reconciliation

Every call writes a usage record: user, bot, project, task, provider account, model, input, cached, output and reasoning tokens, estimated cost (with the rate period that applied), latency and outcome. Records roll up hourly for dashboards.

Where a provider reports its own figures, Mantle fetches them and shows both, flagging differences: OpenAI's organization Usage and Costs endpoints (these need an admin key, which the user may add separately), DeepSeek's balance endpoint, OpenCode Go's usage endpoint and per-response allowance, and rate-limit headers from every provider.

### Quota windows

All limits are represented the same way, whoever sets them:

| Field | Meaning |
| --- | --- |
| `kind` | rolling (for example 5 hours), daily, weekly, monthly, balance, requests or tokens per minute |
| `limit`, `used`, `unit` | In money, tokens, requests or percent |
| `resets_at` | When the window resets |
| `source` | `provider` (reported), `mantle` (computed from usage records) or `user` (a budget the user set) |
| `status` | ok, near limit, limited |

### OpenCode Go and DeepSeek

These two get dedicated usage cards.

**OpenCode Go** (as documented by OpenCode in December 2026): the subscription has a rolling 5-hour window, a weekly window that resets Monday 00:00 UTC, and a monthly window tied to the billing period; all models, including the DeepSeek ones, draw on one shared dollar-denominated allowance. Mantle reads `GET https://opencode.ai/inference/go/v1/usage`, which returns each window's percentage used, status and reset time, and the per-request cost each response reports. The card shows:

- the three provider windows, each with percentage used and time remaining until reset;
- a **daily** window computed by Mantle from per-request costs, against a daily budget the user can set (OpenCode doesn't define a daily limit);
- which models used the allowance, and whether Extra Usage (falling back to pay-as-you-go credit) is on;
- time-of-day pricing: OpenCode's documentation describes none for Go, so the card says so; if the adapter is later given a schedule, the card shows it the same way as DeepSeek's.

**DeepSeek direct API** (as documented by DeepSeek in December 2026): peak hours are 01:00 to 04:00 and 06:00 to 10:00 UTC, Monday to Friday, excluding Chinese public holidays; all other hours, weekends and those holidays are off-peak at half the peak rate. The account has a prepaid balance but no usage windows. The card shows:

- **peak or off-peak now**, in the user's local time, with the time remaining until the next switch and a 24-hour strip of today's windows;
- the balance from `GET https://api.deepseek.com/user/balance` (availability flag, total, granted and topped-up amounts per currency);
- daily, weekly and monthly spend computed by Mantle, each against an optional user budget, with remaining amount and time until reset;
- runway: how many days the balance lasts at the recent average spend.

The peak schedule and holiday calendar live in the adapter as versioned data with effective dates, so past usage is always priced with the rates in force at the time, and a schedule change ships as an adapter update.

### Keeping the numbers accurate

- Provider usage endpoints are polled every 5 minutes while the user or any bot is active, every hour otherwise, with backoff on errors, and refreshed after each call from response headers and bodies. A "refresh now" button forces a read.
- Every figure shows its source and age ("provider, 2 min ago" or "estimated by Mantle").
- If a provider changes its response format, the adapter's contract test fails (Module 30) and the card falls back to Mantle's own estimates with a warning.

### Rate limits

Mantle reads rate-limit headers (remaining requests and tokens, reset times, `retry-after`) and keeps a token bucket per provider account and model, so bots queue instead of hitting 429 errors. Concurrency limits from providers are respected the same way.

### Routing and failover

- Bots ask for **profiles**, not model names: `chat`, `reasoning`, `fast`, `vision`, `long-context`, `summarize`, `distill`, `classify`, `embed`. Each profile maps to an ordered list of bindings.
- A binding can have conditions: required capabilities, cost ceiling, minimum quota headroom (for example skip OpenCode Go when its 5-hour window is above 90%), avoid peak hours, and allowed projects (for data-residency or privacy reasons).
- **Peak-aware scheduling:** tasks marked deferrable (batch distillation, imports, re-embedding, non-urgent summaries) wait for off-peak hours or quota resets; the usage page shows what this saved.
- **Failover:** a circuit breaker per provider and model tracks errors and latency. On failure, rate limit or exhausted quota, the call moves to the next binding with the same required capabilities. A conversation stays on one model while it works, to keep provider caches warm. Every reply shows which model answered.

### Configuration levels

Settings cascade instance → user → project → bot → task. A bot sets a profile for each kind of work (chat, wake, summarizing, distilling, routing classification, embeddings), and the user can pin a specific model anywhere in the cascade.

### Usage limits

The user can set limits per bot, project, workflow, provider or model, by day, week, month or task, in money, tokens or requests. At a limit the configured action applies: warn, ask before continuing, pause, or switch to a cheaper binding. These generalize the external-agent limits of Module 10. They are the user's own spending controls; Mantle puts no resource quotas on devices.

### Interface

The Providers page lists accounts, key status and the model catalog. The Usage page shows a card per provider account (with the dedicated OpenCode Go and DeepSeek cards above), spend by bot, project and model, and active limits and alerts, which follow the attention rules of 25.3.

## Module 28: Knowledge Import Skill

Instead of many dedicated importers, Mantle ships one reusable **Knowledge Import Skill**. Any agent, a Mantle bot or an external agent connected through MCP (Module 10), can use it to convert an export from another platform into a common bundle, which Mantle's import pipeline then turns into memory with full provenance. Platform-specific knowledge lives in small format recipes; everything after conversion is shared.

### What the skill contains

| Part | Content |
| --- | --- |
| `SKILL.md` | The procedure an agent follows, step by step |
| `recipes/` | One short guide per source: ChatGPT export, Claude export, DeepSeek export, QQ bot logs, Octopus (database or API export), plus generic Markdown, HTML, CSV and JSON Lines |
| `scripts/` | Python helpers: detect the format, parse it, normalize to the bundle, validate, split large exports into chunks |
| `schema/` | The Mantle Import Bundle schema (`mantle-import/v1`) |

Adding a source means adding a recipe and, if needed, a parser; the pipeline doesn't change. The skill is versioned in the template library (25.6), and an agent can propose a new recipe when it meets an unknown format.

### The Mantle Import Bundle

JSON Lines with a manifest. Entity types:

- **source:** platform, account label, export date, tool and recipe versions.
- **conversation:** id, title, created and updated times, participants, and messages (role, author, text, timestamps, attachments as blob references, parent message for branched chats).
- **memory:** the platform's own memory or custom-instruction entries, with dates.
- **document:** files and project knowledge from the platform, as blobs with metadata.

Every entity keeps its original id, so a second import of the same export is recognized and only new material is processed.

### Pipeline

1. **Acquire.** The user uploads the export (stored in the library, Module 24) or points to a file on a device. The skill detects the format.
2. **Convert.** The agent runs the recipe and scripts to produce a bundle, wherever the file is (on a device for large exports), and uploads it with `import.upload_bundle`.
3. **Preview and map.** Mantle shows counts, date ranges and samples, and an estimate of tokens, cost and time. The user maps sources to scopes (which conversations belong to which project, bot or the personal scope) and excludes anything. Suggested mappings come from titles and topics.
4. **Structure.** Each conversation is segmented by topic and summarized into episode summaries (Module 14), linked to its original messages.
5. **Distill.** The distiller (Module 2) runs in batch mode over the summaries and messages and proposes memory items: decisions, preferences, facts, claims and open questions. Every item cites its source as `Ref`s (25.1) to the original messages in the stored archive.
6. **Classify trust.**
   - Things the user wrote in the old conversations are the user's own statements: trusted content, but still proposed as candidates because they may be out of date.
   - Things the other platform's assistant wrote are untrusted: imported only as attributed claims ("ChatGPT suggested…", Module 13), never as facts.
   - The platform's own memory entries become candidate facts and preferences with medium confidence.
   - Documents are untrusted unless the user marks them as their own.
7. **Detect duplicates.** Messages and documents are matched by content hash; memory candidates by the semantic duplicate check of Module 14. The same preference found in ChatGPT and Claude becomes one item with two sources.
8. **Detect conflicts and age.** Candidates are compared with existing memory and with each other. Time matters: an older imported statement never supersedes a newer memory item, and status facts from old conversations are imported as already expired. Real contradictions go to review showing both sides and their dates.
9. **Review.** An import review screen groups candidates by scope and topic, with bulk accept and reject. Rules can auto-accept, for example preferences stated consistently across platforms.
10. **Commit and report.** Accepted items are written with the import job's id. A report lists what was added, merged, skipped and left in review. The whole import can be undone in one step (25.4), because every item carries its job id.

### Cost and scale

Imports run as deferrable background work on low-cost models and in off-peak hours where that saves money (Module 27). The estimate is shown before anything runs; progress checkpoints per conversation so an interrupted import resumes; and a sample run on a few conversations lets the user check quality first.

### Privacy

The user can exclude conversations or mark them off the record. Secrets found in old chats (API keys, passwords) are redacted during conversion and never reach memory.

### Interface

API and MCP tools: `import.create_job`, `import.upload_bundle`, `import.preview`, `import.map`, `import.run`, `import.status`, `import.review`, `import.commit`, `import.undo`. The Octopus recipe also serves the migration from the current codebase (development plan), reading the old database directly.

## Module 29: Performance architecture and targets

Performance is a design requirement, checked continuously from the first milestone. The approach: few moving parts, measured budgets for every hot path, no work on the request path that can happen elsewhere, and no polling where an event can do.

### Patterns from the current codebase to remove

- Loading per-agent memory and replaying thread history on every turn → compiled working sets with cached stable prefixes (Module 2).
- Periodic polling (for example reconciliation every 15 seconds, dashboard refresh loops) → events pushed over one connection, with reconciliation as a slow safety net.
- JSON blobs as storage (such as the task board's single payload) → typed rows with indexes.
- Separate access paths with different checks → one gateway, one permission resolution, cached.

### Targets

Reference hardware for the server: 4 vCPU, 8 GB RAM, SSD, PostgreSQL on the same machine. Reference load: 20 users, 100 devices, 200 bots, 50 concurrent runs, 100,000 memory items and 1 million records per user at the high end. Times exclude model and provider latency unless stated.

| Path | Target |
| --- | --- |
| API reads / writes | p95 under 50 ms / 100 ms |
| Chat: message acknowledged in the UI | Under 150 ms |
| Chat: first token | Provider's first-token time plus under 100 ms |
| Context compile | p95 under 150 ms with a warm cache, 300 ms cold |
| Memory recall | p95 under 80 ms at 100,000 items per user |
| Trigger fired → run started | p95 under 1 s |
| Event → visible in every open client | p95 under 200 ms |
| Command palette navigation / full search | Under 100 ms / p95 under 250 ms |
| File list of 1,000 entries / first page of a document | Under 300 ms / under 1 s on a LAN path |
| Direct LAN transfer | At least 90% of link speed; resumes without resending verified chunks |
| Web app first load / interaction | Under 1.5 s on broadband (shell under 300 KB compressed) / INP under 100 ms |
| Long threads and tables | 60 fps scrolling at 10,000 messages or rows |
| Server memory at idle | Under 500 MB plus PostgreSQL |
| Device client at idle | Under 50 MB RAM and under 1% CPU |
| Sustained load | 500 events per second; 1,000 open WebSocket connections |

### Service boundaries

- **A modular monolith:** one async Python service (asyncio with uvloop) holding the gateway, substrate, compiler, runtime, fabric controller, model gateway and real-time hub, with strict package boundaries (implementation strategy).
- **Worker processes** from the same image for background work: distillation, embeddings, imports, document conversion, previews, backups.
- **Separate containers** only where a component is foreign or heavy: PostgreSQL, the optional office editor (Module 19).
- **Not used at first:** no Redis, message broker or search cluster. Each has a documented trigger for adding it, such as event fan-out across several app processes exceeding what PostgreSQL notifications handle comfortably.

### Database

- **PostgreSQL only on the server,** with pgvector. Every table leads its indexes with `owner_id`, which matches the row-level security predicate, so tenant filtering is index-backed.
- **Events** are partitioned by month, with a BRIN index on time and a B-tree on `(owner_id, scope_id, id)` for feeds; old partitions are compacted to object storage (Module 16).
- **Records:** hot JSON fields are promoted to generated, indexed columns; `jsonb_path_ops` GIN indexes only where queries need them.
- **Vectors:** HNSW indexes with iterative scans, so filtering by owner and scope stays accurate.
- **Full-text search** uses a Chinese-aware tokenizer (zhparser or pg\_bigm) alongside the standard English configuration, since most content is mixed Chinese and English.
- **Queries:** keyset pagination everywhere; prepared statements through asyncpg on hot paths; a data loader to remove N+1 queries; statement timeouts; connection pooling, with PgBouncer added only past the pool's limits.
- **CI guards** the plans of the top 30 queries (from `pg_stat_statements` on the benchmark), so an index regression fails the build.

### Caching

- **In-process caches** for scope trees, resolved permissions, model catalog, compiled stable prefixes and template layers, invalidated through PostgreSQL `LISTEN`/`NOTIFY`.
- **Provider prompt caching,** kept warm by the compiler's stable-prefix order; cache breaks are logged (Module 2).
- **Content-hash caches** for embeddings, document text extraction, previews and transfers, so the same content is never processed twice.
- **HTTP caching:** ETags on records and library items; immutable, hashed static assets.

### Asynchronous work and scheduling

- **One durable job queue in PostgreSQL** (`SELECT … FOR UPDATE SKIP LOCKED`), with an interactive lane for latency-sensitive work and a background lane for throughput, priorities, per-user fairness, retries with backoff and idempotency keys.
- **Workflow timers and trigger schedules** live in the same database and are evaluated by a timer wheel, not by scanning tables.
- **Deferrable background work** waits for off-peak provider hours or idle devices (Module 27).

### Events and real-time delivery

- **Outbox pattern:** an event is written in the same transaction as the change, and a dispatcher delivers it from the outbox using `NOTIFY` plus cursors. Delivery is at least once and handlers are idempotent.
- **One multiplexed WebSocket per browser tab or device,** with channels for conversations, runs, presence, notifications and device control. Clients subscribe by scope and receive deltas, not whole objects.
- **Flow control:** progress updates are coalesced (at most about 10 per second per stream), and intermediate progress frames are dropped under backpressure while final states are always delivered.
- **Reconnects resume** from the last cursor without reloading. Heartbeat every 25 seconds; compression on.
- **The device protocol (v4)** uses compact binary frames (MessagePack) and batches telemetry as deltas every few seconds. Bulk data goes through the transfer service (Module 23), never through the control connection.

### Front end

- **Stack:** React with TypeScript and Vite. The shell loads first; every panel, viewer and editor (Monaco, pdf.js, the office editor) loads on demand.
- **State:** a server-state cache (TanStack Query) plus a normalized store of live entities (runs, messages, presence) updated by WebSocket deltas, with fine-grained selectors so a progress tick re-renders only its card.
- **Long lists, threads and tables are virtualized;** streamed Markdown renders incrementally.
- **Web workers** handle diffing, Markdown parsing and the palette's local index; IndexedDB caches recent data for instant start and offline viewing.
- **CI checks** bundle size, Lighthouse scores and interaction latency against the targets.

### Large files

Chunked, parallel, resumable transfers along the best path (Module 23), with BLAKE3 hashing as data streams. Range reads for viewing. Previews, thumbnails and office conversions are generated in workers and cached by hash. No component loads a whole large file into memory.

### Memory retrieval and compilation

- **Embeddings** are computed asynchronously when items are written, never at query time (except the query itself).
- **Hybrid retrieval:** vector and full-text candidates run in parallel and are merged.
- **Slots are gathered concurrently,** each with a deadline; a slot that misses its deadline is dropped and logged rather than delaying the reply.
- **Precomputed material:** summaries and record renderings are precomputed, token counts are cached per item, and wake packets are small by design (Module 18).

### Many devices and concurrent agents

- **Runs are async tasks,** not threads.
- **Model calls** are limited per provider account by token buckets (Module 27).
- **External agent processes** are kept warm per bot while active and shut down when idle.
- **The device client governs its own load:** background indexing and transfers yield to user activity, and pause on battery.
- **CPU-heavy work** (embeddings, OCR, conversions) runs in worker pools sized to the machine.

### Benchmarking

- **`mantle-bench`:** a synthetic data generator (users, memory, records, events at the reference sizes), load scripts for the API and WebSockets, and the device simulator fleet from Module 30.
- **Nightly runs** on a fixed benchmark machine; a regression of more than 10% on any target fails the run and opens an issue.
- **Profiling** with py-spy and `pg_stat_statements`. The same metrics are exported in production (observability section), so real use can be compared with the benchmark.

## Module 30: Testing strategy

The aim is to make Mantle reliable, secure, fast and maintainable before it grows. Tests are layered, deterministic wherever possible, and built on simulators so that multi-device, multi-day and failure scenarios run in minutes on one machine.

### Layers

| Layer | What | Tools |
| --- | --- | --- |
| Unit | Pure logic: recall scoring, routing, permission resolution, placement, anchor matching, quota windows, peak schedules | pytest, Hypothesis property tests; Vitest for the front end |
| Contract | Every module `Protocol` against its real implementation and its in-memory fake; every provider and agent adapter against recorded traffic | pytest |
| Integration | Modules with real PostgreSQL and object storage | Testcontainers |
| API | `/v1` from the OpenAPI contract, including generated property tests | Schemathesis |
| End to end | Full product journeys in the browser against simulated devices | Playwright |
| Device lab | Real Windows, macOS and Linux machines, one GPU server behind a relay | Nightly runs |
| Performance and soak | Module 29 targets | `mantle-bench`, k6 |
| Failure injection | Crashes, partitions, outages | Toxiproxy, process kills, fault hooks |

### Simulators and fixtures

- **Device simulator.** Virtual devices that speak device protocol v4, with configurable inventory, capabilities, latency, bandwidth and failure behaviour. They can form graphs (relays, SSH targets), go offline, drift clocks and run thousands per host.
- **Network simulator.** Toxiproxy between server, gateways and targets for latency, loss and partitions.
- **Workflow simulator.** The engine takes an injectable clock, so tests can advance time: triggers, schedules, timeouts, quiet hours, digests and weeks-long workflows run in seconds.
- **Recorded model responses.** The model gateway can record and replay calls (keyed by a normalized request hash), so CI never calls a real model. Deterministic fake models cover routing and structured outputs. Injected faults cover rate limits, timeouts and malformed output.
- **Provider simulator.** Fake OpenAI, DeepSeek and OpenCode Go endpoints that return usage, balance, rate-limit headers and quota states, including the peak schedule and window resets.
- **Agent harness.** A fake ACP agent for CI; a nightly matrix of real agents (Claude Code, Codex, OpenCode, Gemini CLI and others in the catalog) on the device lab, running the Module 15 smoke test.
- **Synthetic data** generators for every entity; anonymized database snapshots for migration tests; no real secrets anywhere.

### Coverage by area

| Area | Key tests |
| --- | --- |
| Accounts and sessions | Slider replay and scripted drags rejected; brute-force throttling and lockout; session fixation, CSRF and cookie flags; step-up enforcement; token expiry and revocation |
| Multi-user isolation | Every repository query from a registry is run as a second user and must return nothing; row-level security policy tests; cross-tenant id fuzzing on the API; devices invisible without a grant |
| Device sharing | Permission matrix for invitations; code expiry, single use, rate limits; guest sandbox escape attempts on real OSes; revocation stops work |
| Device enrollment | Token single use and expiry; replay; inventory parsing from fixtures for each OS; certificate renewal and revocation |
| Relays and gateways | Multi-hop routing; path switching when a gateway drops; end-to-end encryption (a gateway can't read frames); outbox replay order after reconnection |
| Offline and sync | Partitions; fencing tokens stop stale devices; CRDT convergence as property tests; conflicts created and resolved |
| Agent adapters | Tiers 1 to 3 against the fake agent; real-agent matrix nightly; config management never touches unmanaged items |
| Concurrency and async | A labelled message set for the routing classifier (uncertain cases must ask); steering only at safe points; pause, resume and cancel semantics; races between parallel runs |
| Triggers and workflows | Simulated weeks; server restart mid-workflow; upgrade mid-run; stop conditions; wake packets with broken assumptions |
| Memory and context | Module 14 evaluations as a release gate; compiler golden tests; leakage across project boundaries must be zero |
| Files and documents | Chunk corruption and resume; path selection; anchors re-found after edits (property tests); office round trips keep tracked changes and comments; WOPI locks |
| Plugins | Sandbox escape attempts; permission enforcement; resource limits; panels can't reach the API without the bridge |
| Providers | Usage parsing, reconciliation, quota windows, failover order, peak-aware deferral, adapter format changes detected |
| Import | Every recipe against sample exports; idempotent re-import; trust classification; old status facts imported as expired; undo |
| Security | Prompt-injection red-team corpus (Module 13) with the tainted-session rule; dependency, secret and static scanning (CodeQL) |
| Backup, restore, upgrade | Automated restore drills; migrations from the previous release on anonymized snapshots; mixed-version device fleets |
| Performance | Module 29 targets nightly; 72-hour soak with simulators; memory-leak checks |
| Failure and recovery | Kill the server or a worker mid-write, restart PostgreSQL, fill the disk, take a provider down, jump the clock; then check the invariants below |

### Invariants checked after every failure test

- No job launched twice; no event lost or delivered out of order within a scope.
- No partial writes; every accepted write is in the event log.
- No data visible across users.
- Every run reaches a final state or is visibly waiting with a reason.

### End-to-end journeys

These run nightly as full scenarios, and each one is also a demo path in the prototype:

1. Register with the slider check, enroll a laptop and a workstation by token, add GPU2 through the workstation relay, add DeepSeek and OpenCode Go keys, create a project.
2. An overnight experiment loop: the laptop sleeps, work fails over, questions collect into the morning digest.
3. A coding task with Claude Code: delegated, approval with elevation, handoff to the server, pull request.
4. Invite a lab-mate to a device with selected permissions; they run a job; the owner revokes access.
5. Import a ChatGPT export, review it, and confirm that recall uses the new memory.
6. Comment on a selection in a Word document, get a bot's suggestion as a tracked change, accept it.
7. Three concurrent tasks; an ambiguous message makes the bot ask which task it belongs to.
8. Restore the whole server from backup onto a new host and reconnect devices.

### Where tests run

| When | What | Time budget |
| --- | --- | --- |
| Every pull request | Unit, contract, integration, API, end-to-end smoke | Under 15 minutes |
| Nightly | Full end-to-end, agent matrix, device lab, performance | A few hours |
| Weekly | Soak, failure injection, restore drill | Overnight |
| Before a release | Everything, plus a manual pass of the eight journeys | One day |

## Core data models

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

### Entity catalog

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

### Shared enumerations

| Name | Values |
| --- | --- |
| Trust level | `trusted`, `internal`, `untrusted` (Module 13) |
| Memory kind | `decision`, `preference`, `fact`, `status`, `claim`, `episode`, `insight`, `question`, `note` (Module 14) |
| Memory state | `candidate`, `active`, `superseded`, `expired`, `retracted`, `archived` |
| Task and run status | `queued`, `running`, `waiting` (with `waiting_on`: `approval`, `user`, `event`, `device`, `connectivity`, `dependency`), `paused`, `succeeded`, `failed`, `cancelled`, `lost` |
| Action class | See the security section |
| Reversibility | `reversible`, `compensable`, `irreversible` (25.4) |
| Notification tier | `interrupt`, `next_look`, `digest`, `log` (25.3) |

## Module interactions

Six flows exercise every module. Modules call each other only through their interfaces; nothing above the substrate touches its tables; cross-module notifications go through the event outbox (Module 29); long operations return handles plus event streams, so no module ever blocks on a device or a model.

### Flow A: a new device joins

1. The user creates an enrollment token in step-up mode (Module 26) and sends the install command to the machine.
2. The device client generates its key pair, collects the inventory and calls `/v1/devices/enroll`.
3. The server creates the `Device`, issues a certificate, derives `CapabilityAd`s from the inventory (Module 4) and appends `device.enrolled`.
4. The device opens its WebSocket (protocol v4); the owner gets a notification; placement (Module 8) can now use it. If the machine sits behind another device, the gateway relays its connection (Module 11).

### Flow B: a message while the bot is busy

1. The user sends a message in a project chat. The gateway stores it and acknowledges at once (Module 29).
2. The bot's supervisor (Module 22) routes it: reply to a task's message, new task, steering, status question or control. If uncertain, it asks with one-tap choices.
3. A new task becomes a `Task` and a `Run`; the runtime asks the compiler (Module 2) for a working set, using refs from the message (25.1).
4. The model gateway (Module 27) chooses a model by profile and quota, streams tokens back, and writes a `UsageRecord`.
5. Actions go through the permission check (security section): automatic, asked, or denied. Asked actions become approvals delivered by the attention rules (25.3).

### Flow C: an idea becomes a GPU run and then knowledge

1. In the paper reader, the user comments on a passage and assigns it to the research bot (Module 19). The comment's `Ref` becomes the task's context.
2. The research bot writes a Hypothesis record and delegates to the experiment runner, which launches a job. Placement picks GPU2 through the workstation relay.
3. The job's `Run` streams progress; the run creates a trigger with a resume note for its completion (Module 18).
4. On `run.completed`, the Experiments plugin's ingestion handler parses metrics into records with no model call; the trigger wakes the runner with a compact wake packet; results go to the library (Module 24).
5. At the end of the task the distiller proposes an insight, linked to the run, under the trust and lifecycle rules (Modules 13 and 14).

### Flow D: a trigger wakes a bot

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

### Flow E: another assistant reads and writes context over MCP

The user adds the Mantle MCP server to another assistant with a personal access token granted read access to one project. The assistant calls `get_project_context`; the compiler builds a portable working set within the token's grants. If the token allows `remember`, its notes are stored as untrusted claims for review.

### Flow F: a device is shared and revoked

The owner creates an invitation with selected permissions; a lab-mate redeems it; the owner confirms. The lab-mate's tasks can now be placed on the device, running in a per-guest sandbox. Revoking stops new actions immediately and checkpoints running work after the grace period. Every step is in both users' audit logs.

### Lifecycles

| Object | States | Notes |
| --- | --- | --- |
| Agent session | active → idle (30 min without input) → closed → distilled | Idle releases memory; reopening recompiles context, never replays history |
| Task and run | queued → running ⇄ waiting or paused → succeeded, failed or cancelled; running → lost → re-placed | Every transition is an event; leases with epochs prevent double ownership (Module 12) |
| Memory item | candidate → active → superseded, expired or retracted → archived | Candidates come from distillation and imports; confirmed items are never superseded silently (Module 14) |
| Device | enrolled → online ⇄ offline or unreachable → revoked | Unreachable means its gateway is down (Module 11) |
| Device invitation | created → redeemed → confirmed (grant live) → revoked or expired | Codes expire unused after 24 hours by default |
| Import job | created → uploaded → previewed → running → in review → committed → undone (optional) | Resumable at every stage (Module 28) |

## Security and permission model

One server holds a person's knowledge, model keys and remote execution on their devices, so it is a high-value target. Defences are layered so that no single failure gives access.

### Principals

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

### Enforcement layers

1. **Gateway:** authenticates the session or token, checks grants for `(scope, operation)`, applies rate limits, writes an access event.
2. **Permission engine:** resolves the action class against the bot's permission mode, the tainted-session rule, usage limits and approvals.
3. **Substrate:** row-level security on `owner_id` in PostgreSQL for every table, behind the repository's tenant filter.
4. **Device:** local policy is authoritative; guest work runs in a separate OS account or container; owner-mode native execution needs local consent.
5. **Sandbox:** plugins and panels run isolated and reach data only through the scoped API and the message bridge.

### Action classes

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

### Rules

- **Tainted sessions:** while untrusted content is in a bot's context, every high-risk class asks the user, whatever the mode (Module 13).
- **Irreversible actions** are marked before they run and always count as risky (25.4).
- **Placement never falls back to the server's own process:** a task runs only on a device that advertises the capability and is owned or granted (Modules 4 and 8).
- **Secrets:** provider keys use envelope encryption and are used only inside the model gateway; device and agent credentials never leave their devices; the event writer redacts secrets.
- **Transport:** TLS everywhere outside a private network; devices use mutual TLS; relays carry end-to-end encrypted frames.
- **Updates:** device clients and plugins are signed and verified against pinned keys (Modules 15 and 17).
- **Audit:** every access decision, action, approval and device operation is an event; users can review and export their own audit log.

### Threats and where they are handled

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

## Deployment topology

The reference deployment is one server running Mantle and PostgreSQL in containers, with devices connecting out to it. PostgreSQL is required on the server (multi-user and row-level security from the start); SQLite is used only for each device's local cache and in unit tests.

### Components

| Process | Role |
| --- | --- |
| `mantle-server` | Gateway, substrate, compiler, runtime, fabric controller, model gateway, real-time hub, plugin host (one async process) |
| `mantle-worker` (one or more) | Distillation, embeddings, imports, previews and conversions, backups, scheduled jobs |
| PostgreSQL 16 or later | With pgvector and a Chinese full-text tokenizer (zhparser or pg\_bigm) |
| Object storage | Local disk or S3-compatible, for blobs, library items, exports and backups |
| Reverse proxy | Caddy, nginx or a Cloudflare tunnel, for TLS, HTTP/2 and WebSocket upgrades |
| Office editor (optional) | OnlyOffice Docs or Collabora Online, reached over WOPI (Module 19) |

### Network

- Devices connect outbound over TLS with mutual authentication; no inbound ports are needed. Relays and direct transfers follow Modules 11 and 23.
- Browsers and phones reach the server through the proxy.
- MCP clients connect over Streamable HTTP with a token; the `mantle` CLI also offers a local stdio MCP server.

### Configuration and upgrades

Instance settings come from environment variables (`MANTLE_*`) and the admin settings page; the instance key and password pepper live in files or a KMS outside the database. Upgrades are one command with a mandatory pre-upgrade backup and the drain-and-migrate procedure of Module 15.

## Observability, operations and failure handling

Every module emits structured logs, metrics and traces tagged with `owner_id`, so the admin sees instance health without seeing content, and each user sees their own activity and usage.

### Signals

| Signal | Content | Who sees it |
| --- | --- | --- |
| Metrics (Prometheus) | Latency per endpoint and per Module 29 path, compile time and tokens per slot, queue depth, event lag, WebSocket counts, device online counts, provider errors and spend | Admin (aggregates, no content) |
| Traces (OpenTelemetry) | One trace per request or run across gateway, compiler, model gateway and devices | Admin; the user's own in the activity view |
| Structured logs | Request id, actor, owner, module, outcome; content redacted | Admin |
| Event log and activity | Everything in a scope, with "why did this happen" links | Scope owners and members |
| Usage | Tokens, cost and quota windows per provider, bot, project and model (Module 27) | Each user for themselves; admin for totals |
| Health | `/health` and `/ready`: database, storage, workers, providers | Proxy and monitoring |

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

### Routine operations

Backups, restore drills and retention follow Module 16; upgrades follow Module 15; user lifecycle (create, suspend, export, delete) follows Module 26; re-embedding after an embedding-model change runs as throttled background work per user.

## Implementation strategy

Mantle is built in the existing repository as new packages with strict boundaries. Because the architecture changes so much (PostgreSQL only, multi-user from the start, new data model), the new system is deployed as a new server, and existing Octopus data moves over once through the Octopus import recipe (Module 28) and device re-enrollment, rather than through months of dual-write.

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

### Working agreements

- One spec per module in `docs/specs`, written from this document before code.
- Feature flags per milestone, off until the milestone's exit gate passes.
- Performance budgets and the isolation suite are release gates from the first milestone.

## Development plan

Eight milestones. Each ends with something usable and an exit gate. Multi-user, performance and testing are part of every milestone, not a phase at the end. Durations are estimated in M0 once the specs exist.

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

## Risks, open questions and decisions

The largest risks are scope and memory quality. The plan answers scope by shipping usable milestones in order, and memory quality by making evaluation a gate from M3.

### Risks

| Risk | Mitigation |
| --- | --- |
| Scope: 30 modules for a small team | Milestones that each deliver a usable product; anything not needed by a journey waits |
| Noisy or stale memory | Module 14 lifecycle, evaluation gates, review queue, provenance and undo |
| Prompt injection through shared memory | Module 13 rules on by default; red-team corpus in CI |
| Provider changes (formats, prices, limits) | Adapters as plugins with contract tests; figures always show source and age (Module 27) |
| External agents breaking on updates | Smoke tests, pinning, degraded mode (Modules 10 and 15) |
| Office editing complexity | Embed a mature editor over WOPI instead of building one; preview-only fallback |
| Performance regressions | Budgets and nightly benchmarks from M0 (Module 29) |
| Single high-value server | Layered security, signed updates, backups and drills |

### Decisions log

| Date | Decision |
| --- | --- |
| 2026-12-05 | Product renamed Mantle; database-first substrate with open export |
| 2026-12-06 | One bot, one role; project as the knowledge boundary; placement with fallback to the always-on server; configurable permission modes and channels |
| 2026-12-06 | IDE-like dockable layout; per-bot views over shared workspaces; light mobile app |
| 2026-12-07 | General triggers and durable workflows; per-node autonomy; natural-language approvals; away digest |
| 2026-12-07 | Mainstream agents as bots through ACP, CLI and MCP; configurable isolation, delivery and elevation |
| 2026-12-07 | Private networks through a device graph and relays |
| 2026-12-08 | Tainted-session rule on by default; no forced offline inference; automatic staged updates; multiple backup destinations; first-party and own plugins in v1 |
| 2026-12-08 | Multi-user from the start; devices private, shared only by invitation with configurable permissions and no quotas |
| 2026-12-08 | Wake packets; rich document review with an embedded office editor; always ask when routing is uncertain; idle and manual summarization; copy small library files, link large ones; content search on for project folders |
| 2026-12-08 | Accounts with slider check and token enrollment; provider gateway with OpenCode Go and DeepSeek usage cards; Knowledge Import Skill; performance targets; testing strategy; PostgreSQL-only server; new deployment with one-time import from Octopus |

### Open questions

- Embedding model: chosen in M3 by benchmark on mixed Chinese and English memory.
- Chinese full-text tokenizer: zhparser or pg\_bigm, chosen in M2 by benchmark.
- Office editor: OnlyOffice or Collabora, chosen in M4 after checking licence terms and performance.
- Per-user encryption at rest versus server-side search over encrypted data: decided in M7.
- Nested groups: not in v1 (flat groups).
