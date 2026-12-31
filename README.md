# vein

> A **572 KB**, zero-`unsafe`, PostgreSQL-wire v3 database research engine written from scratch in [Blood](https://github.com/anomalyco/blood) (`v0.0.28`).

`vein` is a first-principles systems spike exploring what a **modern-hardware + AI-agent-native database** looks like when you shed 1986 PostgreSQL assumptions (process-per-connection, heap-page MVCC/`VACUUM`/55× FPW write-amp, Volcano full-refresh views, non-deterministic crash testing) and build directly on Blood's capability/effect system (`needs`/`provide`), linear types, `@budget` allocation proofs, and built-in `std.sim.SimFs` crash simulation.

It is **not** a full PostgreSQL replacement — it is a sharp, reproducible vertical engine proving 4 primitives over the **standard PostgreSQL v3.0 wire protocol** (connect with regular `psql`):

1. **<10 µs Zero-Copy CoW Branching:** 2-level persistent CoW virtual page table + CoW secondary index + CoW IVM tree. Forking a branch clones only the top-level directory pointers; 100 writable branches over 50,000 rows use **491 physical pages instead of 39,592 (98% RAM saved)** with strict cross-branch write isolation.
2. **Live DBSP Incremental Materialized Views:** Abelian Z-set delta micro-batches maintain `balance_rollup` (`SUM(delta), COUNT(*) GROUP BY tenant_id, account_id`) per branch in O(|Δ|) with causal read-your-writes — **~16–38 ns avg / ~125–333 ns p99** point rollups under live writes (vs. ~500–1,200 µs full scan), zero `ExclusiveLock` table contention.
3. **Language-Native Deterministic Simulation Testing (DST):** Zero `unsafe` anywhere. Swapping `SystemFs` → `std.sim.SimDisk() + std.sys.SimFs` via Blood's `provide { ... }` tests **exhaustive 512 B torn-write power-loss sweeps** (`sim_fs_cut_sweep`), `ENOSPC`/`EIO` atomicity, and seeded multi-branch crash-recovery oracles with shrinking `bt1_` replay tokens.
4. **Agent-Native Guardrails:** Calibrated JSON `EXPLAIN FORMAT JSON` (exposing shared vs. CoW-dirty pages & LSN) + fail-closed `WITH PLAN CONTRACT (no_seq_scan)` rejecting unindexed scans **before reading a single page**, plus compile/runtime `@budget(max_heap_allocs: 0)` proofs on hot-path lookups.

---

## Quick Start

Requires [Blood](https://blood-lang.org) `v0.0.28` (`curl -fsSL https://blood-lang.org/install.sh | sh`).

```sh
export PATH="$HOME/.blood/bin:$PATH"

# 1. Type-check, lint, and run all DST crash-recovery + CoW + @budget proofs
blood check
blood lint
blood test --show-output

# 2. Build the ~572 KB native release binary
blood build -o ./vein

# 3. Run the built-in benchmark (human or JSON for Bloodshot video charts)
./vein bench
./vein bench --durable
./vein bench --json > bench-results.json

# 4. Start the PG-wire v3 server and connect with standard psql
./vein serve --port 5433 --wal /tmp/vein.wal
psql -h 127.0.0.1 -p 5433 -d main
```

### Live `psql` Session Example

```sql
SELECT version();

INSERT INTO events VALUES (1, 1, 10, 500), (1, 2, 10, -120), (1, 3, 20, 900);
SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = 10;

-- Fork an isolated CoW agent branch in microseconds
CREATE BRANCH agent_42 FROM main;
USE BRANCH agent_42;
INSERT INTO events VALUES (1, 4, 10, 1000);
SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = 10; -- 1380

-- main is untouched
USE BRANCH main;
SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = 10; -- 380

SHOW BRANCHES;
EXPLAIN FORMAT JSON SELECT * FROM balance_rollup WHERE tenant_id = 1 AND account_id = 10;

-- Fail-closed agent guardrail (rejects BEFORE reading any page)
SELECT * FROM events WITH PLAN CONTRACT (no_seq_scan);
```

---

## Repository Map

| File | Role |
|---|---|
| `wal.blood` | CRC32C-framed durable WAL (`"VWL1"` + LSN + branch_id + op + payload + CRC32C), directory sync on create, torn-write tail truncation on recovery, linear `WalWriter` (`errdefer` leak-proof). |
| `cow.blood` | 2-level 128×128 CoW virtual page store (`PageStore`/`PageRoot`) + 2-level 64×64 CoW secondary index (`SecondaryIndexStore`/`IdxRoot`). O(1) fork, zero-copy shared physical pages, zero-alloc point reads. |
| `ivm.blood` | 2-level 64×64 CoW DBSP Z-set incremental view store (`IvmStore`/`IvmRoot`). O(1) fork, O(\|Δ\|) micro-batch updates, causal `applied_lsn` watermark, zero-alloc `ivm_get`. |
| `engine.blood` | `VeinEngine` coordinating WAL atomicity, multi-branch CoW state, DBSP IVM flushing, calibrated JSON `ExplainPlan`, and fail-closed `PlanContract`. |
| `sql.blood` | Pure-Blood SQL tokenizer/executor for `INSERT`, `SELECT` (`events` + `balance_rollup`), `CREATE/USE/DROP BRANCH`, `SHOW BRANCHES/STATS`, `EXPLAIN`, and `psql`/driver startup probes. |
| `pgwire.blood` | Pure-Blood PostgreSQL Wire Protocol v3.0 server (`SSLRequest`, `StartupMessage`, Simple Query `'Q'`, Extended Query `'P'/'B'/'D'/'E'/'S'`, `RowDescription`, `DataRow`, `ErrorResponse` with SQLSTATEs). |
| `dst_tests.blood` | Exhaustive `std.sim.sim_fs_cut_sweep` (512 B `subsector_tear`, `ordered_volatile`, `drop_dirty_on_sync_eio`), seeded crash-recovery & DBSP equivalence oracle, `ENOSPC`/EIO atomicity, 100-branch sharing proof, `@budget(max_heap_allocs: 0)`. |
| `bench.blood` | Reproducible JSON & human benchmark suite (`vein bench [--json] [--durable]`). |
| `main.blood` | CLI entrypoint (`vein serve`, `vein bench`). |
| `scripts/bench_vs_pg18.sh` | Head-to-head comparison harness against local PostgreSQL 18 (`CREATE DATABASE TEMPLATE` branching + `REFRESH MATERIALIZED VIEW CONCURRENTLY` + live `GROUP BY` vs. `vein`). |

---

## Measured Apples-to-Apples Benchmark (Apple Silicon, Persistent TCP PG Wire v3, Dec 30 2026)

Reproducible via `python3 scripts/bench_pgwire.py` → `bench-results.json` (same TCP `127.0.0.1` PG Wire v3 client driving both servers, zero `psql` process-spawn overhead, `synchronous_commit=off` / buffered WAL):

| Metric (50,000 base rows) | PostgreSQL 18 (TCP) | `vein 0.1.0` (TCP) | `vein 0.1.0` (in-process) | Verified Speedup |
|---|---|---|---|---|
| **Release binary size** | Full PG 18 install | **572.5 KB** (0 `unsafe`) | **572.5 KB** | Single binary |
| **50,000-row preload** | **182.7 ms** | **56.2 ms** | **16 ms** | **3.25× faster** |
| **Single writable branch fork (p50)** | **49.32 ms** (`CREATE DATABASE TEMPLATE`) | **62.9 µs** | **2 µs** | **784× faster** |
| **100 writable agent branches** (fork + 10 writes + rollup + drop) | **16,330 ms** (~16.3 s) | **28.5 ms** | **1.04 ms** | **574× faster** |
| **CoW RAM sharing** | Full physical copy per DB | **491 / 39,592 pages** | **98.8% RAM saved** | Shared RAM in 1 process |
| **Live rollup under continuous writes (p50)** | **12.68 ms** (`REFRESH MATVIEW CONCURRENTLY`) | **31.3 µs** | **16 ns** | **405× faster** |
| **vs. PG 18 full `GROUP BY` / indexed `GROUP BY`** | **7.46 ms** / **119.1 µs** | **31.3 µs** | **16 ns** | **238× / 3.8× faster** |
| **Fail-closed `PLAN CONTRACT (no_seq_scan)`** | N/A (reactive `statement_timeout`) | **61.6 µs** | **8.6 µs** | Rejects before 1 page read |

*(Durable `F_FULLFSYNC` mode via `./vein bench --durable`: 525 ms 50k preload, 1.52 s for 300 individual fsyncs across 100 branches, 328 ns avg live IVM read.)*

## Bloodshot Launch Film (`film/`)

Rendered in **Bloodshot 0.1.1** (`anomalyco/bloodshot`) using `CinemaGrade.crimson_halation()`, `BeatGrid.new(120.0)`, live `draw_terminal`, and synthesized `audio.sfx.Track` impacts/ticks — 100% Blood end-to-end:

- `film/vein-launch-1080p60.mp4` — 25s 1920×1080 @ 60fps MP4 with beat-synced audio (rendered in 17.1s on Metal)
- `film/vein_launch.blood` — Bloodshot film source (copy into `bloodshot/src/examples/flagship/vein_launch.blood` to re-render)
- `film/artboards/f{180,480,885,1160,1420}.png` — 5 keyframe artboard stills (0 WCAG contrast defects, 0 overlaps, 0 text jitter)

---

## Next Milestones (Picking Up in a Fresh Agent Session)

1. **Head-to-Head PG 18 Benchmark Card (`scripts/bench_vs_pg18.sh`):**
   - Run apples-to-apples against local Homebrew `postgresql@18` (100 `CREATE DATABASE ... TEMPLATE` clones vs. `vein` 100 branches; live 20k writes/s + `REFRESH MATERIALIZED VIEW CONCURRENTLY` / `GROUP BY` vs. `vein` DBSP `balance_rollup`; WAL bytes & peak RSS).
   - Output unified `bench-comparison.json` (both `vein` and `pg18` numbers, strictly honest including where PG 18 wins).
2. **Hardening & Real-World Features (Phase 2):**
   - Concurrent multi-client multiplexing via `std.sys.Poller` (macOS kqueue / Linux epoll) + `std.sys.Uring` sockets on Linux (OrbStack VM).
   - Branch TTLs, delta-page quotas, and garbage collection of dropped-branch pages (`cow.blood`).
   - Group-commit WAL coalescing (amortizes `F_FULLFSYNC` across concurrent branches/clients from ~5 ms to sub-ms amortized!).
   - Optional ~200 LOC Linux C FFI shim for `O_DIRECT` + file `io_uring` (behind a `Storage` effect swapped out by `SimFs` in DST) once benchmarking 4×-RAM disk-bound workloads in OrbStack.
   - `pkg/verify` explicit-state BFS / Wing–Gong linearizability model test + optional `anomalyco/tear` protocol fuzzer.
3. **Bloodshot Launch Film (`anomalyco/bloodshot`):**
   - Install `brew install anomalyco/tap/bloodshot`, read `skills/bloodshot/SKILL.md`.
   - Build a 25-second, 120 BPM kinetic-type + racing-bar promo film in Bloodshot driven directly by `bench-comparison.json` (dark blood aesthetic: 100 branches bar race, live DBSP rollup latency race, `provide { SimFs }` torn-write crash proof flash, 572 KB end card).
   - Ship open-source repo + X launch post (`@blood_lang`, `@thdxr`).
