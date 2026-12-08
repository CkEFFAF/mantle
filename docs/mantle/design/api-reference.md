# API reference

The public API is served under `/v1` by the gateway (Module 6). The web app, CLI, plugin bridge, MCP server and external apps all use it; the admin API is under `/admin/v1` and needs the admin role. The OpenAPI document at `/v1/openapi.json` is the source of truth; TypeScript and Python clients are generated from it.

### Conventions

- **Authentication:** the session cookie (web app, with a CSRF header on writes) or `Authorization: Bearer <token>`. Every call is checked against the token's grants and the permission engine.
- **Step-up:** endpoints marked ↑ need a password or second-factor check within the last 10 minutes; otherwise they return `step_up_required`.
- **Idempotency:** every mutating call accepts `Idempotency-Key`.
- **Pagination:** keyset, `?after=<cursor>&limit=` (max 200); responses carry `next`.
- **Concurrency:** writes to versioned objects send `If-Match: <version>`; a mismatch returns `version_conflict` with the current object.
- **Times** are RFC 3339 in UTC; money is a decimal string with a currency.
- **Long operations** return `202` with a handle; progress arrives over the WebSocket.

### Auth and account

| Method and path | Purpose |
| --- | --- |
| `POST /v1/auth/slider` | Create a slider challenge (image, challenge id) |
| `POST /v1/auth/register` | Username, email, password, slider result, optional invite code |
| `POST /v1/auth/verify-email` | Confirm with link token or code |
| `POST /v1/auth/login` | Username or email, password, slider result when required; returns `mfa_required` if a second factor is on |
| `POST /v1/auth/mfa` | TOTP code, passkey assertion or recovery code |
| `POST /v1/auth/step-up` | Re-check for sensitive actions |
| `POST /v1/auth/logout` | End this session |
| `POST /v1/auth/password-reset` / `…/confirm` | Request and complete a reset |
| `GET /v1/me`, `PATCH /v1/me` | Profile, locale, time zone |
| `GET /v1/me/sessions`, `DELETE /v1/me/sessions/{id}` | List and revoke sessions; `DELETE /v1/me/sessions` signs out everywhere |
| `POST /v1/me/credentials` ↑, `DELETE …/{id}` ↑ | Add or remove TOTP and passkeys; regenerate recovery codes |
| `GET/POST /v1/tokens` ↑, `DELETE /v1/tokens/{id}` | Personal access tokens with grants |

### Devices

| Method and path | Purpose |
| --- | --- |
| `POST /v1/devices/enrollment-tokens` ↑ | Create a token; returns install commands, QR payload and link |
| `POST /v1/devices/enrollment-tokens/{id}/send` | Send via a connected channel or push to a gateway device |
| `POST /v1/devices/enroll` | Called by the device client: token, public key, inventory; returns certificate |
| `POST /v1/devices/{id}/renew` | Certificate renewal (mutual TLS) |
| `GET /v1/devices`, `GET /v1/devices/{id}` | Own and granted devices with inventory, capabilities, path, status |
| `PATCH /v1/devices/{id}`, `POST /v1/devices/{id}/revoke` | Rename, labels, local policy requests; revoke |
| `GET /v1/devices/graph` | Devices and links (Module 11) |
| `POST /v1/devices/{id}/invitations` ↑ | Permissions, access end, code validity, uses, confirmation |
| `POST /v1/invitations/redeem` | Guest redeems a code |
| `POST /v1/invitations/{id}/confirm` | Owner approves or refuses a redemption |
| `GET /v1/devices/{id}/grants`, `PATCH /v1/grants/{id}`, `POST /v1/grants/{id}/revoke` | Manage guests |

### Substrate

| Method and path | Purpose |
| --- | --- |
| `GET/POST /v1/scopes`, `PATCH /v1/scopes/{id}` | Scope tree, projects and tasks scopes |
| `POST /v1/memory/recall` | Query with scope, kinds, limit; returns hits with scores and sources |
| `POST /v1/memory`, `PATCH /v1/memory/{id}`, `POST /v1/memory/{id}/retract` | Write, revise, retract |
| `GET /v1/memory/review`, `POST /v1/memory/review/{id}` | Candidates: accept, edit, move scope, reject |
| `PUT /v1/records/{id}`, `GET /v1/records/{id}`, `POST /v1/records/query` | Typed records |
| `POST /v1/records/{id}/links`, `GET /v1/records/{id}/history` | Links and versions |
| `GET /v1/events?scope=&after=` | Event feed |
| `POST /v1/refs`, `GET /v1/refs/{id}/resolve`, `GET /v1/backlinks?target=` | References (25.1) |
| `GET/POST/DELETE /v1/scopes/{id}/pins` | Pins |

### Bots, conversations and tasks

| Method and path | Purpose |
| --- | --- |
| `GET/POST /v1/bots`, `PATCH /v1/bots/{id}` | Bots, roles, devices, permission modes, model profiles, runtime |
| `GET /v1/agents/scan?device=` | Agents detected on a device (Module 10) |
| `GET /v1/conversations?scope=`, `GET /v1/threads/{id}/messages` | Conversations and threads |
| `POST /v1/threads/{id}/messages` | Send; returns immediately with the routing decision (`new_task`, `steer`, `status`, `control`, `ask`) |
| `POST /v1/threads/{id}/summarize` | Summarize now |
| `POST /v1/threads/{id}/handoff` | Hand to another bot with a package |
| `GET /v1/tasks?bot=&status=`, `GET /v1/tasks/{id}` | Tasks with progress and relations |
| `POST /v1/tasks/{id}/{action}` | `interrupt`, `pause`, `resume`, `cancel`, `retry`, `move`, `priority`, `rename` |
| `GET /v1/runs/{id}` | Run details, lease, device |

### Automation

| Method and path | Purpose |
| --- | --- |
| `GET/POST /v1/triggers`, `PATCH/DELETE /v1/triggers/{id}`, `POST /v1/triggers/{id}/fire` | Triggers and wake-ups, with resume notes |
| `GET/POST /v1/workflows`, `POST /v1/workflows/import` | Workflows; import any format through converters |
| `GET /v1/workflow-runs/{id}`, `POST …/{id}/{pause\|resume\|stop}` | Running workflows |
| `GET /v1/approvals`, `POST /v1/approvals/{id}` | Decide: approve, reject, modify (structured changes), or a natural-language reply |
| `POST /v1/pause` | Global pause on or off |

### Files and library

| Method and path | Purpose |
| --- | --- |
| `GET /v1/files/{device}/list?path=`, `GET …/read?path=&range=` | Browse and read through the device file service |
| `PUT /v1/files/{device}/write?path=` | Save with `If-Match: <hash>` |
| `POST /v1/files/search` | Name and content search across online devices (streams results) |
| `GET /v1/documents/{id}/wopi` | Office editor session for a file or library item |
| `GET/POST /v1/comments`, `PATCH /v1/comments/{id}` | Anchored comments, suggestions, bot tasks, resolve |
| `GET/POST /v1/library`, `PATCH /v1/library/{id}`, `POST /v1/library/search` | Library items, versions, stored or linked |
| `POST /v1/blobs` (chunked), `GET /v1/blobs/{hash}` | Upload and download by hash |
| `POST /v1/transfers` | Ensure a blob is available on a device; returns the chosen path |

### Models and usage

| Method and path | Purpose |
| --- | --- |
| `GET/POST /v1/providers` ↑, `PATCH/DELETE /v1/providers/{id}` ↑, `POST /v1/providers/{id}/test` | Provider accounts and keys |
| `GET /v1/models`, `PATCH /v1/models/{account}/{model}` | Catalog; enable or disable |
| `GET /v1/usage?group_by=&from=&to=` | Spend and tokens by bot, project, model, provider |
| `GET /v1/usage/windows` | Quota windows per account, with source and age; `POST …/refresh` |
| `GET /v1/usage/schedules` | Time-of-day pricing schedules (DeepSeek peak windows) |
| `GET/POST/PATCH/DELETE /v1/usage/limits` | User-set limits and their actions |
| `GET/PUT /v1/routing` | Profiles and bindings per level |

### Platform

| Method and path | Purpose |
| --- | --- |
| `GET /v1/search?q=` | Palette search across everything the caller can read |
| `GET /v1/commands` | Command registry for the palette |
| `GET /v1/notifications`, `POST /v1/notifications/{id}/seen`, `GET/PUT /v1/attention` | Inbox and attention mode |
| `GET/POST /v1/templates`, `PATCH /v1/templates/{id}` | Template library |
| `GET /v1/actions?run=&since=`, `POST /v1/actions/undo` | Action log and undo by action, task or time window |
| `POST /v1/imports`, `POST /v1/imports/{id}/{bundle\|map\|run\|commit\|undo}`, `GET /v1/imports/{id}` | Knowledge import |
| `GET/POST /v1/plugins` | Own plugins and approved permissions |
| `POST /v1/exports` ↑ | Per-user export |
| `GET/POST /v1/backups/destinations` ↑ | The user's export destinations; instance backups are in the admin API |

### Admin (`/admin/v1`)

Users (create, suspend, reset, delete), registration mode and invite codes, instance provider accounts and which users may use them, first-party plugins, backups and destinations, restore drills, health, break-glass grants. No endpoint returns user content.

### Real-time channel

`GET /v1/ws` upgrades to one multiplexed WebSocket. The client sends `subscribe` with channels and a resume cursor; the server sends deltas.

| Channel | Messages |
| --- | --- |
| `thread:<id>` | `message.created`, `token`, `reasoning`, `tool.call`, `tool.result`, `routing.ask` |
| `task:<id>` and `tasks:<scope>` | `task.updated` (status, progress, title), `approval.requested` |
| `presence:<object>` | `presence.join`, `presence.leave`, `presence.cursor` |
| `notifications` | `notification.created`, `notification.withdrawn` |
| `usage` | `window.updated`, `limit.reached` |
| `devices` | `device.status`, `device.path` |

Progress messages are coalesced; final states are always delivered; reconnecting with the last cursor replays what was missed.

### MCP tools

| Tool | Grant needed |
| --- | --- |
| `recall`, `get_project_context`, `query_records`, `open_ref` | Read on the scope |
| `remember`, `add_note` | `memory.write` (stored as untrusted claims for external apps) |
| `post_message`, `request_task`, `ask_user` | Messaging in the scope |
| `update_task`, `publish_artifact` | On the caller's own task |
| `create_trigger` | `trigger.create` |
| `ensure_available` | Read on the blob and a device it may use |
| `import.*` | Import on the target scopes |

### Error codes

| Code | HTTP | Meaning |
| --- | --- | --- |
| `unauthenticated` | 401 | No valid session or token |
| `mfa_required`, `step_up_required` | 401 | Second factor or recent re-check needed |
| `slider_required`, `slider_failed` | 400 | Slider check needed or not passed |
| `forbidden`, `scope_forbidden` | 403 | Grants or permission mode deny it |
| `approval_required` | 202 | Action waits for approval; body has the approval id |
| `not_found` | 404 | Doesn't exist or isn't visible to the caller |
| `version_conflict` | 409 | `If-Match` didn't match |
| `validation_failed` | 422 | Schema errors, with fields |
| `rate_limited` | 429 | Gateway rate limit; `Retry-After` set |
| `usage_limit_reached` | 429 | A user-set limit; body says which and its action |
| `provider_unavailable` | 503 | No binding could serve the profile |
| `device_unavailable` | 409 | No device can run it now; task waits |
| `locked` | 423 | Account locked, or file locked by another editor |

### Event types

| Family | Examples |
| --- | --- |
| Auth | `user.registered`, `login.succeeded`, `login.failed`, `session.revoked`, `token.created` |
| Devices | `device.enrolled`, `device.online`, `device.unreachable`, `device.revoked`, `grant.created`, `grant.revoked` |
| Substrate | `memory.written`, `memory.superseded`, `record.changed`, `context.compiled` |
| Work | `task.created`, `task.status`, `run.state`, `run.completed`, `approval.decided` |
| Automation | `trigger.fired`, `workflow.node`, `workflow.stopped` |
| Files | `file.saved`, `comment.created`, `library.item.added`, `transfer.completed` |
| Models | `model.call`, `provider.failover`, `window.updated`, `limit.reached` |
| Platform | `action.undone`, `import.committed`, `plugin.installed`, `backup.completed`, `access.denied` |
