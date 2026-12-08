# Mantle M0 benchmarks

Run these commands from the repository root while `mantle-server` is running locally.

```sh
uv run mantle-bench run --output bench-results.json
uv run mantle-bench generate --size smoke --output bench-data.jsonl
```

The HTTP benchmark warms the health and OpenAPI routes, then makes 50 measured reads per route over a persistent connection. `--samples` sets the sample count. The JSON report includes nearest rank p95 timings in milliseconds and any budget failures. `bench/budgets.json` sets the M0 read budget to 50 ms per endpoint, using the [Module 29 read target](../docs/mantle/design/technical-design.md#module-29-performance-architecture-and-targets).

The smoke dataset has two users, two project scopes per user, and ten memory items per user. `--size reference` streams 20 users, ten project scopes per user, and 100,000 memory items per user. Each user also has a root scope. IDs and tenant relationships are reproducible across runs. The JSONL fixtures contain synthetic records for future database workloads.

Capture a baseline on the same benchmark host and compare a later run against it. A p95 increase greater than 10% fails even when the timing remains within the absolute budget.

```sh
uv run mantle-bench run --samples 200 --output baseline.json
uv run mantle-bench run --samples 200 --baseline baseline.json --output candidate.json
uv run mantle-bench check --results candidate.json --baseline baseline.json
```

The exit status is 0 when the budgets pass, 1 when any budget fails, and 2 when the benchmark cannot run or read its inputs.
