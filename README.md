<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/vein-dark.png">
    <img alt="Vein" src="docs/brand/vein-light.png" width="400">
  </picture>

**Fast, zero-Docker PostgreSQL for local development, parallel CI, and AI agent sandboxes.**

[Install](#1-install-24-mb-native-binary) · [Test helpers](#2-drop-in-parallel-test-helpers-zero-docker) · [Benchmarks](#measured-benchmarks-vs-native-postgresql-18) · [Status](#honest-status-what-vein-is--and-isnt-yet)

</div>

> [!WARNING]
> **Vein is early beta (`v0.6.0-beta`) — built for local dev, parallel CI, and AI agent sandboxes, not production.**
> CLI flags and WAL format may change before `1.0`. Targets [Blood](https://blood-lang.org) `v0.0.28`.

**`vein`** is a 2.4 MB standalone PostgreSQL-wire database written in [Blood](https://blood-lang.org). Point your existing Postgres driver, ORM, or test suite at it — no Docker, no mocks, no code changes — and fork isolated copies of your migrated database in under a millisecond.

---

## Why Use Vein?

<p align="center">
  <img alt="Vein 0.5.8-beta vs PostgreSQL 18 live side-by-side terminal benchmark" src="docs/brand/vein-vs-pg18.gif" width="840">
</p>

- **Drop Docker & cut CI bills:** Boots in ~15 ms instead of waiting 15–25s on container pulls/healthchecks, and shares unchanged pages in RAM so 8–16 parallel test workers fit on a cheap 2-core runner.
- **Local database branching for `$0`:** Standard local Postgres copies every file on disk (~250 ms/fork), and true branching usually requires paid cloud services. Vein's Copy-on-Write engine forks your migrated DB in **< 1 ms** locally and offline.
- **Conflict-free AI agents & migration testing:** Give every coding agent, git worktree, or PR its own isolated Postgres — test destructive refactors, competing PR migrations (`A then B`), or upgrade paths without touching `main` or colliding.
- **Real Postgres, not a stub:** Speaks PG Wire v3 with real constraints, transactions, row locks, triggers, `JSONB`, `NUMERIC`, `COPY`, role ACLs, `pgvector`, and FTS — written with **0 `unsafe` code** and crash-tested under deterministic simulation.

---

## Quick Start

### 1. Install (2.4 MB Native Binary)

**Homebrew (macOS Apple Silicon, Linux x86_64 & arm64):**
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

- **TypeScript / Bun / Vitest / Playwright / Jest** ([`helpers/ts/vein.ts`](helpers/ts/vein.ts) — zero npm dependencies):
  ```ts
  import { startVein, connectVein } from "./helpers/ts/vein";

  // Start & migrate ONCE (e.g. in Vitest globalSetup):
  const vein = await startVein();       // boots on OS-assigned port (--memory)
  process.env.VEIN_URL = vein.url;
  await runMigrations(vein.url);        // migrate once on `main`

  // In any parallel test worker (zero extra servers, ~1 ms per branch):
  const workerVein = connectVein();     // reads VEIN_URL / DATABASE_URL
  await workerVein.withBranch(async (dbUrl) => {
    // isolated writable CoW copy of `main`; auto-dropped when callback ends
  });
  ```
  See [`examples/vitest-drizzle/`](examples/vitest-drizzle/) for a complete zero-config Vitest `globalSetup` recipe.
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
- **Node / TypeScript:** `pg` (`node-postgres`), `postgres.js`, Bun SQL, **Drizzle ORM & `drizzle-kit`** (`push`, `generate`, `migrate`, `pull`, relational queries), **Prisma 6** (`db push`, `db pull`, `migrate dev` with shadow DB, `migrate deploy`, `PrismaClient`), **Kysely**
- **Go:** `pgx/v5` (strict binary protocol & prepared statements), **River** job queue
- **Python:** `psycopg` v3 (`Decimal` & streaming `cur.copy()`), **SQLAlchemy 2.0 & Alembic** (`create_all`, `inspect`, `get_enums`, `compare_metadata` 0-diff)

### 4. Instant CoW Branching for Tests, Worktrees & AI Agents

Run migrations once on `main`, then branch from the CLI (`vein branch` / `vein run`) or standard SQL — zero new daemon, talks directly over PG Wire v3 to your running `vein serve`:

```sh
# Fork an isolated branch for a git worktree or coding agent (<1 ms):
export DATABASE_URL=$(vein branch create feat-auth)

# Or run any command/test against an ephemeral branch (auto-dropped on exit):
vein run -- bun test
vein run --from main -- prisma migrate deploy

# Inspect live branches & CoW page sharing, reset to clean main, or drop:
vein branch list          # or --json
vein branch reset feat-auth
vein branch drop feat-auth

# Switch any shell/agent worktree in one line:
eval "$(vein branch env feat-auth)"
```

Or via standard PostgreSQL SQL:

```sql
-- Fork an instant, writable copy of your migrated schema + seed data
CREATE DATABASE test_billing TEMPLATE main;

-- Connect to test_billing, run destructive tests, then drop cleanly
DROP DATABASE test_billing WITH (FORCE);
```

Your `main` database stays untouched, and parallel workers or coding agents never fight over shared rows.

---

## Measured Benchmarks (vs. Native PostgreSQL 18)

Measured on Apple Silicon over persistent TCP (`127.0.0.1`) using a real 252-migration production schema (89 tables, 912 columns, 6 triggers):

| Workload | PostgreSQL 18 | `vein 0.6.0-beta` | Speedup |
|---|---|---|---|
| **252-file migration chain** (89 tables, 912 cols, 6 triggers) | 802 ms | **305 ms** (`batch`) / **351 ms** (`sync`) | **2.3× – 2.6× faster** |
| **16× `CREATE DATABASE ... TEMPLATE main`** (`--memory`) | 3,600 ms (225 ms/fork) | **1.1 ms** (0.07 ms/fork) | **~3,200× faster** |
| **16× `CREATE DATABASE ... TEMPLATE main`** (`sync`, full `fsync`) | 3,600 ms (225 ms/fork) | **68.7 ms** (4.29 ms/fork) | **52× faster** |
| **16× Fork + `DROP DATABASE ... WITH (FORCE)`** (`sync`, full `fsync`) | 5,501 ms | **132.7 ms** (**2.0 ms** in `--memory`) | **41× faster** (`sync`) |
| **Binary footprint** | Full PG server install / Docker image | **2.4 MB** single binary | Zero dependencies |
| **Full 12-package monorepo suite** (252 migrations, 12 parallel CoW DBs) | Docker Postgres + serial/heavy setup | **12/12 packages pass (0 fail)** | Zero Docker (`10` PG `EXPLAIN` planner-text tests gated via `isVein()`) |

*Note: Vein accelerates database-bound work (boot, migrations, branching, and parallel test isolation), not application CPU or JS bundling.*

---

## Honest Status: What Vein Is — and Isn't Yet

Vein is currently **v0.6.0-beta** — built and tested for **local development, CI test runners, and AI agent sandboxes**. It is **not** intended for production workloads.

| Capability | Status | Notes |
|---|---|---|
| Core SQL (`SELECT`, `JOIN`, `CTE` / `RECURSIVE`, `LATERAL`, `UNION`, `ORDER/GROUP/HAVING`, windows, `ON CONFLICT`, `DELETE ... USING`, `UPDATE ... FROM`) | Supported | Verified across real-world multi-package test suites |
| Types (`int`, `bigint`, `bool`, `text`, `bytea`, `uuid`, `timestamptz`, `jsonb`, arrays, `ENUM`s, arbitrary-precision `numeric`) | Supported | Exact `BigDec` math, first-class `CREATE/ALTER/DROP TYPE ... AS ENUM` with `22P02` validation & `pg_type`/`pg_enum` reflection |
| Constraints & Indexes (`PK`, `UNIQUE`, `FK` cascades, `CHECK`, `EXCLUDE`, partial/expression indexes) | Supported | Enforced on `INSERT`, `UPDATE`, and `COPY FROM STDIN` |
| Transactions & Concurrency (`READ COMMITTED`, `REPEATABLE READ`, `SAVEPOINT`, `FOR UPDATE [SKIP LOCKED]`, advisory locks, `LISTEN/NOTIFY`) | Supported | Non-blocking Poll reactor with deadlock detection (`40P01`) |
| Bulk loading (`COPY ... FROM STDIN` CSV & TEXT) | Supported | Streaming PG Wire `CopyIn` with full constraint checks |
| Procedural SQL (`DO $$` blocks, row & statement triggers with `REFERENCING NEW/OLD TABLE`, `CREATE FUNCTION`) | Supported | Covers standard migration, live-rewrite, & trigger workflows |
| Instant CoW Branching (`CREATE DATABASE ... TEMPLATE`, `DROP DATABASE ... WITH (FORCE)`) | Supported | Millisecond zero-copy forks with automatic page GC |
| Vector Search (`vector(N)`, `<->`, `<=>`, `<#>`, `l2_distance`, `cosine_distance`, `inner_product`) | Supported | Pure-Blood `CREATE EXTENSION vector` (no C extension ABI needed) |
| Basic Full-Text Search (`to_tsvector`, `to_tsquery`, `plainto_tsquery`, `@@`, `ts_rank`) | Supported | Supports `&`, `\|`, `!`, and `prefix:*` queries |
| Schema Roles & ACLs (`CREATE ROLE`, `SET [LOCAL] ROLE`, `GRANT`/`REVOKE` -> `42501`) | Supported | Schema-level read/write/DDL isolation (Row-Level Security `CREATE POLICY` not yet) |
| `SERIALIZABLE` isolation | **Not yet** | Explicitly rejected with SQLSTATE `0A000` (never silently downgraded) |
| External C Extensions (`PostGIS`, `TimescaleDB`, custom `.so`) | **Not yet** | No C ABI extension host (keeps 0 `unsafe` & ~2.4 MB binary) |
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

## Architecture & Verification

Vein is written from scratch in [Blood](https://blood-lang.org) (`v0.0.28`) with **zero `unsafe` blocks** and **zero external runtime dependencies**:

- **Copy-on-Write Storage (`dyn_cow.blood`, `dyn_index.blood`):** Tables store row pointers in a persistent CoW radix/page tree backed by an append-only row store with reference-counted page GC. `CREATE DATABASE ... TEMPLATE` forks the catalog root in O(tables) with zero row copies; writes copy only mutated leaf pages.
- **WAL v2 & Crash Recovery (`wal.blood`, `engine.blood`):** Binary, CRC-chained WAL records keyed by stable `(table_oid, attnum)` with strict header validation, torn-tail truncation, and writer poisoning (`58030`) on sync/write failure. Checkpoints use atomic manifest publication (`write_atomic` + directory sync).
- **Concurrent MVCC & Locking (`engine.blood`, `locks_notify.blood`):** Dynamic-table transactions run concurrently on private CoW overlays with commit-time rebase, non-transactional `nextval()`, per-row exclusive/shared locks on `UPDATE`/`DELETE`/`SELECT ... FOR UPDATE [NOWAIT | SKIP LOCKED]`, wait-for-graph deadlock detection (`40P01`), and `READ COMMITTED` statement snapshot refresh.
- **Non-Blocking PG Wire v3 Reactor (`pgwire.blood`):** Single-owner non-blocking `Poll` event loop with `TimerHeap` for `lock_timeout` / `statement_timeout`, transactional `LISTEN`/`NOTIFY`, Extended Query (`Parse`/`Bind`/`Describe`/`Execute`/`Sync`), and streaming `CopyIn` (`COPY ... FROM STDIN`).
- **Verification (`dst_tests.blood`, `scripts/diff_pg18.py`):**
  - **30 guarded Blood tests** including deterministic simulation (`SimFs` 512-byte torn-write power-loss sweeps across multi-branch workloads, `SimNet` reactor lock/deadlock/timeout simulation) and SQL lexer/parser fuzzing.
  - **123/123 live differential oracle** (`scripts/diff_pg18.py`) asserting 0-diff results and SQLSTATEs against native PostgreSQL 18 on every push and PR.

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

vein branch <create|list|url|env|reset|drop> [OPTIONS]
  create <name>           Fork a CoW branch from --from <parent> (default: main)
  list                    List branches with row counts & CoW shared/dirty pages (--json)
  url <name>              Print the PostgreSQL connection URL for <name>
  env <name>              Print shell exports (DATABASE_URL, VEIN=1, VEIN_BRANCH)
  reset <name>            Drop and re-fork <name> from --from <parent> in <1 ms
  drop <name>             Drop branch (--if-exists)
  --url <url>             Target server URL (default: VEIN_URL > DATABASE_URL > 127.0.0.1:5433)

vein run [--name <branch>] [--from <parent>] [--keep] [--url <url>] -- <cmd...>
vein bench [--json] [--wal <path>] [--durable]
vein version
```

---

## Building From Source

Requires [Blood](https://blood-lang.org) `v0.0.28`:

```sh
export PATH="$HOME/.blood/bin:$PATH"

blood check --all-errors   # Type-check & verify zero-unsafe invariants
blood test --guard         # Run all 30 guarded tests (DST crash sweeps, fuzzers, SQL/ENUM/vector/FTS parity)
blood build -o ./vein      # Compile ~2.4 MB native release binary

# Run the live differential parity oracle against native PostgreSQL 18 (123/123 0-diff)
uv run --with "psycopg[binary]" python3 scripts/diff_pg18.py
```

---

## Where Vein Is Headed

1. **Beta (Now):** Zero-Docker, ~2.4 MB prebuilt native binaries (`darwin-arm64`, `linux-x86_64`, & `linux-arm64`), Homebrew tap (`brew install ryanwaits/tap/vein`), composite GitHub Action (`uses: ryanwaits/vein@main`), instant `vein branch` & `vein run` CLI + `connectVein()` multi-process test helpers, first-class `ENUM`s with full `pg_type`/`pg_enum` catalog reflection, pure-Blood `pgvector` & FTS, schema role ACLs, and **123/123** 0-diff differential parity against PostgreSQL 18 — dogfooded across **Drizzle ORM & `drizzle-kit`**, **Prisma 6**, `secondlayer` (12/12 packages, 252 migrations), `kysely` (743 PG tests), `riverqueue/river`, and **SQLAlchemy 2.0 / Alembic** (0-diff `compare_metadata`).
2. **Next:** `COPY ... TO STDOUT`, `MERGE INTO`, and broader OSS driver/framework hardening (e.g. `sqlx`, Django, TypeORM, broader `river` worker tests).
3. **Long-Term:** The default instant-branching Postgres runtime for parallel CI pipelines and AI coding agent sandboxes.
