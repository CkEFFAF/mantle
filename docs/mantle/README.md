# Mantle design handoff

Mantle is the redesign of Octopus into a user-owned, multi-user personal context server: scoped memory and typed records, a private device network (including machines behind relays), and bots — native ones and existing agents such as Claude Code or Codex — acting within permissions each user controls.

This folder is the complete handoff for implementation. **Claude Code: start with [`START-HERE.md`](START-HERE.md).**

| Document | Contents |
| --- | --- |
| [`START-HERE.md`](START-HERE.md) | Handoff for Claude Code: reading order, non-negotiables, decisions to confirm, the M0 task list with checks, definition of done |
| [`requirements.md`](requirements.md) | Project requirements: product summary, users, goals, FR-1…FR-19, NFRs, performance targets, acceptance journeys, hard constraints, decisions |
| [`architecture.md`](architecture.md) | System architecture specification: layers, tenancy, runtime topology, code structure and boundaries, data model, module flows, security model, failure handling, milestones |
| [`design/technical-design.md`](design/technical-design.md) | Full technical design: 30 modules, data models, interactions, security, deployment, operations, plan, risks |
| [`design/database-schema.md`](design/database-schema.md) | PostgreSQL migrations 0001–0008, row-level security, Octopus data mapping |
| [`design/api-reference.md`](design/api-reference.md) | `/v1` API, WebSocket channels, MCP tools, error codes, event types |
| [`design/experiments-plugin-spec.md`](design/experiments-plugin-spec.md) | Reference plugin (manifest v2) |
| [`design/plugin-ux.md`](design/plugin-ux.md) | Plugin UX for Experiments, Papers, Office and Life |
| [`ui/`](ui/README.md) | 27 UI layout images from the prototype, with captions |
| [`prototype/index.html`](prototype/index.html) | The interactive prototype (one static file; open in a browser) |

## Living sources

- Design document (Claude Doc, the editable original these Markdown files were exported from on 2026-12-08): https://claude.ai/artifact/BB7N162RSfpe9gDD7h7jCU
- Interactive prototype, hosted: https://claude.ai/artifact/5vHTiBGQhcCbMjrQEQBkrf (the copy in `prototype/` is newer)

The Markdown in this folder is the version of record for implementation. If the living document changes, re-export and update these files in the same pull request as any code that depends on the change.
