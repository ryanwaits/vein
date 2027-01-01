<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/vein-dark.png">
    <img alt="Vein" src="docs/brand/vein-light.png" width="400">
  </picture>

**Fast, zero-Docker PostgreSQL for local development, parallel CI, and AI agent sandboxes.**

[Install](#1-install-21-mb-native-binary) · [Test helpers](#2-drop-in-parallel-test-helpers-zero-docker) · [Benchmarks](#measured-benchmarks-vs-native-postgresql-18) · [Status](#honest-status-what-vein-is--and-isnt-yet)

</div>

> [!WARNING]
> **Vein is early beta (`v0.5.8-beta`) — built for local dev, parallel CI, and AI agent sandboxes, not production.**
> CLI flags and WAL format may change before `1.0`. Targets [Blood](https://blood-lang.org) `v0.0.28`.

Stop waiting for Docker containers to boot, or running database tests one-by-one so they don't clobber each other.

**`vein`** is a lightweight, standalone database engine written from scratch in [Blood](https://blood-lang.org) that speaks the real PostgreSQL network protocol. Point your existing Postgres client, ORM, or test suite at it — no code rewrites, no mocks, no containers — and fork isolated copies of your migrated database in milliseconds.

---

## Why Use Vein?

<p align="center">
  <img alt="Vein 0.5.8-beta vs PostgreSQL 18 live side-by-side terminal benchmark" src="docs/brand/vein-vs-pg18.gif" width="840">
</p>

- **True local Copy-on-Write branching (no cloud, no Docker, no ZFS):** Standard local Postgres copies every file on disk for `CREATE DATABASE ... TEMPLATE` (~250 ms/fork), and true CoW branching previously required cloud-only hosted engines or OS filesystem hacks. Vein builds CoW page trees right into a **2.1 MB native binary** — offline, `$0`, and **< 1 ms per branch** in `--memory` mode (4 ms with full `fsync`).
- **Parallel AI agent sandboxes & worktrees:** Spin up 10 coding agents or git worktrees at once; each forks your migrated `main` database in milliseconds and can run destructive refactors, migrations, or edge-case seeds without touching `main` or colliding with other agents.
- **Pre-merge migration & upgrade-path simulation:** Fork `main` in < 1 ms to test competing PR migrations (`A then B`, `B then A`) or upgrade-from-older-revision schema parity before merging — workflows that used to be too slow to run on every PR.
- **Massively parallel local & CI tests:** Run 12+ packages or 50+ test files simultaneously against a single process with zero Docker pull/boot tax.
- **Real Postgres semantics, built for reliability:** Enforces real `PK`, `FK` cascades, `UNIQUE`, `CHECK`, and `EXCLUDE` constraints, `READ COMMITTED` / `REPEATABLE READ` / `SAVEPOINT`, `FOR UPDATE SKIP LOCKED`, row & statement triggers, `PL/pgSQL` `DO` blocks, `JSONB`, arrays, exact `NUMERIC`, `COPY FROM STDIN`, `LISTEN/NOTIFY`, advisory locks, schema role ACLs (`42501`), plus pure-Blood **`pgvector`** and **Full-Text Search** — all with **zero `unsafe` code** and crash-tested under deterministic simulation (`SimFs` 512-byte torn-write sweeps).

---

## Quick Start

### 1. Install (2.1 MB Native Binary)

**Homebrew (macOS Apple Silicon & Linux x86_64):**
```sh
brew install ryanwaits/tap/vein
```

**Install script (curl + SHA256 verification):**
```sh
curl -fsSL https://raw.githubusercontent.com/ryanwaits/vein/main/scripts/install.sh | sh
```

Or start Vein directly:

```sh
# Ephemeral mode for local tests & CI (fast, auto-cleans temp WAL on exit)
vein serve --memory --port 5433

# Durable mode (full fsync WAL persistence)
vein serve --port 5433 --wal ./vein.wal
```

### 2. Drop-In Parallel Test Helpers (Zero Docker)

Copy the single-file helper for your stack from [`helpers/`](helpers/):

- **TypeScript / Bun / Vitest / Jest** ([`helpers/ts/vein.ts`](helpers/ts/vein.ts) — zero npm dependencies):
  ```ts
  import { startVein } from "./helpers/ts/vein";

  const vein = await startVein();       // boots on OS-assigned port (--memory)
  await runMigrations(vein.url);        // migrate once on `main`

  // Run 16+ test files in parallel — ~1 ms per isolated branch:
  await vein.withBranch(async (dbUrl) => {
    // isolated writable CoW copy of `main`; auto-dropped when callback ends
  });
  await vein.stop();
  ```
- **Python / Pytest** ([`helpers/python/vein_pytest.py`](helpers/python/vein_pytest.py)): session-scoped `vein_server` + per-test `vein_branch` fixture.
- **Go** ([`helpers/go/veintest.go`](helpers/go/veintest.go)): `baseURL := veintest.Start(t)` + `dbURL := veintest.Branch(t, baseURL)` with `t.Parallel()` & `t.Cleanup`.

**GitHub Actions (Zero Docker Pull):**
```yaml
- uses: ryanwaits/vein@main
- run: vein serve --memory --port 5433 --quiet &
```

### 3. Connect With Any Standard Postgres Driver

Vein speaks PostgreSQL Wire v3, so your existing tools work out of the box:

```sh
# psql
psql -h 127.0.0.1 -p 5433 -d main
```

Verified with:
- **`psql`** (including `\dt`, `\copy`, `\c`)
- **Node / TypeScript:** `pg` (`node-postgres`), `postgres.js`, Bun SQL, **Drizzle ORM**, **Prisma Client**, **Kysely**
- **Go:** `pgx/v5` (strict binary protocol & prepared statements)
- **Python:** `psycopg` v3 (`Decimal` & streaming `cur.copy()`), **SQLAlchemy 2.0** (`create_all`, `inspect`, relationships, nested savepoints)

### 4. Fork Isolated Test Databases in Milliseconds

Run migrations once on `main`, then branch per test file or agent:

```sql
-- Fork an instant, writable copy of your migrated schema + seed data
CREATE DATABASE test_billing TEMPLATE main;

-- Connect to test_billing, run destructive tests, then drop cleanly
DROP DATABASE test_billing WITH (FORCE);
```

Your `main` database stays untouched, and parallel workers never fight over shared rows.

---

## Measured Benchmarks (vs. Native PostgreSQL 18)

Measured on Apple Silicon over persistent TCP (`127.0.0.1`) using a real 247-migration production schema (89 tables, 909 columns, 6 triggers, verified 0-diff against Postgres 18):

| Workload | PostgreSQL 18 | `vein 0.5.8-beta` | Speedup |
|---|---|---|---|
| **247-file migration chain** (89 tables, 6 triggers) | 844 ms | **271 ms** (`batch`) / **318 ms** (`sync`) | **2.6× – 3.1× faster** |
| **16× `CREATE DATABASE ... TEMPLATE main`** (89 tables, full `fsync`) | 4,308 ms (269 ms/fork) | **68.4 ms** (4.27 ms/fork) | **63× faster** |
| **16× Fork + `DROP DATABASE ... WITH (FORCE)`** | 6,176 ms | **150.0 ms** | **41× faster** |
| **Binary footprint** | Full PG server install / Docker image | **2.1 MB** single binary | Zero dependencies |
| **Full 12-package monorepo suite** (249 migrations, 12 parallel CoW DBs) | Docker Postgres + serial/heavy setup | **5,194 / 5,194 behavioral tests (100%) in 30s** | Zero Docker (`10` PG `EXPLAIN` planner-text tests gated via `isVein()`) |

### CI, Agent & Infrastructure Economics

Vein does not speed up JS bundling or application CPU, so total CI savings depend on how much of your suite is database-bound. Where it directly cuts cost and latency:

- **$0 ephemeral test & agent branches:** Replaces hosted branching databases used solely for PR test suites or coding-agent sandboxes with a local 2 MB binary.
- **Zero Docker pull/boot tax:** Drops container startup + healthcheck overhead (~10–25s per CI job) to ~15 ms (`vein serve --memory --port 0`).
- **Higher parallelism on standard runners:** CoW branches share ~98% of unchanged pages in RAM, letting 8–16 parallel test workers run on a 2-core CI runner instead of upgrading to larger paid runners.
- **Faster agent iteration loops:** Each worktree or agent gets a conflict-free, migrated Postgres on an OS-assigned port in ~300 ms, reducing flaky shared-DB retries and wasted LLM turns.

---

## Honest Status: What Vein Is — and Isn't Yet

Vein is currently **v0.5.8-beta** — built and tested for **local development, CI test runners, and AI agent sandboxes**. It is **not** intended for production workloads.

| Capability | Status | Notes |
|---|---|---|
| Core SQL (`SELECT`, `JOIN`, `CTE` / `RECURSIVE`, `LATERAL`, `UNION`, `ORDER/GROUP/HAVING`, windows, `ON CONFLICT`, `DELETE ... USING`, `UPDATE ... FROM`) | Supported | Verified across real-world multi-package test suites |
| Types (`int`, `bigint`, `bool`, `text`, `bytea`, `uuid`, `timestamptz`, `jsonb`, arrays, arbitrary-precision `numeric`) | Supported | Exact `BigDec` math (no float rounding or `i64` overflow) |
| Constraints & Indexes (`PK`, `UNIQUE`, `FK` cascades, `CHECK`, `EXCLUDE`, partial/expression indexes) | Supported | Enforced on `INSERT`, `UPDATE`, and `COPY FROM STDIN` |
| Transactions & Concurrency (`READ COMMITTED`, `REPEATABLE READ`, `SAVEPOINT`, `FOR UPDATE [SKIP LOCKED]`, advisory locks, `LISTEN/NOTIFY`) | Supported | Non-blocking Poll reactor with deadlock detection (`40P01`) |
| Bulk loading (`COPY ... FROM STDIN` CSV & TEXT) | Supported | Streaming PG Wire `CopyIn` with full constraint checks |
| Procedural SQL (`DO $$` blocks, row & statement triggers with `REFERENCING NEW/OLD TABLE`, `CREATE FUNCTION`) | Supported | Covers standard migration, live-rewrite, & trigger workflows |
| Instant CoW Branching (`CREATE DATABASE ... TEMPLATE`, `DROP DATABASE ... WITH (FORCE)`) | Supported | Millisecond zero-copy forks with automatic page GC |
| Vector Search (`vector(N)`, `<->`, `<=>`, `<#>`, `l2_distance`, `cosine_distance`, `inner_product`) | Supported | Pure-Blood `CREATE EXTENSION vector` (no C extension ABI needed) |
| Basic Full-Text Search (`to_tsvector`, `to_tsquery`, `plainto_tsquery`, `@@`, `ts_rank`) | Supported | Supports `&`, `\|`, `!`, and `prefix:*` queries |
| Schema Roles & ACLs (`CREATE ROLE`, `SET [LOCAL] ROLE`, `GRANT`/`REVOKE` -> `42501`) | Supported | Schema-level read/write/DDL isolation (Row-Level Security `CREATE POLICY` not yet) |
| `SERIALIZABLE` isolation | **Not yet** | Explicitly rejected with SQLSTATE `0A000` (never silently downgraded) |
| External C Extensions (`PostGIS`, `TimescaleDB`, custom `.so`) | **Not yet** | No C ABI extension host (keeps 0 `unsafe` & ~2.1 MB binary) |
| Streaming replication, PITR, multi-GB out-of-core datasets | **Not yet** | Single-node, memory-resident with WAL + checkpoints |
| PostgreSQL `EXPLAIN` planner text parity | **Non-goal** | Vein has its own execution engine — gate PG-planner-only `EXPLAIN` tests with `skipIf(isVein())` (see below) |

### Gating Postgres-Planner-Only (`EXPLAIN`) Tests

Because Vein does not clone PostgreSQL's C cost-based optimizer, tests that assert exact PostgreSQL `EXPLAIN` planner text (e.g. `"Index Only Scan using ..."`) should only run against your production-matching Postgres CI gate. `startVein()` sets `VEIN=1` automatically, so you can keep local & PR Vein runs 100% green (`0 fail`):

```ts
import { isVein } from "./helpers/ts/vein"; // or Boolean(process.env.VEIN)

describe.skipIf(isVein())("postgres index plan contracts", () => {
  // Runs on real Postgres in deploy/nightly CI; cleanly skipped on Vein
});
```

---

## CLI Reference

```text
vein serve [OPTIONS]
  --host <addr>           Bind address (default: 127.0.0.1)
  -p, --port <port>       TCP port (default: 5433; 0 = OS-assigned)
  --wal <path>            WAL file path (default: /tmp/vein.wal)
  --memory                Ephemeral CI mode (temp WAL, no fsync, auto-clean)
  --durability <mode>     sync (default) | batch | ephemeral
  -q, --quiet             Suppress startup banner
  --log-errors            Log SQL/protocol errors to stderr
  -h, --help              Show help

vein bench [--json] [--wal <path>] [--durable]
vein version
```

---

## Building From Source

Requires [Blood](https://blood-lang.org) `v0.0.28`:

```sh
export PATH="$HOME/.blood/bin:$PATH"

blood check --all-errors   # Type-check & verify zero-unsafe invariants
blood test --guard         # Run all 29 guarded tests (DST crash sweeps, fuzzers, SQL/vector/FTS parity)
blood build -o ./vein      # Compile ~2.1 MB native release binary

# Run the live differential parity oracle against native PostgreSQL 18 (90/90 0-diff)
uv run --with "psycopg[binary]" python3 scripts/diff_pg18.py
```

---

## Where Vein Is Headed

1. **v0.5 Beta (Now):** Zero-Docker, ~2 MB prebuilt native binaries (`darwin-arm64` & `linux-x86_64`) with sub-millisecond (`--memory`) / 4 ms (`sync`) Copy-on-Write branching, drop-in TypeScript/Python/Go test helpers, built-in pure-Blood `pgvector` & FTS, and 42/42 0-diff differential parity against PostgreSQL 18.
2. **Next:** `linux-arm64` release builds, Homebrew tap (`brew install`), `COPY ... TO STDOUT`, and broader real-world app & ORM test coverage.
3. **Long-Term:** The default instant-branching Postgres runtime for parallel CI pipelines and AI coding agent sandboxes.
