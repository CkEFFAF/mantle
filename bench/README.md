# Mantle benchmarks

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

The nightly event benchmark measures 1,000 committed PostgreSQL event appends across two tenants and eight concurrent writers. It reports committed events per second and p95 append latency, including transaction commit. M1 uses these measurements as a baseline for M2-06. Set `MANTLE_TEST_EVENT_BENCH_REPORT` to save the JSON report.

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
