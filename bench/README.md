# Mantle benchmarks

## Standalone device idle

From `device/`, run `uv run --locked pytest tests/test_idle.py -q -s` with
`MANTLE_TEST_DEVICE_IDLE_REPORT` set to a new JSON file. Set
`MANTLE_REQUIRE_DEVICE_IDLE_BUDGET=1` as well for the release check. This mode
writes both measurements before failing on any missed target. Passing these
two diagnostic profiles still requires separate default deployment measurements
before release. Without a report
path the normal device suite checks both handshakes and deferred imports in a
few seconds. The gateway, personal credentials and PostgreSQL are unnecessary.
See the [profiles and measurement limits](../docs/development/m7-device-idle.md).

## Server benchmarks

Run these commands from the repository root while `mantle-server` is running locally.

```sh
uv run mantle-bench run --output bench-results.json
uv run mantle-bench generate --size smoke --output bench-data.jsonl
```

The HTTP benchmark warms the health and OpenAPI routes, then makes 50 measured reads per route over a persistent connection. `--samples` sets the sample count. The JSON report includes nearest rank p95 timings in milliseconds and any budget failures. `bench/budgets.json` sets the M0 read budget to 50 ms per endpoint, using the [Module 29 read target](../docs/mantle/design/technical-design.md#module-29-performance-architecture-and-targets).

For identity measurements, start the gateway with M1 enabled on a loopback address and use a disposable account with MFA disabled. Set `MANTLE_BENCH_PASSWORD` in the benchmark process environment. The report adds login, profile read and write, and personal access token profile read timings. The run restores the account locale, revokes the benchmark token, and signs out its session.

```sh
uv run mantle-bench run --samples 20 --identity-login bench_member --output identity-results.json
uv run mantle-bench check --results identity-results.json
```

The integration suite creates its own disposable account, starts a loopback gateway with the default Argon2id settings, and enforces the identity budgets. Set `MANTLE_TEST_IDENTITY_BENCH_REPORT` to keep its JSON report.

The device benchmark verifies v4 challenge authentication and heartbeat round trips against a test-owned loopback gateway and disposable PostgreSQL database. Set `MANTLE_TEST_DEVICE_BENCH_SCALE=reference` for 1,000 simultaneous connections with three heartbeats per connection at 25-second intervals. The report records both the initial fleet startup timing and the handshake timing for individual devices joining the active fleet. The process CPU measurement includes the gateway and simulated peers, normalized to the four-core reference machine. Set `MANTLE_TEST_DEVICE_BENCH_REPORT` to retain the count, timings, and CPU results.

For M4-03, run `uv run --locked pytest -q -s tests/integration/library_transfer.py` with an empty disposable database or Testcontainers. The probe warms the local disk backend and measures 256 MiB in each direction through an authenticated loopback gateway. A separate process generates the traffic and verifies SHA-256. The report includes the observed rate, process CPU seconds, and estimated CPU percentage at 100 MB/s on four cores. It reports budget misses separately from transfer integrity failures. See [library measurements](../docs/development/m4-library.md).

The nightly event benchmark measures 1,000 committed PostgreSQL event appends across two tenants and eight concurrent writers. It reports committed events per second and p95 append latency, including transaction commit. M1 uses these measurements as a baseline for M2-06. Set `MANTLE_TEST_EVENT_BENCH_REPORT` to save the JSON report.

The M2 workspace benchmark runs `uv run --locked pytest tests/integration/event_delivery_load.py -s`. Eight writers offer 550 PostgreSQL appends per second for 30 seconds while 1,000 authenticated WebSockets subscribe to tenant events from four client processes. It verifies every expected frame and measures p95 from append start to client receipt. The targets are at least 500 committed events per second and less than 200 ms p95 delivery latency.

The server and writers share the same Uvicorn loop selection as the gateway. The report identifies the actual loop and records that thread's CPU time, writer scheduling lag, and append latency. Per-message WebSocket compression is off, matching M2. Set `MANTLE_TEST_WORKSPACE_EVENT_REPORT` to save the JSON evidence. Set `MANTLE_TEST_WORKSPACE_EVENT_LOOP=asyncio` to run the control with Python's built-in loop and the same workload.

The M2 recall benchmark runs `uv run --locked pytest tests/integration/memory_recall_load.py -s`. It loads 100,000 synthetic memories for each of two tenants and measures p95 of text recall, including the access metadata update. The target is less than 80 ms. Set `MANTLE_TEST_MEMORY_RECALL_REPORT` to save the JSON evidence.

The M2-07 comparison runs in a disposable PostgreSQL image with pinned `zhparser`, SCWS, and `pg_bigm` sources. It measures index size, build time, query p95, and judged results for the current character phrase search and both extensions. It runs on demand in the nightly workflow.

```sh
docker build -f bench/cjk-postgres.Dockerfile -t mantle-cjk-bench:pg16 bench
MANTLE_TEST_POSTGRES_IMAGE=mantle-cjk-bench:pg16 \
  MANTLE_TEST_CJK_REPORT=bench-cjk-results.json \
  MANTLE_REQUIRE_DATABASE_TESTS=1 \
  uv run --locked pytest tests/integration/cjk_search_benchmark.py -q --tb=short
```

```sh
uv run --locked pytest -s tests/integration/event_throughput.py
```

The smoke dataset has two users, two project scopes per user, and ten memory items per user. `--size reference` streams 20 users, ten project scopes per user, and 100,000 memory items per user. Each user also has a root scope. IDs and tenant relationships are reproducible across runs. The JSONL fixtures contain synthetic records for future database workloads.

Capture a baseline on the same benchmark host and compare a later run against it. A p95 increase greater than 10% fails even when the timing remains within the absolute budget.

```sh
uv run mantle-bench run --samples 200 --output baseline.json
uv run mantle-bench run --samples 200 --baseline baseline.json --output candidate.json
uv run mantle-bench check --results candidate.json --baseline baseline.json
```

The exit status is 0 when the budgets pass, 1 when any budget fails, and 2 when the benchmark cannot run or read its inputs.

## Device job receipts

Run `uv run --locked pytest tests/integration/device_sync_benchmark.py -s --tb=short` with the disposable integration database. The nightly suite sets `MANTLE_TEST_SYNC_REPORT` to retain the aggregate JSON timings. The [local replay](../docs/development/m6-device-sync.md#一万条回执的本机基准) checks 10,000 receipts against `device_outbox_10000_seconds`. The device lab separately measures reconnection and LAN traffic.

## Research workloads (m32)

Include a `research_p95_ms` object alongside `p95_ms` in recorded results for
`mantle-bench check --results <report>`. Provide all three measurements in
milliseconds. If comparing against a baseline, both reports must cover the same
workloads. Each p95 must be strictly below the corresponding limit in
`bench/budgets.json`.

- `backlinks_10000` measures a reverse lookup among 10,000 links.
- `board_refresh_8x50000` measures refreshing eight curves of 50,000 points each.
- `idea_tree_50x500` measures loading 50 ideas with 500 variants in total.

The HTTP smoke run does not measure these workloads. A report without this
section leaves research performance unverified.

## Workspace automation (m35 W-03)

Run `uv run --locked pytest tests/integration/automation_overview_load.py -s --tb=short`
with the disposable integration database. Set `MANTLE_TEST_AUTOMATION_OVERVIEW_REPORT`
to a local file path to keep the aggregate timings. The test logs in to the
in-process ASGI gateway, provisions workspaces and creates one schedule per
research and daily Bot in PostgreSQL. Each research overview response must
include only the research members and their schedules.

After one warm-up per endpoint, the test times 50 requests each to the public
smoke endpoints and `GET /v1/automation/overview?workspace=research`. The
nearest-rank p95 of that read must be below 120 ms. This includes browser
session validation and response serialization. It excludes network latency.
Use `mantle-bench check --results <report> --baseline <baseline>` to compare
two recorded runs. Both reports must include `automation_p95_ms` for this
comparison. The public smoke run alone leaves this budget unverified.
