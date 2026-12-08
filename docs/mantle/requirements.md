# Mantle — project requirements

Status: approved design, ready for implementation (2026-12-08). Source of truth: [`design/technical-design.md`](design/technical-design.md); this file pulls the requirements together so they can be tracked and tested. When the two disagree, the technical design wins and this file gets fixed.

## 1. Product in one paragraph

Mantle (built from the Octopus codebase) is a user-owned, self-hosted personal context server. It keeps each person's knowledge and work as scoped, typed data; connects their devices — including machines only reachable through another device on a private network — as a network of capabilities; and runs bots (native ones and existing agents such as Claude Code or Codex) that act on that data and those devices within permissions the user controls. Several users share one server with hard isolation between them.

## 2. Users and deployment

| Who | What they need |
| --- | --- |
| Researcher (primary) | Paper reading, experiment loops on GPU servers, overnight automation with a morning digest, a research memory that bots share by project |
| Developer | Existing coding agents (Claude Code, Codex, OpenCode…) registered as bots with project memory, approvals, worktrees and PR delivery |
| Household / lab member | Own account and devices on a shared server; uses another member's device only through an explicit invitation |
| Instance admin | Users, provider accounts offered to users, backups, upgrades — never user content or devices |

Target deployment: one self-hosted server (4 vCPU / 8 GB reference) running Mantle and PostgreSQL, for a person, household, lab or small team; devices connect outbound. Public multi-tenant SaaS is out of scope.

## 3. Goals and non-goals

#### Goals

1. **Shared, scoped memory.** Knowledge is filed by subject (profile, domain, project, task), not by bot or thread, with provenance and trust on every item.
2. **Focused, efficient context.** Each turn and each wake gets a compiled working set within a budget, so shared knowledge doesn't flood task context or waste tokens.
3. **Typed work.** Projects, experiments, papers, runs and artifacts are records that panels, tools and bots read directly.
4. **A personal device network.** Devices, including those on private networks, offer capabilities; tasks are placed where they can run and move when devices go away.
5. **Proactive bots, existing agents included.** Bots act on events and schedules with configurable autonomy, and mainstream agents join as first-class bots.
6. **Open access and ownership.** One gateway (HTTP, WebSocket, MCP, ACP) for every client, and a complete export in open formats.
7. **Multi-user from the start.** Hard isolation between users; devices private to their owners and shared only by invitation.
8. **Fast and reliable by design.** Performance targets and a full testing strategy are requirements from the first milestone.

#### Non-goals

- Public multi-tenant SaaS: the target is a self-hosted server for a person, a household, a lab or a small team.
- Native phone apps in version 1: the phone uses a light mobile web app (installable as a PWA).
- Building an office suite: an existing editor is embedded (Module 19).
- Training or hosting models: Mantle uses providers and local runtimes.
- Compatibility with upstream Octop: tracking stops; existing data moves over through the Octopus import recipe.

## 4. Functional requirements

#### Functional requirements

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

#### Non-functional requirements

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

## 5. Performance targets (Module 29)

#### Targets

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

## 6. Acceptance: end-to-end journeys (Module 30)

Every milestone exit gate is expressed with these journeys (see [`architecture.md`](architecture.md#development-plan)).

#### End-to-end journeys

These run nightly as full scenarios, and each one is also a demo path in the prototype:

1. Register with the slider check, enroll a laptop and a workstation by token, add GPU2 through the workstation relay, add DeepSeek and OpenCode Go keys, create a project.
2. An overnight experiment loop: the laptop sleeps, work fails over, questions collect into the morning digest.
3. A coding task with Claude Code: delegated, approval with elevation, handoff to the server, pull request.
4. Invite a lab-mate to a device with selected permissions; they run a job; the owner revokes access.
5. Import a ChatGPT export, review it, and confirm that recall uses the new memory.
6. Comment on a selection in a Word document, get a bot's suggestion as a tracked change, accept it.
7. Three concurrent tasks; an ambiguous message makes the bot ask which task it belongs to.
8. Restore the whole server from backup onto a new host and reconnect devices.

#### Invariants checked after every failure test

- No job launched twice; no event lost or delivered out of order within a scope.
- No partial writes; every accepted write is in the event log.
- No data visible across users.
- Every run reaches a final state or is visibly waiting with a reason.

## 7. Hard constraints

- PostgreSQL 16+ is the only server database; every table has `owner_kind`/`owner_id` and forced row-level security. SQLite only for device caches and unit tests.
- Multi-user from the first milestone; devices private to their owner, shared only by per-device invitation with configurable permissions; no resource quotas on devices.
- One access path: every client, including the first-party web app, uses `/v1` with scoped tokens.
- Prompt-injection defences on by default (provenance on everything, tainted-session rule).
- No dual-write with Octopus: a new deployment, with existing data moved once through the Octopus import recipe in M3.
- CI never calls a real model or provider: record/replay and simulators.

## 8. Decisions already made

#### Decisions log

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

#### Open questions

- Embedding model: chosen in M3 by benchmark on mixed Chinese and English memory.
- Chinese full-text tokenizer: zhparser or pg\_bigm, chosen in M2 by benchmark.
- Office editor: OnlyOffice or Collabora, chosen in M4 after checking licence terms and performance.
- Per-user encryption at rest versus server-side search over encrypted data: decided in M7.
- Nested groups: not in v1 (flat groups).
