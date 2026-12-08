# Start here: Claude Code handoff for Mantle

You are picking up **Mantle**, the redesign of Octopus into a multi-user personal context server with a device network and bots. The design is finished and approved. Your job is to build it, milestone by milestone, beginning with **M0 Foundations**. This file tells you what to read, what to build first, what you may not change, and how to prove each step is done.

The repository's own [`AGENTS.md`](../../AGENTS.md) still applies (collaboration principles, surgical edits, `uv run`, `make all` green). Where this file and `AGENTS.md` disagree about **new Mantle code**, this file wins. For existing Octopus code, `AGENTS.md` wins.

## 1. Read in this order

| # | Document | Why |
| --- | --- | --- |
| 1 | [`requirements.md`](requirements.md) | What must be true: FR-1…FR-19, NFRs, performance targets, the 8 acceptance journeys, hard constraints |
| 2 | [`architecture.md`](architecture.md) | Layers, tenancy, topology, package layout and boundary rules, data model, flows, security, milestones |
| 3 | [`design/technical-design.md`](design/technical-design.md) | The full design: 30 modules. Read the module for whatever you are building, not the whole file at once |
| 4 | [`design/database-schema.md`](design/database-schema.md) | Migrations 0001–0008 DDL and the RLS policy. M0 implements 0001 and the RLS helper; later milestones add the rest |
| 5 | [`design/api-reference.md`](design/api-reference.md) | `/v1` conventions, endpoint groups, WebSocket channels, MCP tools, error codes, event types |
| 6 | [`ui/README.md`](ui/README.md) and [`prototype/index.html`](prototype/index.html) | What the product looks and behaves like. Open the prototype in a browser; it is a single static file |
| 7 | [`design/experiments-plugin-spec.md`](design/experiments-plugin-spec.md), [`design/plugin-ux.md`](design/plugin-ux.md) | Plugin reference (M7); skim only |

## 2. Non-negotiables

1. **PostgreSQL only on the server.** 16+, with pgvector. SQLite only for device caches and unit tests that do not touch tenancy.
2. **Multi-user from day one.** Every table has `owner_kind` and `owner_id`, leads its indexes with `owner_id`, and has `ENABLE` + `FORCE ROW LEVEL SECURITY` with the `tenant` policy. The app role has no `BYPASSRLS`. A migration helper creates the policy so no table can be forgotten, and a test fails if any table lacks it.
3. **Devices are private.** No path, admin included, reveals another user's device without a live `device_grant`.
4. **Package boundaries are enforced in CI** (import-linter): `core` imports nothing; `substrate` imports only `core`; everything else reaches `substrate` through its `Protocol`; only `gateway` imports all packages. New code never imports the old Octopus `api/` routers.
5. **Every package exposes a `Protocol` and an in-memory fake**, and a contract test runs both against the same suite.
6. **Injectable clock and ids** (UUIDv7) from `core`; no `datetime.now()` or `uuid4()` elsewhere.
7. **CI never calls a real model or provider.** Use record/replay and the simulators.
8. **One error shape** for every API error: `{"error": {"code", "message", "details", "request_id"}}`; every mutating endpoint accepts `Idempotency-Key`.
9. **No dual-write with Octopus.** The current server keeps running untouched; data moves once in M3 through the import recipe.
10. **Secrets never in the repo, logs or fixtures.**

## 3. Decide before writing code (ask the user)

`AGENTS.md` says to ask rather than guess. Settle these with the user first:

- **Where `src/mantle` lives in the build.** The wheel currently packages only `src/octop`. Recommended: make Mantle a uv workspace member with its own `pyproject.toml` (`mantle` package, its own `make` targets), so `make all` for Octop stays green and the two never import each other.
- **Front end location.** The design names `clients/web/`; the existing dashboard is `dashboard/`. Recommended: a new `clients/web/` for Mantle, leaving `dashboard/` alone.
- **CI.** Recommended: a separate `mantle-ci.yml` workflow with a PostgreSQL 16 + pgvector service container, so Octop's `ci.yml` is unchanged.

## 4. M0 Foundations: the first task

**Exit gate (from the development plan):** the empty skeleton passes the isolation suite and the benchmark pipeline.

Work as a sequence of small pull requests. Each item lists how to check it.

| # | Build | Check it with |
| --- | --- | --- |
| 1 | Package skeleton per [architecture §4](architecture.md#4-code-structure): `core, auth, substrate, context, trust, runtime, automation, models, fabric, files, convo, attention, plugins, importer, ops, gateway`, each with `__init__.py`, a `protocol.py` (empty `Protocol`) and a `fakes.py` | `uv run python -c "import mantle.gateway"`; import-linter contract passes; a deliberate bad import fails it |
| 2 | `core`: settings from `MANTLE_*` env vars (Pydantic v2), `Clock` protocol + `SystemClock` + `FakeClock`, UUIDv7 ids, error types matching the error contract, `TenantContext` | Unit tests incl. Hypothesis for id ordering; `FakeClock.advance()` |
| 3 | Database: Alembic env; migration **0001** (extensions, `owner_kind`, `trust_level`, `mantle_can_read`); the `enable_tenant_rls(table)` helper; app role without `BYPASSRLS` and a separate owner role for migrations | Testcontainers integration test: upgrade/downgrade round trip; helper produces `ENABLE` + `FORCE` + `tenant` policy |
| 4 | Repository base in `substrate`: opens a transaction, runs `SET LOCAL mantle.user_id` / `mantle.group_ids` from `TenantContext`, refuses to run without one | Test: query without context raises; with context sees only own rows |
| 5 | **Isolation suite** (Module 30): a registry of repository queries; a harness that seeds two users and runs every registered query as the other user expecting nothing; a check that every table in `pg_catalog` with `owner_id` has RLS forced | Passes on the skeleton with one sample table (for example `scopes` from 0004) |
| 6 | `gateway`: FastAPI app at `/v1` with `/health` and `/ready` (database, storage), the error contract, request ids, `Idempotency-Key` middleware stub, OpenAPI at `/v1/openapi.json` | Schemathesis run against the OpenAPI document passes |
| 7 | Simulators in `sim/`: device simulator speaking a stub of protocol v4 (connect, heartbeat, inventory), provider simulator (OpenAI-compatible chat + usage; DeepSeek `/user/balance`; OpenCode Go `GET /inference/go/v1/usage` windows) | Each simulator has a smoke test; documented in `sim/README.md` |
| 8 | Model record/replay harness in `models` (keyed by normalized request hash) with a deterministic fake model | Test that a second run makes no network call |
| 9 | `bench/`: `mantle-bench` CLI with a synthetic data generator (users, scopes, memory items at reference sizes) and one load script for `/v1/health` and one read endpoint; results as JSON compared against budgets in a checked-in file | Runs locally; a forced >10% regression fails it |
| 10 | CI workflow: ruff, strict mypy, import-linter, unit, contract, integration (PostgreSQL service), isolation suite, Schemathesis, bench smoke; under 15 minutes | Green on the PR |
| 11 | `docs/specs/`: one short spec per module for M1 (Module 26 accounts and enrollment, the device protocol v4 core, device privacy and invitations), written from the design before code, per the working agreements | Reviewed by the user |
| 12 | `docker compose` dev stack: PostgreSQL 16 + pgvector, `mantle-server`, `mantle-worker` | `docker compose up` then `/v1/ready` returns OK |

Not in M0: any feature behaviour, the web client, real providers, the Chinese tokenizer choice (M2), the embedding model choice (M3).

## 5. After M0

Follow the milestone table in [`architecture.md`](architecture.md#development-plan). M1 is accounts and devices (Module 26, device enrollment by token with inventory, protocol v4 core, invitations and grants, admin). Write each module's spec in `docs/specs/` before its code, behind a feature flag that stays off until the milestone's exit gate passes.

## 6. How to use the prototype

`prototype/index.html` is a self-contained clickable mock-up (Chinese UI) of the finished product. On the sign-in screen, the skip button (`#auSkip`) goes straight to the workspace. Useful paths:

- Overview: home preset 总览 (onboarding checklist, usage cards, tasks, inbox, devices, library).
- Projects: 3DSSG presets 实验循环, 讨论与审阅, 阅读与讨论, 跑实验, 专注阅读; Octopus presets 外部 Agent, 评审.
- Command palette: Ctrl/Cmd+K.

It is a reference for layout, interaction and wording. Its data and logic are fake, and it is not a code base to extend: the real client is React + TypeScript + Vite in `clients/web/`.

## 7. Definition of done for any Mantle pull request

- Tests added for the behaviour, and the suites above green.
- No new table without RLS, and the isolation suite still passes.
- Import-linter passes; no new cross-package imports outside the rules.
- The module's spec is updated if behaviour differs from it.
- Benchmarks within budget.
